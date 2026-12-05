/**
 * Centralized API client.
 *
 * Talks to the FastAPI backend at /api. All responses use a consistent
 * error envelope: { error: { code, message, details? } }.
 *
 * Authentication: Bearer JWT via the Authorization header. Tokens are held
 * in sessionStorage (token only — never patient PII or transcripts).
 *
 * Resilience (shared by every call site):
 * - each attempt has a timeout (AbortController); caller `signal` is honored
 * - identical in-flight GETs share one network request (per caller abortable)
 * - GETs retry 429/5xx/network failures up to 2 times with exponential
 *   backoff + jitter; Retry-After is honored (very long waits are surfaced to
 *   the caller instead of blocking the request)
 * - cacheable catalogue/analytics GETs use fetch cache mode "default" so the
 *   backend's Cache-Control is respected; auth/identity/patient/live data
 *   reads use "no-store" and are never retained beyond the response.
 */
import { API_BASE_URL, AUTH_STORAGE_KEY } from "./config";
import {
  ApiError,
  cacheModeForPath,
  computeBackoffDelayMs,
  isAbortError,
  isRetryableStatus,
  parseRetryAfterMs,
} from "./lib/http";

export { ApiError, isAbortError };

const DEFAULT_TIMEOUT_MS = 15000;
const DEFAULT_MAX_RETRIES = 2;
// A 429 asking us to wait longer than this is surfaced immediately; polling
// callers use `error.retryAfter` to schedule the next attempt instead.
const MAX_INLINE_RETRY_WAIT_MS = 10000;
const RETRYABLE_METHODS = new Set(["GET", "HEAD"]);

/** In-flight GET coalescing: key -> { promise, controller, consumers, settled } */
const inFlightGets = new Map();

let accessToken = null;

function resetInFlightGets() {
  // Drop coalescing entries so requests made under a previous token are never
  // shared with new ones. In-flight requests keep running for their callers.
  inFlightGets.clear();
}

export function setAccessToken(token) {
  accessToken = token;
  resetInFlightGets();
  try {
    if (token) {
      sessionStorage.setItem(AUTH_STORAGE_KEY, token);
    } else {
      sessionStorage.removeItem(AUTH_STORAGE_KEY);
    }
  } catch (_e) {
    // sessionStorage unavailable in some private modes; ignore.
  }
}

export function loadAccessToken() {
  if (accessToken) return accessToken;
  try {
    accessToken = sessionStorage.getItem(AUTH_STORAGE_KEY) || null;
  } catch (_e) {
    accessToken = null;
  }
  return accessToken;
}

export function clearAccessToken() {
  accessToken = null;
  resetInFlightGets();
  try {
    sessionStorage.removeItem(AUTH_STORAGE_KEY);
  } catch (_e) {
    // ignore
  }
}

function buildHeaders(extra = {}) {
  const h = {
    "Content-Type": "application/json",
  };
  const token = loadAccessToken();
  if (token) {
    h.Authorization = `Bearer ${token}`;
  }
  return { ...h, ...extra };
}

function normalizePath(path) {
  return API_BASE_URL.endsWith("/api") && path.startsWith("/api/")
    ? path.slice(4)
    : path;
}

function resolveMaxRetries(retry, method) {
  if (retry === false) return 0;
  if (retry === true) return DEFAULT_MAX_RETRIES;
  if (typeof retry === "number" && Number.isFinite(retry)) {
    return Math.min(DEFAULT_MAX_RETRIES, Math.max(0, Math.floor(retry)));
  }
  return RETRYABLE_METHODS.has(method) ? DEFAULT_MAX_RETRIES : 0;
}

function makeAbortError() {
  if (typeof DOMException !== "undefined") {
    return new DOMException("The operation was aborted.", "AbortError");
  }
  const error = new Error("The operation was aborted.");
  error.name = "AbortError";
  return error;
}

function throwIfAborted(signal) {
  if (signal?.aborted) throw makeAbortError();
}

function sleep(ms, signal) {
  if (!signal) {
    return new Promise((resolve) => {
      setTimeout(resolve, ms);
    });
  }
  if (signal.aborted) return Promise.reject(makeAbortError());

  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(makeAbortError());
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, Math.max(0, ms));
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Combine a per-attempt timeout with the caller's abort signal.
 * A timeout aborts the attempt but is reported as `timedOut()` so the caller
 * can distinguish it from an explicit user/caller abort.
 */
