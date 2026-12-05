import React, { useEffect, useState } from "react";
import { Info } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Panel } from "../components/ui/Panel";
import { StatusChip } from "../components/ui/StatusChip";
import { CallTable } from "../components/staff/CallTable";

export default function Calls() {
  const [calls, setCalls] = useState([]);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    setLoading(true);
    const t = setTimeout(() => {
      setLoading(false);
      setCalls([]);
    }, 350);
    return () => clearTimeout(t);
  }, []);

  const handleRowClick = (call) => {
    if (call?.id) {
      navigate(`/staff/calls/${call.id}`);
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
            Review past patient calls, outcomes, durations, and booked appointments.
          </p>
        </div>
        <StatusChip variant="idle">No backend call-log API</StatusChip>
      </div>

      <div className="flex items-start gap-3 rounded-2xl border border-border bg-surface px-4 py-3.5 text-xs leading-relaxed text-muted shadow-[var(--shadow-sm)]">
        <Info size={16} className="mt-0.5 shrink-0 text-primary" />
        <span>
          Call history is intentionally empty because the backend does not currently expose a call-history persistence endpoint. No synthetic records are fabricated.
        </span>
      </div>

      <Panel className="overflow-hidden p-0">
        <div className="border-b border-border px-6 py-4">
          <h3 className="m-0 font-display text-base font-bold text-ink">
            Recorded Sessions
          </h3>
        </div>
        <div className="p-4 sm:p-6">
          <CallTable calls={calls} loading={loading} onRowClick={handleRowClick} />
        </div>
      </Panel>
    </div>
  );
}
