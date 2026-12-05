import React, { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Clock3, IndianRupee, PhoneOff } from "lucide-react";
import { ENDPOINTS, get } from "../api";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { SkeletonText } from "../components/ui/Skeleton";
import { StatusChip } from "../components/ui/StatusChip";
import { Transcript } from "../components/voice/Transcript";
import { AppointmentCard } from "../components/voice/AppointmentCard";

const OUTCOME_VARIANT = {
  resolved: "confirmed",
  transferred: "pending",
  failed: "cancelled",
  abandoned: "no-show",
  in_progress: "connecting",
};

const REASON_LABELS = {
  caller_request: "Caller requested staff",
  verification_failed: "Identity verification failed",
  tool_failure: "Workflow tool failed",
  complex_request: "Complex request",
};

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  return `${minutes}:${String(remaining).padStart(2, "0")}`;
}

function formatTranscriptTime(value) {
  if (!value) return undefined;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return undefined;
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function CallDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    get(ENDPOINTS.call(id))
      .then((res) => {
        if (!active) return;
        setData(res);
      })
      .catch((err) => {
        if (!active) return;
        setData(null);
        setError(err?.message || "Call record not available.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [id]);

  const call = data?.call;
  const transcript = (data?.transcript || []).map((turn) => ({
    ...turn,
    time: formatTranscriptTime(turn.time || turn.created_at),
  }));
  const handoffs = data?.handoffs || [];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => navigate("/staff/calls")}
        >
          <ArrowLeft size={15} />
          Back to call history
        </button>
        <h2 className="m-0 font-display text-xl font-bold text-ink">
          Call #{String(id).slice(-12)}
        </h2>
      </div>

      {loading ? (
        <Panel>
          <SkeletonText lines={4} />
        </Panel>
      ) : call ? (
        <>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start">
            <div className="lg:col-span-4">
              <Panel>
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Session
                  </h3>
                  <StatusChip
                    variant={OUTCOME_VARIANT[(call.outcome || "").toLowerCase()] || "pending"}
                    size="small"
                  >
                    {String(call.outcome || "in progress").replace(/_/g, " ")}
                  </StatusChip>
                </div>

                <dl className="m-0 mt-4 grid grid-cols-[110px_1fr] gap-x-3 gap-y-3 text-sm">
                  <dt className="font-medium text-muted">Room</dt>
                  <dd className="numeric m-0 break-all font-mono text-xs text-ink">
                    {call.room_name || call.id}
                  </dd>

                  <dt className="font-medium text-muted">Started</dt>
                  <dd className="numeric m-0 text-ink">
                    {call.started_at
                      ? new Date(call.started_at).toLocaleString()
                      : "—"}
                  </dd>

                  <dt className="font-medium text-muted">Ended</dt>
                  <dd className="numeric m-0 text-ink">
                    {call.ended_at
                      ? new Date(call.ended_at).toLocaleString()
                      : "In progress"}
                  </dd>

                  <dt className="font-medium text-muted">Duration</dt>
                  <dd className="numeric m-0 flex items-center gap-1.5 text-ink">
                    <Clock3 size={14} className="text-primary" />
                    {formatDuration(call.duration_seconds)}
                  </dd>

                  <dt className="font-medium text-muted">Measured cost</dt>
                  <dd className="numeric m-0 flex items-center gap-1 text-ink">
                    <IndianRupee size={13} className="text-primary" />
                    {Number(call.cost_inr || 0).toFixed(2)}
                  </dd>

                  <dt className="font-medium text-muted">Resolution</dt>
                  <dd className="m-0 text-ink">
                    {call.resolved
                      ? "Resolved by backend-verified workflow"
                      : call.transferred
                      ? "Transferred to clinic staff"
                      : "Not resolved"}
                  </dd>
                </dl>
              </Panel>

              {handoffs.length > 0 && (
                <Panel className="mt-6">
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Handoff tickets
                  </h3>
                  <div className="mt-3 flex flex-col gap-2.5">
                    {handoffs.map((ticket) => (
                      <div
                        key={ticket.id}
                        className="rounded-xl border border-border bg-surface-soft/60 p-3 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-ink">
                            {REASON_LABELS[ticket.reason] || ticket.reason}
                          </span>
                          <StatusChip
                            variant={
                              ticket.status === "closed"
                                ? "idle"
                                : ticket.status === "claimed"
                                ? "confirmed"
                                : "pending"
                            }
                            size="small"
                          >
                            {ticket.status}
                          </StatusChip>
                        </div>
                        <p className="mt-1.5 mb-0 leading-relaxed text-muted">
                          {ticket.summary}
                        </p>
                      </div>
                    ))}
                  </div>
                </Panel>
              )}
            </div>

            <div className="lg:col-span-8">
              <Panel>
                <div className="flex items-center justify-between border-b border-border pb-3">
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Transcript
                  </h3>
                  <span className="numeric text-xs font-semibold text-muted">
                    {transcript.length} turn{transcript.length !== 1 ? "s" : ""}
                  </span>
                </div>
                <div className="mt-4">
                  {transcript.length === 0 ? (
                    <EmptyState
                      icon={PhoneOff}
                      title="No transcript turns recorded"
                      description="The worker records final caller and agent turns in Neon. A session that just started may not have persisted turns yet."
                    />
                  ) : (
                    <Transcript turns={transcript} className="max-h-[520px]" />
                  )}
                </div>
              </Panel>

              {data.appointment && (
                <Panel className="mt-6">
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Appointment
                  </h3>
                  <div className="mt-4">
                    <AppointmentCard appointment={data.appointment} status="confirmed" />
                  </div>
                </Panel>
              )}
            </div>
          </div>
        </>
      ) : (
        <Panel>
          <EmptyState
            icon={PhoneOff}
            title="Call record not available"
            description={error || "No call record was found for this session id."}
            action={() => navigate("/staff/calls")}
            actionLabel="Return to call history"
          />
        </Panel>
      )}
    </div>
  );
}
