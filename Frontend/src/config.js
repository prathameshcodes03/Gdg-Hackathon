/**
 * Application configuration.
 *
 * All runtime configuration is sourced from environment variables so no
 * secrets or provider credentials ever live in source control.
 *
 * VITE_API_URL — optional backend origin (defaults to empty string so
 * relative /api/... paths go through the Vite dev proxy to 127.0.0.1:8000).
 */
export const API_BASE_URL = (import.meta.env.VITE_API_URL || "").replace(/\/+$/, "");

export const APP_NAME = import.meta.env.VITE_APP_NAME || "Dentora Dental Clinic";

export const DEFAULT_CLINIC_NAME =
  import.meta.env.VITE_CLINIC_NAME || "Dentora Dental Clinic";

export const APP_TAGLINE = import.meta.env.VITE_APP_TAGLINE || "Smarter Clinics. Happier Patients.";

export const AUTH_STORAGE_KEY = "dentora_auth_token"; // sessionStorage only, JWT only

export const CLINIC_TIMEZONE = import.meta.env.VITE_CLINIC_TIMEZONE || "Asia/Kolkata";

// The backend mints LiveKit room tokens at POST /api/livekit/token. Voice is
// enabled when the server has LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET;
// the UI discovers that through GET /api/livekit/status rather than a build flag.
