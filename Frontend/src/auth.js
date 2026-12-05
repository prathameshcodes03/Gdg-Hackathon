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

export function dashboardForRole(role) {
  if (role === "DOCTOR") return "/doctor/dashboard";
  if (role === "ADMIN") return "/admin/dashboard";
  return "/dashboard";
}

export async function registerPatient(data) {
  return request(ENDPOINTS.authRegister, { method: "POST", body: data });
}

export async function requestRegistrationOtp(email) {
  return request("/api/auth/register/request-otp", {
    method: "POST", body: { email },
  });
}

export async function verifyRegistrationOtp(email, code) {
  return request("/api/auth/register/verify-otp", {
    method: "POST", body: { email, code },
  });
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

export async function getProfile() {
  return request("/api/profile", { method: "GET" });
}

export async function updateProfile(data) {
  return request("/api/profile", { method: "PATCH", body: data });
}

export async function createAvatarUploadAuth(contentType) {
  return request("/api/profile/avatar/upload-auth", {
    method: "POST", body: { content_type: contentType },
  });
}

export async function saveAvatar(fileId, uploadToken) {
  return request("/api/profile/avatar", {
    method: "PUT", body: { file_id: fileId, upload_token: uploadToken },
  });
}

export async function removeAvatar() {
  return request("/api/profile/avatar", { method: "DELETE" });
}

export { loadAccessToken };
