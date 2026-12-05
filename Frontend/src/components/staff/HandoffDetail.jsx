import React from "react";
import { ArrowLeft, Headphones } from "lucide-react";
import { StatusChip } from "../ui/StatusChip";
import { Button } from "../ui/Button";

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

export function HandoffDetail({ handoff, onJoin, onClose, loading = false, joinedId = null }) {
  if (!handoff) return null;

  const isJoined = joinedId && joinedId === handoff.id;
  const isClosed = handoff.status === "closed";
  const isClaimed = handoff.status === "claimed";
  const statusKey = String(handoff.status || "open").toLowerCase();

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
        <dd className="m-0 font-medium text-ink">
          {REASON_LABELS[handoff.reason] || handoff.reason || "Not specified"}
        </dd>

        <dt className="font-medium text-muted">Requested</dt>
        <dd className="numeric m-0 text-ink">
          {handoff.created_at
            ? new Date(handoff.created_at).toLocaleString()
            : "—"}
        </dd>

        <dt className="font-medium text-muted">Caller</dt>
        <dd className="m-0 text-ink">
          {handoff.call_id
            ? `Call ${String(handoff.call_id).slice(-6)} (masked)`
            : "Live caller"}
        </dd>

        <dt className="font-medium text-muted">Status</dt>
        <dd className="m-0">
          <StatusChip variant={STATUS_CHIP[statusKey] || "default"} size="small">
            {statusKey}
          </StatusChip>
        </dd>

        <dt className="font-medium text-muted">Summary</dt>
        <dd className="m-0 whitespace-pre-wrap leading-relaxed text-ink">
          {handoff.summary || "No summary available."}
        </dd>

        <dt className="font-medium text-muted">Room</dt>
        <dd className="numeric m-0 font-mono text-xs text-ink">
          {handoff.room || handoff.call_id || "—"}
        </dd>
      </dl>

      {isClaimed && !isJoined && (
        <div className="rounded-xl border border-border bg-surface-soft/70 px-3.5 py-2.5 text-xs text-muted">
          Another staff member has claimed this ticket. You can still join the same
          LiveKit room if the caller needs more help.
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3 border-t border-border pt-4">
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
        {isJoined ? (
          <StatusChip variant="confirmed">
            <Headphones size={14} />
            You are on this call
          </StatusChip>
        ) : (
          <Button onClick={() => onJoin?.(handoff)} loading={loading} disabled={isClosed}>
            <Headphones size={16} />
            {isClosed ? "Ticket closed" : "Join live call"}
          </Button>
        )}
      </div>
    </div>
  );
}

export default HandoffDetail;