function createAttemptController(callerSignal, timeoutMs) {
  const controller = new AbortController();
  let timedOut = false;

  const onCallerAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }
  }

  const timer =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : null;

  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    cleanup() {
      if (timer) clearTimeout(timer);
      callerSignal?.removeEventListener("abort", onCallerAbort);
    },
  };
}

async function readResponseBody(res) {
  const contentType = res.headers.get("content-type") || "";
  if (res.status === 204) return {};
  if (contentType.includes("application/json")) {
    return res.json();
  }
  return { message: await res.text() };
}

async function executeRequest(url, fetchOptions, { timeoutMs, retry, signal } = {}) {
  const method = String(fetchOptions.method || "GET").toUpperCase();
  const maxRetries = resolveMaxRetries(retry, method);
  const effectiveTimeout =
    timeoutMs === undefined ? DEFAULT_TIMEOUT_MS : timeoutMs;
  let attempt = 0;

  for (;;) {
    throwIfAborted(signal);

    const attemptControl = createAttemptController(signal, effectiveTimeout);
    let response;
    let body;

    try {
      response = await fetch(url, { ...fetchOptions, signal: attemptControl.signal });
      body = await readResponseBody(response);
    } catch (error) {
      const timedOut = attemptControl.timedOut();
      attemptControl.cleanup();

      if (signal?.aborted) throw makeAbortError();
      if (isAbortError(error) && !timedOut) throw makeAbortError();

      // A body we could read headers for but not parse is only worth retrying
      // when the status itself is transient (a bad 200 payload is not).
      if (response && !timedOut) {
        const parseError = new ApiError(
          "The server returned an unreadable response.",
          {
            status: response.status,
            code: "invalid_response",
            url,
            cause: error,
          }
        );
        if (isRetryableStatus(response.status) && attempt < maxRetries) {
          attempt += 1;
          await sleep(computeBackoffDelayMs(attempt), signal);
          continue;
        }
        throw parseError;
      }

      const networkError = new ApiError(
        timedOut
          ? "The request timed out. Check your connection and try again."
          : "Could not reach the server. Check your connection and try again.",
        {
          status: 0,
          code: timedOut ? "timeout" : "network_error",
          url,
          cause: error,
        }
      );

      if (attempt < maxRetries) {
        attempt += 1;
        await sleep(computeBackoffDelayMs(attempt), signal);
        continue;
      }
      throw networkError;
    }

    attemptControl.cleanup();

    if (response.ok) return body;

    const retryAfterMs = parseRetryAfterMs(response.headers.get("retry-after"));
    const errorPayload =
      body && typeof body === "object" && body.error ? body.error : {};
    const fallbackMessage =
      body && typeof body === "object" && typeof body.message === "string"
        ? body.message
        : `Request failed (${response.status})`;

    const apiError = new ApiError(errorPayload.message || fallbackMessage, {
      status: response.status,
      code: errorPayload.code,
      details: errorPayload.details,
      body,
      retryAfterMs,
      url,
    });

    if (attempt >= maxRetries || !isRetryableStatus(response.status)) {
      throw apiError;
    }

    const waitMs =
      retryAfterMs != null
        ? retryAfterMs
        : computeBackoffDelayMs(attempt + 1);

    // Honor Retry-After, but never block a caller for minutes. Callers that
    // poll (usePolling) read `retryAfter` and schedule around it.
    if (waitMs > MAX_INLINE_RETRY_WAIT_MS) throw apiError;

    attempt += 1;
    await sleep(waitMs, signal);
  }
}

function dedupeKey(url, headers) {
  return `${url}::${JSON.stringify(headers || {})}`;
}

/**
 * Wrap a shared in-flight promise so each caller keeps its own abort
 * semantics. The network request is only aborted when every consumer has
 * aborted (or the request settles).
 */
function subscribeToShared(entry, key, signal) {
  if (signal?.aborted) return Promise.reject(makeAbortError());
  entry.consumers += 1;

  return new Promise((resolve, reject) => {
    let released = false;

    const release = () => {
      if (released) return;
      released = true;
      signal?.removeEventListener("abort", onAbort);
      entry.consumers = Math.max(0, entry.consumers - 1);
      if (!entry.settled && entry.consumers === 0) {
        if (inFlightGets.get(key) === entry) inFlightGets.delete(key);
        try {
          entry.controller.abort();
        } catch (_e) {
          // ignore
        }
      }
    };

    const onAbort = () => {
      release();
      reject(makeAbortError());
    };

    signal?.addEventListener("abort", onAbort, { once: true });
    entry.promise.then(
      (value) => {
        release();
        resolve(value);
      },
      (error) => {
        release();
        reject(error);
      }
    );
  });
}

