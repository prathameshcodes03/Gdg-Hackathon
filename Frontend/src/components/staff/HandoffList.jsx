import React from "react";
import { Headphones } from "lucide-react";
import { EmptyState } from "../ui/EmptyState";
import { StatusChip } from "../ui/StatusChip";

const REASON_LABELS = {
  caller_request: "Caller requested staff",
  verification_failed: "Identity verification failed",
  tool_failure: "Workflow tool failed",
  complex_request: "Complex request",
};

const STATUS_CHIP = {
  open: "pending",
  claimed: "confirmed",
  closed: "idle",
};

export function HandoffList({ handoffs = [], selectedId = null, onSelect, loading = false }) {
  if (loading) {
    return (
      <div className="flex flex-col gap-3">
        <div className="h-16 w-full animate-pulse rounded-xl bg-surface-soft" />
        <div className="h-16 w-full animate-pulse rounded-xl bg-surface-soft/80" />
        <div className="h-4 w-1/2 animate-pulse rounded-md bg-surface-soft" />
      </div>
    );
  }

  if (handoffs.length === 0) {
    return (
      <EmptyState
        icon={Headphones}
        title="No active handoff tickets"
        description="When a caller asks for a human, or verification fails twice, a ticket appears here. Staff can join the live LiveKit room."
      />
    );
  }

  return (
    <div className="flex flex-col gap-2.5">
      {handoffs.map((h) => {
        const active = selectedId === h.id;
        const statusKey = String(h.status || "open").toLowerCase();
        return (
          <button
            key={h.id}
            type="button"
            onClick={() => onSelect?.(h)}
            className={[
              "flex w-full items-start justify-between gap-3 rounded-xl border p-3.5 text-left transition-all duration-150",
              active
                ? "border-primary bg-primary-soft/60"
                : "border-border bg-surface hover:border-primary/40 hover:bg-surface-soft/60",
            ].join(" ")}
          >
            <div className="min-w-0 flex-1">
              <p className="m-0 truncate text-sm font-semibold text-ink">
                {REASON_LABELS[h.reason] || h.reason || "Human assistance requested"}
              </p>
              <p className="numeric mt-1 mb-0 text-xs text-muted">
                {h.created_at
                  ? new Date(h.created_at).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                    })
                  : "—"}
              </p>
            </div>
            <div className="flex flex-col items-end gap-1.5">
              <span className="numeric text-xs font-semibold text-ink">
                Call {String(h.call_id || h.id).slice(-6)}
              </span>
              <StatusChip variant={STATUS_CHIP[statusKey] || "default"} size="small">
                {statusKey}
              </StatusChip>
            </div>
          </button>
        );
      })}
    </div>
  );
}

export default HandoffList;
