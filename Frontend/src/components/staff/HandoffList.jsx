import React from "react";
import { Headphones } from "lucide-react";
import { EmptyState } from "../ui/EmptyState";
import { StatusChip } from "../ui/StatusChip";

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
        description="No patients are currently waiting for human staff intervention. Live handoffs require backend LiveKit room-token support."
      />
    );
  }

  return (
    <div className="flex flex-col gap-2.5">
      {handoffs.map((h) => {
        const active = selectedId === h.id;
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
                {h.reason || "Human assistance requested"}
              </p>
              <p className="numeric mt-1 mb-0 text-xs text-muted">
                {new Date(h.created_at || h.timestamp).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </p>
            </div>
            <div className="flex flex-col items-end gap-1.5">
              <span className="text-xs font-semibold text-ink">
                Patient {String(h.patient_id || h.id).slice(-4)}
              </span>
              {h.status && (
                <StatusChip variant={h.status} size="small">
                  {h.status}
                </StatusChip>
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
}

export default HandoffList;
