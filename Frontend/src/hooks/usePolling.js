/**
 * Lightweight polling hook (no external dependencies).
 *
 * Behaviour:
 * - runs immediately (unless `enabled`/`immediate` say otherwise), then on a
 *   jittered interval so multiple tabs/clients do not poll in lockstep
 * - exponential backoff after failures, capped at `maxBackoffMs`
 * - 429 responses with Retry-After wait at least that long before retrying
 * - pauses while the tab is hidden (document.visibilityState) and refreshes
 *   as soon as it becomes visible again
 * - aborts in-flight requests on unmount, disable, or tab hide
 * - exposes manual `refresh({ quiet })`
 *
 * The fetcher receives an AbortSignal and must return a promise. Errors are
 * surfaced as the original error object so callers can map status codes to
 * user-facing copy.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  computeBackoffDelayMs,
  isAbortError,
  retryAfterMsFromError,
} from "../lib/http";

const DEFAULT_INTERVAL_MS = 15000;
const DEFAULT_MAX_BACKOFF_MS = 120000;
const DEFAULT_MAX_RETRY_AFTER_MS = 300000;
const DEFAULT_JITTER_RATIO = 0.2;

function isDocumentHidden() {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

function withJitter(baseMs, jitterRatio) {
  const base = Math.max(0, Number(baseMs) || 0);
  const ratio = Math.min(1, Math.max(0, Number(jitterRatio) || 0));
  const offset = base * ratio * (Math.random() * 2 - 1);
  return Math.max(0, Math.round(base + offset));
}

export default function usePolling(fetcher, options = {}) {
  const {
    intervalMs = DEFAULT_INTERVAL_MS,
    enabled = true,
    immediate = true,
    jitterRatio = DEFAULT_JITTER_RATIO,
    maxBackoffMs = DEFAULT_MAX_BACKOFF_MS,
    maxRetryAfterMs = DEFAULT_MAX_RETRY_AFTER_MS,
    pauseWhenHidden = true,
  } = options;

  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(Boolean(enabled && immediate));
  const [refreshing, setRefreshing] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [lastUpdated, setLastUpdated] = useState(null);
  const [paused, setPaused] = useState(
    () => Boolean(pauseWhenHidden) && isDocumentHidden()
  );

  const fetcherRef = useRef(fetcher);
  const enabledRef = useRef(enabled);
  const pausedRef = useRef(paused);
  const configRef = useRef({
    intervalMs,
    jitterRatio,
    maxBackoffMs,
    maxRetryAfterMs,
  });
  const mountedRef = useRef(false);
  const startedRef = useRef(false);
  const timerRef = useRef(null);
  const controllerRef = useRef(null);
  const inFlightRef = useRef(null);
  const failuresRef = useRef(0);
  const runRef = useRef(null);

  // Keep the latest values available to timers/visibility handlers without
  // rescheduling them on every render.
  fetcherRef.current = fetcher;
  enabledRef.current = enabled;
  pausedRef.current = paused;
  configRef.current = {
    intervalMs,
    jitterRatio,
    maxBackoffMs,
    maxRetryAfterMs,
  };

  const clearTimer = useCallback(() => {
    if (timerRef.current != null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const schedule = useCallback(
    (delayMs) => {
      clearTimer();
      if (!mountedRef.current || !enabledRef.current || pausedRef.current) {
        return;
      }
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        runRef.current?.({ quiet: true });
      }, Math.max(0, Math.round(delayMs)));
    },
    [clearTimer]
  );

  const run = useCallback(
    ({ quiet = false } = {}) => {
      if (!mountedRef.current || !enabledRef.current || pausedRef.current) {
        return Promise.resolve(null);
      }
      if (inFlightRef.current) return inFlightRef.current;

      clearTimer();
      if (!quiet) setLoading(true);
      setRefreshing(true);

      const controller = new AbortController();
      controllerRef.current = controller;

      const promise = (async () => {
        try {
          // Yield once so `inFlightRef` is assigned before the fetcher can
          // throw synchronously (which would otherwise settle the promise
          // before the finally block could clear the in-flight marker).
          await Promise.resolve();
          const result = await fetcherRef.current(controller.signal);

          if (!mountedRef.current || controller.signal.aborted) return null;

          failuresRef.current = 0;
          setData(result);
          setError(null);
          setLastUpdated(Date.now());
          setRetrying(false);
          setRefreshing(false);
          setLoading(false);

          schedule(
            withJitter(
              configRef.current.intervalMs,
              configRef.current.jitterRatio
            )
          );
          return result;
        } catch (err) {
          if (
            !mountedRef.current ||
            controller.signal.aborted ||
            isAbortError(err)
          ) {
            if (mountedRef.current && controllerRef.current === controller) {
              setRefreshing(false);
            }
            return null;
          }

          failuresRef.current += 1;
          setError(err);
          setRefreshing(false);
          setLoading(false);
          setRetrying(true);

          const retryAfterMs = retryAfterMsFromError(err);
          let delayMs;
          if (retryAfterMs != null) {
            const capped = Math.min(
              retryAfterMs,
              configRef.current.maxRetryAfterMs
            );
            // Never retry before Retry-After; add up to 10% positive jitter.
            delayMs = capped + capped * 0.1 * Math.random();
          } else {
            delayMs = computeBackoffDelayMs(failuresRef.current, {
              baseMs: configRef.current.intervalMs,
              maxMs: configRef.current.maxBackoffMs,
              jitter: configRef.current.jitterRatio,
            });
          }
          schedule(delayMs);
          return null;
        } finally {
          if (controllerRef.current === controller) {
            controllerRef.current = null;
            inFlightRef.current = null;
          }
        }
      })();

      inFlightRef.current = promise;
      return promise;
    },
    [clearTimer, schedule]
  );

  useEffect(() => {
    runRef.current = run;
  }, [run]);

  // Mount/unmount lifecycle.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearTimer();
      const controller = controllerRef.current;
      controllerRef.current = null;
      inFlightRef.current = null;
      controller?.abort();
    };
  }, [clearTimer]);

  // Start polling once, and stop/restart when `enabled` changes.
  useEffect(() => {
    enabledRef.current = enabled;

    if (!enabled) {
      clearTimer();
      const controller = controllerRef.current;
      controllerRef.current = null;
      inFlightRef.current = null;
      controller?.abort();
      setRefreshing(false);
      setRetrying(false);
      return;
    }

    if (!startedRef.current) {
      startedRef.current = true;
      if (pauseWhenHidden && isDocumentHidden()) {
        pausedRef.current = true;
        setPaused(true);
        return;
      }
      if (immediate) {
        runRef.current?.({ quiet: true });
      } else {
        schedule(withJitter(intervalMs, jitterRatio));
      }
      return;
    }

    if (pauseWhenHidden && isDocumentHidden()) return;
    runRef.current?.({ quiet: true });
    // Only react to enabled changes; interval/immediate are read at start.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled]);

  // Pause on tab hide, refresh on tab show.
  useEffect(() => {
    if (!pauseWhenHidden || typeof document === "undefined") {
      pausedRef.current = false;
      setPaused(false);
      return undefined;
    }

    const handleVisibility = () => {
      if (isDocumentHidden()) {
        pausedRef.current = true;
        setPaused(true);
        clearTimer();
        const controller = controllerRef.current;
        controllerRef.current = null;
        inFlightRef.current = null;
        controller?.abort();
        setRefreshing(false);
        return;
      }

      pausedRef.current = false;
      setPaused(false);
      if (!enabledRef.current || !mountedRef.current) return;
      runRef.current?.({ quiet: true });
    };

    if (isDocumentHidden()) {
      pausedRef.current = true;
      setPaused(true);
    }

    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [pauseWhenHidden, clearTimer]);

  const refresh = useCallback(
    (opts = {}) => run({ quiet: Boolean(opts?.quiet) }),
    [run]
  );

  return {
    data,
    error,
    loading,
    refreshing,
    retrying,
    paused,
    lastUpdated,
    refresh,
  };
}
