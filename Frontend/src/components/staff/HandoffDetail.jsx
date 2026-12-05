import React from "react";
import { ArrowLeft, Headphones } from "lucide-react";
import { StatusChip } from "../ui/StatusChip";
import { Button } from "../ui/Button";

export function HandoffDetail({ handoff, onJoin, onClose, loading = false }) {
  if (!handoff) return null;

  return (
    <div className="flex flex-col gap-5 rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)]">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
          <ArrowLeft size={15} />
          Back to handoffs
        </button>
        <h2 className="m-0 font-display text-xl font-bold text-ink">
          Handoff #{String(handoff.id).slice(-6)}
        </h2>
      </div>

      <dl className="m-0 grid grid-cols-1 gap-4 text-sm sm:grid-cols-[140px_1fr]">
        <dt className="font-medium text-muted">Reason</dt>
        <dd className="m-0 font-medium text-ink">{handoff.reason || "Not specified"}</dd>

        <dt className="font-medium text-muted">Requested</dt>
        <dd className="numeric m-0 text-ink">
          {new Date(handoff.created_at || handoff.timestamp).toLocaleString()}
        </dd>

        <dt className="font-medium text-muted">Patient</dt>
        <dd className="m-0 text-ink">
          Patient {String(handoff.patient_id || handoff.id).slice(-4)} (masked)
        </dd>

        <dt className="font-medium text-muted">Status</dt>
        <dd className="m-0">
          <StatusChip
            variant={handoff.status === "connected" ? "confirmed" : "pending"}
            size="small"
          >
            {handoff.status || "pending"}
          </StatusChip>
        </dd>

        <dt className="font-medium text-muted">Summary</dt>
        <dd className="m-0 whitespace-pre-wrap leading-relaxed text-ink">
          {handoff.summary || "No summary available."}
        </dd>

        <dt className="font-medium text-muted">Room</dt>
        <dd className="numeric m-0 font-mono text-ink">{handoff.room || "—"}</dd>
      </dl>

      <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4">
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
        {handoff.status !== "connected" ? (
          <Button onClick={() => onJoin?.(handoff)} loading={loading}>
            <Headphones size={16} />
            Join call
          </Button>
        ) : (
          <StatusChip variant="confirmed">
            <Headphones size={14} />
            Human connected
          </StatusChip>
        )}
      </div>
    </div>
  );
}

export default HandoffDetail;
