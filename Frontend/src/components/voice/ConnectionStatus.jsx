import React from "react";

export function ConnectionStatus({ connected, reconnecting, unavailable = false }) {
  if (unavailable) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-warning/30 bg-warning-soft px-2.5 py-1 text-xs font-semibold text-warning"
        aria-live="polite"
      >
        <span className="h-2 w-2 rounded-full bg-warning" />
        Awaiting LiveKit
      </span>
    );
  }
  if (reconnecting) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-primary/25 bg-primary-soft px-2.5 py-1 text-xs font-semibold text-primary"
        aria-live="polite"
      >
        <span className="h-2 w-2 animate-pulse rounded-full bg-primary" />
        Reconnecting…
      </span>
    );
  }
  if (!connected) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-soft px-2.5 py-1 text-xs font-semibold text-muted"
        aria-live="polite"
      >
        <span className="h-2 w-2 rounded-full bg-muted/60" />
        Standby
      </span>
    );
  }
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-success/25 bg-success-soft px-2.5 py-1 text-xs font-semibold text-success"
      aria-live="polite"
    >
      <span className="h-2 w-2 animate-pulse rounded-full bg-success" />
      Session active
    </span>
  );
}
