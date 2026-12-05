/**
 * Centralized API client.
 *
 * Talks to the FastAPI backend at /api. All responses use a consistent
 * error envelope: { error: { code, message, details? } }.
 *
 * Authentication: Bearer JWT via the Authorization header. Tokens are held
 * in sessionStorage (token only — never patient PII or transcripts).
 */
import { API_BASE_URL, AUTH_STORAGE_KEY } from "./config";

let accessToken = null;

export function setAccessToken(token) {
  accessToken = token;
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
  try {
    sessionStorage.removeItem(AUTH_STORAGE_KEY);
  } catch (_e) {
    // ignore
  }
}

function headers(extra = {}) {
  const h = {
    "Content-Type": "application/json",
  };
  const token = loadAccessToken();
  if (token) {
    h.Authorization = `Bearer ${token}`;
  }
  return { ...h, ...extra };
}

async function handleResponse(res) {
  const ct = res.headers.get("content-type") || "";
  let body;
  if (ct.includes("application/json")) {
    body = await res.json();
  } else {
    body = { message: await res.text() };
  }

  if (!res.ok) {
    const err = body.error || {};
    const e = new Error(err.message || body.message || `Request failed (${res.status})`);
    e.status = res.status;
    e.code = err.code;
    e.details = err.details;
    e.body = body;
    throw e;
  }
  return body;
}

/**
 * Perform a fetch to the API.
 * @param {string} path — full path under /api, e.g. "/api/clinic"
 * @param {object} opts — fetch options; body is JSON-serialized
 */
export async function request(path, opts = {}) {
  const normalizedPath =
    API_BASE_URL.endsWith("/api") && path.startsWith("/api/")
      ? path.slice(4)
      : path;
  const url = `${API_BASE_URL}${normalizedPath}`;
  const config = {
    ...opts,
    headers: {
      ...headers(opts.headers),
      ...(opts.headers || {}),
    },
  };
  if (config.method === "GET" || config.method === "DELETE") {
    delete config.headers["Content-Type"];
  }
  if (opts.body instanceof FormData) {
    delete config.headers["Content-Type"];
  }
  if (config.body && !(config.body instanceof FormData)) {
    config.body = JSON.stringify(config.body);
  }

  const res = await fetch(url, config);
  return handleResponse(res);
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
