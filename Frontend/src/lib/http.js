/**
 * Pure HTTP helpers shared by the API client and the polling hook.
 *
 * Deliberately free of DOM, bundler (`import.meta`), React, and `fetch`
 * imports so the same functions can be exercised with `node --test`.
 */

/**
 * Typed API error.
 *
 * Mirrors the backend error envelope `{ error: { code, message, details? } }`
 * while adding transport metadata used by retry/backoff logic.
 */
export class ApiError extends Error {
  constructor(
    message,
    {
      status = 0,
      code = undefined,
      details = undefined,
      body = undefined,
      retryAfter = null,
      retryAfterMs = null,
      url = undefined,
      cause = undefined,
    } = {}
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.body = body;
    // Seconds, matching the HTTP Retry-After header.
    this.retryAfter =
      retryAfter != null
        ? retryAfter
        : retryAfterMs != null
        ? retryAfterMs / 1000
        : null;
    this.retryAfterMs =
      retryAfterMs != null
        ? Math.max(0, Math.round(retryAfterMs))
        : retryAfter != null
        ? Math.max(0, Math.round(retryAfter * 1000))
        : null;
    this.url = url;
    if (cause !== undefined) this.cause = cause;
  }
}

/** True when an error came from an aborted fetch. */
export function isAbortError(error) {
  if (!error) return false;
  return (
    error.name === "AbortError" ||
    error.code === "ABORT_ERR" ||
    error.code === "aborted"
  );
}

/**
 * Parse a Retry-After header value into milliseconds.
 * Accepts delta-seconds ("2") or an HTTP date ("Wed, 21 Oct 2015 07:28:00 GMT").
 */
export function parseRetryAfterMs(value, nowMs = Date.now()) {
  if (value == null) return null;
  const raw = String(value).trim();
  if (!raw) return null;

  if (/^\d+(?:\.\d+)?$/.test(raw)) {
    const seconds = Number(raw);
    return Number.isFinite(seconds) ? Math.max(0, Math.round(seconds * 1000)) : null;
  }

  const dateMs = Date.parse(raw);
  if (Number.isNaN(dateMs)) return null;
  return Math.max(0, dateMs - nowMs);
}

/** 429 and 5xx responses are worth retrying; other 4xx are not. */
export function isRetryableStatus(status) {
  return status === 429 || (status >= 500 && status <= 599);
}

/**
 * Exponential backoff with jitter.
 *
 * `attempt` is 1-based: attempt 1 = baseMs, attempt 2 = baseMs * factor, ...
 * The random jitter is symmetric (± jitter ratio) so callers can pass a
 * deterministic `random` function in tests.
 */
export function computeBackoffDelayMs(attempt, options = {}) {
  const {
    baseMs = 500,
    factor = 2,
    maxMs = 8000,
    jitter = 0.25,
    random = Math.random,
  } = options;

  const normalizedAttempt =
    Number.isFinite(attempt) && attempt >= 1 ? Math.floor(attempt) : 1;
  const exponential = baseMs * Math.pow(factor, normalizedAttempt - 1);
  const capped = Math.min(Math.max(0, maxMs), Math.max(0, exponential));
  const ratio = Math.min(1, Math.max(0, Number(jitter) || 0));
  const offset = capped * ratio * (random() * 2 - 1);
  return Math.max(0, Math.round(capped + offset));
}

/** Read a millisecond Retry-After hint from an ApiError-like object. */
export function retryAfterMsFromError(error) {
  if (!error) return null;
  if (Number.isFinite(error.retryAfterMs)) {
    return Math.max(0, Math.round(error.retryAfterMs));
  }
  if (Number.isFinite(error.retryAfter)) {
    return Math.max(0, Math.round(error.retryAfter * 1000));
  }
  return null;
}

// Only read-mostly clinic catalogue + analytics responses may use the browser
// HTTP cache (and any Cache-Control the backend sends). Everything else —
// auth, identity, patients, appointments, availability, live queues, call
// transcripts, room tokens — must bypass the HTTP cache.
const CACHEABLE_GET_PATTERNS = [
  /^\/api\/clinic(?:[/?#]|$)/,
  /^\/api\/services(?:[/?#]|$)/,
  /^\/api\/dentists(?:[/?#]|$)/,
  /^\/api\/analytics(?:[/?#]|$)/,
];

/**
 * Pick a fetch `cache` mode for a GET path.
 * Cacheable catalogue/analytics reads use "default" (respect backend
 * Cache-Control); everything else uses "no-store".
 */
export function cacheModeForPath(path) {
  const clean = String(path || "").split("#")[0];
  return CACHEABLE_GET_PATTERNS.some((pattern) => pattern.test(clean))
    ? "default"
    : "no-store";
}
