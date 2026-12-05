/**
 * Zero-dependency tests for the pure HTTP helpers.
 * Run with: node --test src/lib/http.test.js
 */
import test from "node:test";
import assert from "node:assert/strict";
import {
  ApiError,
  cacheModeForPath,
  computeBackoffDelayMs,
  isAbortError,
  isRetryableStatus,
  parseRetryAfterMs,
  retryAfterMsFromError,
} from "./http.js";

test("parseRetryAfterMs handles delta-seconds", () => {
  assert.equal(parseRetryAfterMs("2"), 2000);
  assert.equal(parseRetryAfterMs("0"), 0);
  assert.equal(parseRetryAfterMs(" 1.5 "), 1500);
});

test("parseRetryAfterMs handles HTTP dates", () => {
  const now = Date.parse("2026-01-01T00:00:00Z");
  assert.equal(
    parseRetryAfterMs("Thu, 01 Jan 2026 00:00:05 GMT", now),
    5000
  );
  const past = Date.parse("2025-12-31T23:59:00Z");
  assert.equal(parseRetryAfterMs("Thu, 01 Jan 2026 00:00:05 GMT", past), 65000);
  assert.equal(parseRetryAfterMs("Thu, 01 Jan 2026 00:00:00 GMT", now), 0);
});

test("parseRetryAfterMs rejects empty/invalid values", () => {
  assert.equal(parseRetryAfterMs(null), null);
  assert.equal(parseRetryAfterMs(""), null);
  assert.equal(parseRetryAfterMs("not-a-date"), null);
});

test("computeBackoffDelayMs is exponential and deterministic with injected random", () => {
  const random = () => 0.5; // zero jitter offset
  assert.equal(computeBackoffDelayMs(1, { random }), 500);
  assert.equal(computeBackoffDelayMs(2, { random }), 1000);
  assert.equal(computeBackoffDelayMs(3, { random }), 2000);
  assert.equal(computeBackoffDelayMs(10, { random, maxMs: 4000 }), 4000);
});

test("computeBackoffDelayMs applies symmetric jitter and never goes negative", () => {
  const low = computeBackoffDelayMs(1, { random: () => 0, jitter: 0.25 });
  const high = computeBackoffDelayMs(1, { random: () => 1, jitter: 0.25 });
  assert.equal(low, 375);
  assert.equal(high, 625);
  assert.ok(computeBackoffDelayMs(1, { random: () => 0, jitter: 10 }) >= 0);
});

test("only 429 and 5xx responses are retryable", () => {
  assert.equal(isRetryableStatus(429), true);
  assert.equal(isRetryableStatus(500), true);
  assert.equal(isRetryableStatus(599), true);
  assert.equal(isRetryableStatus(400), false);
  assert.equal(isRetryableStatus(401), false);
  assert.equal(isRetryableStatus(404), false);
});

test("cacheModeForPath keeps catalogue/analytics on the HTTP cache", () => {
  assert.equal(cacheModeForPath("/api/clinic"), "default");
  assert.equal(cacheModeForPath("/api/services"), "default");
  assert.equal(cacheModeForPath("/api/services/3"), "default");
  assert.equal(cacheModeForPath("/api/dentists?active=true"), "default");
  assert.equal(cacheModeForPath("/api/analytics/summary"), "default");
});

test("cacheModeForPath bypasses the cache for identity and live data", () => {
  assert.equal(cacheModeForPath("/api/auth/me"), "no-store");
  assert.equal(cacheModeForPath("/api/auth/login"), "no-store");
  assert.equal(cacheModeForPath("/api/patients/7"), "no-store");
  assert.equal(cacheModeForPath("/api/appointments?patient_id=7"), "no-store");
  assert.equal(cacheModeForPath("/api/availability?date=2026-01-02"), "no-store");
  assert.equal(cacheModeForPath("/api/handoffs"), "no-store");
  assert.equal(cacheModeForPath("/api/calls?limit=100"), "no-store");
  assert.equal(cacheModeForPath("/api/profile"), "no-store");
  assert.equal(cacheModeForPath("/api/livekit/token"), "no-store");
});

test("ApiError carries status and Retry-After metadata", () => {
  const error = new ApiError("Slow down", {
    status: 429,
    code: "rate_limited",
    details: { scope: "poll" },
    body: { error: { code: "rate_limited" } },
    retryAfterMs: 2500,
    url: "/api/handoffs",
  });
  assert.ok(error instanceof Error);
  assert.equal(error.name, "ApiError");
  assert.equal(error.status, 429);
  assert.equal(error.code, "rate_limited");
  assert.equal(error.retryAfter, 2.5);
  assert.equal(error.retryAfterMs, 2500);
  assert.equal(error.url, "/api/handoffs");
  assert.deepEqual(error.details, { scope: "poll" });
});

test("retryAfterMsFromError prefers milliseconds, then seconds", () => {
  assert.equal(retryAfterMsFromError({ retryAfterMs: 1200, retryAfter: 9 }), 1200);
  assert.equal(retryAfterMsFromError({ retryAfter: 2 }), 2000);
  assert.equal(retryAfterMsFromError(new Error("plain")), null);
  assert.equal(retryAfterMsFromError(null), null);
});

test("isAbortError recognizes AbortError-shaped errors", () => {
  const abort = new Error("aborted");
  abort.name = "AbortError";
  assert.equal(isAbortError(abort), true);
  assert.equal(isAbortError(new Error("boom")), false);
  assert.equal(isAbortError(null), false);
});
