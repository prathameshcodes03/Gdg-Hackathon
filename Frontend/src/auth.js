/**
 * Authentication helpers.
 *
 * JWT access token is held in memory and sessionStorage (token only — never
 * patient PII or transcripts). There is no refresh-token or logout endpoint
 * in the backend; tokens expire naturally (default 30 min).
 */
import {
  setAccessToken,
  loadAccessToken,
  clearAccessToken,
  request,
  ENDPOINTS,
} from "./api";

export function isAuthenticated() {
  return Boolean(loadAccessToken());
}

export function getTokenRole() {
  const token = loadAccessToken();
  if (!token) return null;
  try {
    const parts = token.split(".");
    if (parts.length !== 3) return null;
    const payload = JSON.parse(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")));
    return payload?.role || null;
  } catch (_e) {
    return null;
  }
}

export async function registerPatient(data) {
  return request(ENDPOINTS.authRegister, { method: "POST", body: data });
}

export async function login(data) {
  const res = await request(ENDPOINTS.authLogin, { method: "POST", body: data });
  if (res.access_token) {
    setAccessToken(res.access_token);
  }
  return res;
}

export function logout() {
  clearAccessToken();
}

export async function getCurrentUser() {
  return request(ENDPOINTS.authMe, { method: "GET" });
}

export { loadAccessToken };
