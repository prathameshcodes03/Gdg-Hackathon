import React from "react";
import { PhoneIncoming } from "lucide-react";
import { EmptyState } from "../ui/EmptyState";
import { StatusChip } from "../ui/StatusChip";

export function CallTable({ calls = [], loading = false, onRowClick }) {
  if (loading) {
    return (
      <div className="flex flex-col gap-3 p-4">
        <div className="h-10 w-full animate-pulse rounded-xl bg-surface-soft" />
        <div className="h-12 w-full animate-pulse rounded-xl bg-surface-soft/80" />
        <div className="h-12 w-4/5 animate-pulse rounded-xl bg-surface-soft/70" />
      </div>
    );
  }

  if (calls.length === 0) {
    return (
      <EmptyState
        icon={PhoneIncoming}
        title="No call records yet"
        description="Start a browser voice call from the Patient Desk. Sessions appear here after the Sarvam worker joins the room and records telemetry."
      />
    );
  }

  const outcomeVariant = {
    resolved: "confirmed",
    transferred: "pending",
    failed: "cancelled",
    abandoned: "no-show",
    in_progress: "connecting",
  };

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left">
        <thead>
          <tr className="border-b border-border bg-surface-soft/50 text-xs font-semibold uppercase tracking-wider text-muted">
            <th className="px-4 py-3">Time</th>
            <th className="px-4 py-3">Session</th>
            <th className="px-4 py-3">Outcome</th>
            <th className="numeric px-4 py-3">Duration</th>
            <th className="px-4 py-3">Resolution</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border text-sm">
          {calls.map((c) => {
            const outcomeKey = (c.outcome || "pending").toLowerCase();
            return (
              <tr
                key={c.id}
                className="cursor-pointer transition-colors hover:bg-surface-soft/60"
                onClick={() => onRowClick?.(c)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onRowClick?.(c);
                  }
                }}
                tabIndex={0}
              >
                <td className="numeric px-4 py-3.5 text-muted">
                  {new Date(c.created_at || c.timestamp).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </td>
                <td className="px-4 py-3.5 font-medium text-ink">
                  Session {String(c.id).slice(-6)}
                </td>
                <td className="px-4 py-3.5">
                  <StatusChip
                    variant={outcomeVariant[outcomeKey] || "pending"}
                    size="small"
                  >
                    {String(c.outcome || "pending").replace(/_/g, " ")}
                  </StatusChip>
                </td>
                <td className="numeric px-4 py-3.5 text-ink">
                  {c.duration_minutes ?? "—"} min
                </td>
                <td className="px-4 py-3.5 text-ink">
                  {c.resolved ? "Resolved" : c.transferred ? "Transferred" : "Open"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default CallTable;
