import React, { useEffect, useState } from "react";
import { Activity, BarChart3, CheckCircle2, Clock, Info, Phone } from "lucide-react";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { Skeleton } from "../components/ui/Skeleton";
import { StatusChip } from "../components/ui/StatusChip";
import { MetricCard } from "../components/staff/MetricCard";

export default function Analytics() {
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    const t = setTimeout(() => {
      setLoading(false);
    }, 350);
    return () => clearTimeout(t);
  }, []);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="m-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
            Voice Analytics
          </h2>
          <p className="mt-1 mb-0 text-sm text-muted">
            Call volume, resolution rate, response latency, and operational telemetry.
          </p>
        </div>
        <StatusChip variant="idle">Telemetry awaiting backend</StatusChip>
      </div>

      <div className="flex items-start gap-3 rounded-2xl border border-border bg-surface px-4 py-3.5 text-xs leading-relaxed text-muted shadow-[var(--shadow-sm)]">
        <Info size={16} className="mt-0.5 shrink-0 text-primary" />
        <span>
          Voice analytics metrics remain marked unavailable until call-telemetry instrumentation is added to the backend. No synthetic figures are shown.
        </span>
      </div>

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
              value="Not available"
              subtitle="Requires call logging endpoint"
              icon={Phone}
            />
            <MetricCard
              label="Resolved rate"
              value="Not available"
              subtitle="Requires call outcome tracking"
              icon={CheckCircle2}
            />
            <MetricCard
              label="Cost per call"
              value="Not available"
              subtitle="Requires voice provider metering"
              icon={BarChart3}
            />
            <MetricCard
              label="P95 latency"
              value="Not available"
              subtitle="Requires LiveKit telemetry"
              icon={Clock}
            />
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Panel>
              <h3 className="m-0 font-display text-base font-bold text-ink">
                Call Outcomes
              </h3>
              <EmptyState
                icon={BarChart3}
                title="No outcome data"
                description="Outcome distributions will appear once voice call records are persisted."
              />
            </Panel>

            <Panel>
              <h3 className="m-0 font-display text-base font-bold text-ink">
                Latency Waterfall
              </h3>
              <EmptyState
                icon={Activity}
                title="No latency data"
                description="STT, LLM, and TTS turn latencies require backend voice instrumentation."
              />
            </Panel>
          </div>

          <Panel>
            <h3 className="m-0 font-display text-base font-bold text-ink">
              Recent Calls
            </h3>
            <EmptyState
              icon={Phone}
              title="No recent calls"
              description="Recent call summaries require a backend call-history endpoint."
            />
          </Panel>
        </>
      )}
    </div>
  );
}
