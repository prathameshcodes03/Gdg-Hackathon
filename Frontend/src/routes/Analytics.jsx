import React, { useCallback, useEffect, useState } from "react";
import { Activity, BarChart3, CheckCircle2, Clock, Info, Phone, RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ENDPOINTS, get } from "../api";
import { Button } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { Skeleton } from "../components/ui/Skeleton";
import { StatusChip } from "../components/ui/StatusChip";
import { MetricCard } from "../components/staff/MetricCard";
import { CallTable } from "../components/staff/CallTable";

const POLL_MS = 20000;

const OUTCOME_LABELS = {
  resolved: "Resolved",
  transferred: "Transferred",
  failed: "Failed",
  abandoned: "Abandoned",
  in_progress: "In progress",
};

const OUTCOME_BAR = {
  resolved: "bg-success",
  transferred: "bg-warning",
  failed: "bg-danger",
  abandoned: "bg-muted/50",
  in_progress: "bg-primary",
};

function numberOrDash(value, suffix = "") {
  if (value === null || value === undefined) return "—";
  return `${value}${suffix}`;
}

function LatencyBar({ label, value, max, hint }) {
  const width = value && max ? Math.max(6, Math.round((value / max) * 100)) : 0;
  return (
    <div>
      <div className="flex items-center justify-between text-xs">
        <span className="font-medium text-ink">{label}</span>
        <span className="numeric font-semibold text-muted">{numberOrDash(value, " ms")}</span>
      </div>
      <div className="mt-1.5 h-2.5 w-full overflow-hidden rounded-full bg-surface-soft">
        <div
          className="h-full rounded-full bg-primary transition-all duration-500"
          style={{ width: `${width}%` }}
        />
      </div>
      {hint && <p className="mt-1 mb-0 text-[0.6875rem] text-muted">{hint}</p>}
    </div>
  );
}