function requestDeduped(url, fetchOptions, { timeoutMs, retry, signal }) {
  const key = dedupeKey(url, fetchOptions.headers);
  let entry = inFlightGets.get(key);

  if (!entry) {
    const controller = new AbortController();
    entry = {
      controller,
      consumers: 0,
      settled: false,
      promise: null,
    };
    entry.promise = executeRequest(url, fetchOptions, {
      timeoutMs,
      retry,
      signal: controller.signal,
    });
    const cleanup = () => {
      entry.settled = true;
      if (inFlightGets.get(key) === entry) inFlightGets.delete(key);
    };
    entry.promise.then(cleanup, cleanup);
    inFlightGets.set(key, entry);
  }

  return subscribeToShared(entry, key, signal);
}

/**
 * Perform a fetch to the API.
 *
 * @param {string} path — full path under /api, e.g. "/api/clinic"
 * @param {object} opts — fetch options plus:
 *   - signal: caller AbortSignal
 *   - timeoutMs: per-attempt timeout (default 15000, 0 disables)
 *   - retry: false | number (0-2) | true; defaults to GET/HEAD only
 *   - dedupe: false to opt out of in-flight GET coalescing
 *   - body: JSON-serialized unless FormData
 */
export function request(path, opts = {}) {
  const normalizedPath = normalizePath(path);
  const url = `${API_BASE_URL}${normalizedPath}`;
  const {
    timeoutMs,
    retry,
    dedupe = true,
    signal,
    method: rawMethod,
    body: rawBody,
    headers: extraHeaders,
    cache,
    ...rest
  } = opts;
  const method = String(rawMethod || "GET").toUpperCase();

  const requestHeaders = buildHeaders(extraHeaders);
  if (
    method === "GET" ||
    method === "HEAD" ||
    method === "DELETE" ||
    rawBody instanceof FormData
  ) {
    delete requestHeaders["Content-Type"];
  }

  const fetchOptions = {
    ...rest,
    method,
    headers: requestHeaders,
  };

  if (rawBody !== undefined) {
    fetchOptions.body =
      rawBody instanceof FormData ? rawBody : JSON.stringify(rawBody);
  }

  if (method === "GET") {
    // Classify from the caller-facing path (/api/...) because normalizePath
    // may have stripped the "/api" prefix when API_BASE_URL already ends in it.
    fetchOptions.cache = cache === undefined ? cacheModeForPath(path) : cache;
  } else if (cache !== undefined) {
    fetchOptions.cache = cache;
  }

  if (method === "GET" && dedupe) {
    return requestDeduped(url, fetchOptions, { timeoutMs, retry, signal });
  }
  return executeRequest(url, fetchOptions, { timeoutMs, retry, signal });
}

/** GET */
export const get = (path, opts = {}) => request(path, { ...opts, method: "GET" });
/** POST */
export const post = (path, body, opts = {}) =>
  request(path, { ...opts, method: "POST", body });
/** PATCH */
export const patch = (path, body, opts = {}) =>
  request(path, { ...opts, method: "PATCH", body });
/** DELETE */
export const del = (path, opts = {}) => request(path, { ...opts, method: "DELETE" });

export const ENDPOINTS = {
  health: "/api/health",
  clinic: "/api/clinic",
  dentists: "/api/dentists",
  dentistSchedule: (id) => `/api/dentists/${id}/schedule`,
  services: "/api/services",
  service: (id) => `/api/services/${id}`,
  availability: "/api/availability",
  patients: "/api/patients",
  patient: (id) => `/api/patients/${id}`,
  authRegister: "/api/auth/register",
  authLogin: "/api/auth/login",
  authMe: "/api/auth/me",
  appointments: "/api/appointments",
  appointment: (id) => `/api/appointments/${id}`,
  appointmentReschedule: (id) => `/api/appointments/${id}/reschedule`,
  adminDoctors: "/api/admin/doctors",
  livekitStatus: "/api/livekit/status",
  livekitToken: "/api/livekit/token",
  handoffs: "/api/handoffs",
  handoff: (id) => `/api/handoffs/${id}`,
  handoffJoin: (id) => `/api/handoffs/${id}/join`,
  calls: "/api/calls",
  call: (id) => `/api/calls/${encodeURIComponent(id)}`,
  analyticsSummary: "/api/analytics/summary",
};
