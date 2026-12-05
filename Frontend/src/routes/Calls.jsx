import React, { useCallback, useEffect, useState } from "react";
import { Info, RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ENDPOINTS, get } from "../api";
import { Button } from "../components/ui/Button";
import { Panel } from "../components/ui/Panel";
import { StatusChip } from "../components/ui/StatusChip";
import { CallTable } from "../components/staff/CallTable";

const POLL_MS = 15000;

export default function Calls() {
  const [data, setData] = useState({ available: true, calls: [] });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const navigate = useNavigate();

  const loadCalls = useCallback(async ({ quiet = false } = {}) => {
    if (!quiet) setLoading(true);
    setRefreshing(true);
    try {
      const res = await get(`${ENDPOINTS.calls}?limit=100`);
      setData({
        available: Boolean(res?.available),
        calls: Array.isArray(res?.calls) ? res.calls : [],
      });
      setError("");
    } catch (err) {
      setError(err?.message || "Could not load call history.");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadCalls();
    const timer = setInterval(() => loadCalls({ quiet: true }), POLL_MS);
    return () => clearInterval(timer);
  }, [loadCalls]);

  const handleRowClick = (call) => {
    if (call?.id) {
      navigate(`/staff/calls/${encodeURIComponent(call.id)}`);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="m-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
            Call History
          </h2>
          <p className="mt-1 mb-0 text-sm text-muted">
            Live sessions recorded by the AI receptionist worker, with outcomes,
            durations, and measured cost.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <StatusChip variant={data.available ? "confirmed" : "idle"}>
            {data.available ? `${data.calls.length} sessions` : "Telemetry unavailable"}
          </StatusChip>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => loadCalls()}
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

      {!data.available && !error && (
        <div className="flex items-start gap-3 rounded-2xl border border-border bg-surface px-4 py-3.5 text-xs leading-relaxed text-muted shadow-[var(--shadow-sm)]">
          <Info size={16} className="mt-0.5 shrink-0 text-primary" />
          <span>
            Agent telemetry tables are not present in this database yet. Run{" "}
            <code className="rounded bg-surface-soft px-1.5 py-0.5 font-mono">
              python services/agent/scripts/apply_agent_schema.py
            </code>{" "}
            and start the worker; recorded calls appear here automatically.
          </span>
        </div>
      )}

      <Panel className="overflow-hidden p-0">
        <div className="border-b border-border px-6 py-4">
          <h3 className="m-0 font-display text-base font-bold text-ink">
            Recorded Sessions
          </h3>
        </div>
        <div className="p-4 sm:p-6">
          <CallTable calls={data.calls} loading={loading} onRowClick={handleRowClick} />
        </div>
      </Panel>
    </div>
  );
}