export default function Analytics() {
  const navigate = useNavigate();
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const loadSummary = useCallback(async ({ quiet = false } = {}) => {
    if (!quiet) setLoading(true);
    setRefreshing(true);
    try {
      const data = await get(ENDPOINTS.analyticsSummary);
      setSummary(data);
      setError("");
    } catch (err) {
      setError(err?.message || "Could not load voice analytics.");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadSummary();
    const timer = setInterval(() => loadSummary({ quiet: true }), POLL_MS);
    return () => clearInterval(timer);
  }, [loadSummary]);

  const available = Boolean(summary?.available);
  const latency = summary?.latency || {};
  const latencyMax = Math.max(
    latency.avg_stt_ms || 0,
    latency.avg_llm_ttft_ms || 0,
    latency.avg_tts_ttfb_ms || 0,
    latency.avg_response_ms || 0,
    1
  );
  const outcomes = summary?.outcomes || [];
  const outcomeTotal = outcomes.reduce((sum, item) => sum + item.count, 0);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="m-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
            Voice Analytics
          </h2>
          <p className="mt-1 mb-0 text-sm text-muted">
            Measured call volume, resolution, cost, and end-to-end response latency
            from the Sarvam worker.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <StatusChip variant={available ? "confirmed" : "idle"}>
            {available ? "Live telemetry" : "Telemetry unavailable"}
          </StatusChip>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => loadSummary()}
          >
            <RefreshCw size={14} />
            Refresh
          </Button>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-3 rounded-2xl border border-danger/25 bg-danger-soft px-4 py-3.5 text-xs leading-relaxed text-danger">
          <Info size={16} className="mt-0.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {!available && !error && !loading && (
        <div className="flex items-start gap-3 rounded-2xl border border-border bg-surface px-4 py-3.5 text-xs leading-relaxed text-muted shadow-[var(--shadow-sm)]">
          <Info size={16} className="mt-0.5 shrink-0 text-primary" />
          <span>
            Agent telemetry tables are not present in this database yet. Apply{" "}
            <code className="rounded bg-surface-soft px-1.5 py-0.5 font-mono">
              db/migrations/0002_agent.sql
            </code>{" "}
            and run a voice call; analytics are computed from real recorded calls only.
          </span>
        </div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[1, 2, 3, 4].map((n) => (
            <Skeleton key={n} height="116px" />
          ))}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <MetricCard
              label="Total calls"
              value={available ? String(summary.total_calls ?? 0) : "—"}
              subtitle={
                available
                  ? `${summary.active_calls || 0} active · ${summary.ended_calls || 0} ended`
                  : "Requires agent telemetry tables"
              }
              icon={Phone}
            />
            <MetricCard
              label="Resolved rate"
              value={
                available
                  ? summary.resolution_rate === null
                    ? "—"
                    : `${summary.resolution_rate}%`
                  : "—"
              }
              subtitle={
                available
                  ? `${summary.resolved_calls || 0} resolved · ${summary.transferred_calls || 0} transferred`
                  : "Requires completed calls"
              }
              icon={CheckCircle2}
            />
            <MetricCard
              label="Cost per resolved call"
              value={
                available && summary.cost_per_resolved_call_inr != null
                  ? `₹${Number(summary.cost_per_resolved_call_inr).toFixed(2)}`
                  : "—"
              }
              subtitle={
                available
                  ? `${summary.measured_calls || 0} measured calls · ₹${Number(
                      summary.measured_cost_inr || 0
                    ).toFixed(2)} total`
                  : "Requires measured calls"
              }
              icon={BarChart3}
            />
            <MetricCard
              label="P95 response"
              value={numberOrDash(latency.p95_response_ms, " ms")}
              subtitle={
                available
                  ? `turns.e2e_latency_ms · ${latency.measured_turns || 0} measured turns`
                  : "Requires live turns"
              }
              icon={Clock}
            />
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Panel>
              <h3 className="m-0 font-display text-base font-bold text-ink">
                Call Outcomes
              </h3>
              {outcomeTotal === 0 ? (
                <EmptyState
                  icon={BarChart3}
                  title="No outcome data"
                  description="Outcome distributions appear after completed voice sessions are recorded in Neon."
                />
              ) : (
                <div className="mt-4 flex flex-col gap-3.5">
                  {outcomes.map((item) => {
                    const percent = outcomeTotal
                      ? Math.round((item.count / outcomeTotal) * 100)
                      : 0;
                    return (
                      <div key={item.outcome}>
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-medium text-ink">
                            {OUTCOME_LABELS[item.outcome] || item.outcome}
                          </span>
                          <span className="numeric font-semibold text-muted">
                            {item.count} · {percent}%
                          </span>
                        </div>
                        <div className="mt-1.5 h-2.5 w-full overflow-hidden rounded-full bg-surface-soft">
                          <div
                            className={[
                              "h-full rounded-full transition-all duration-500",
                              OUTCOME_BAR[item.outcome] || "bg-primary",
                            ].join(" ")}
                            style={{ width: `${percent}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </Panel>

            <Panel>
              <div className="flex items-center justify-between">
                <h3 className="m-0 font-display text-base font-bold text-ink">
                  Latency Waterfall
                </h3>
                <span className="text-[0.6875rem] font-medium text-muted">
                  Averages from recorded turns
                </span>
              </div>
              {latency.measured_turns ? (
                <div className="mt-4 flex flex-col gap-4">
                  <LatencyBar
                    label="End-to-end response"
                    value={latency.avg_response_ms}
                    max={latencyMax}
                    hint="Total caller-stop → agent-first-audio, measured by the worker."
                  />
                  <LatencyBar label="STT final" value={latency.avg_stt_ms} max={latencyMax} />
                  <LatencyBar
                    label="LLM first token"
                    value={latency.avg_llm_ttft_ms}
                    max={latencyMax}
                  />
                  <LatencyBar label="TTS first byte" value={latency.avg_tts_ttfb_ms} max={latencyMax} />
                </div>
              ) : (
                <EmptyState
                  icon={Activity}
                  title="No latency data"
                  description="The worker records STT, LLM, TTS, and end-to-end timings on each turn."
                />
              )}
            </Panel>
          </div>

          <Panel>
            <div className="flex items-center justify-between">
              <h3 className="m-0 font-display text-base font-bold text-ink">
                Recent Calls
              </h3>
              <span className="text-xs text-muted">
                {summary?.recent_calls?.length || 0} most recent
              </span>
            </div>
            <div className="mt-3">
              <CallTable
                calls={summary?.recent_calls || []}
                onRowClick={(call) =>
                  navigate(`/staff/calls/${encodeURIComponent(call.id)}`)
                }
              />
            </div>
          </Panel>
        </>
      )}
    </div>
  );
}
