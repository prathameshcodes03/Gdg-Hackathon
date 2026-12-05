import React, { useEffect, useState } from "react";
import { Headphones, Info } from "lucide-react";
import { Dialog } from "../components/ui/Dialog";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { StatusChip } from "../components/ui/StatusChip";
import { HandoffDetail } from "../components/staff/HandoffDetail";
import { HandoffList } from "../components/staff/HandoffList";

export default function Handoffs() {
  const [handoffs, setHandoffs] = useState([]);
  const [selected, setSelected] = useState(null);
  const [loading, setLoading] = useState(true);
  const [noticeOpen, setNoticeOpen] = useState(false);

  useEffect(() => {
    setLoading(true);
    const t = setTimeout(() => {
      setLoading(false);
      setHandoffs([]);
    }, 350);
    return () => clearTimeout(t);
  }, []);

  const handleJoin = () => {
    setNoticeOpen(true);
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="m-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
            Handoff Queue
          </h2>
          <p className="mt-1 mb-0 text-sm text-muted">
            Patients requesting live assistance from clinic receptionists or doctors.
          </p>
        </div>
        <StatusChip variant="pending">Awaiting LiveKit backend</StatusChip>
      </div>

      <div className="flex items-start gap-3 rounded-2xl border border-warning/30 bg-warning-soft/75 p-4 text-xs leading-relaxed text-warning">
        <Info size={16} className="mt-0.5 shrink-0" />
        <span>
          Real-time call handoffs require a server-minted LiveKit supervisor token endpoint, which is not yet implemented on the backend. Queue items will populate automatically once enabled.
        </span>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start">
        <aside className="lg:col-span-5">
          <Panel>
            <div className="flex items-center justify-between border-b border-border pb-3">
              <h3 className="m-0 font-display text-base font-bold text-ink">
                Waiting Queue
              </h3>
              <span className="numeric text-xs font-semibold text-muted">
                {handoffs.length} active
              </span>
            </div>
            <HandoffList
              handoffs={handoffs}
              selectedId={selected?.id}
              onSelect={setSelected}
              loading={loading}
            />
          </Panel>
        </aside>

        <section className="lg:col-span-7">
          {selected ? (
            <HandoffDetail
              handoff={selected}
              onJoin={handleJoin}
              onClose={() => setSelected(null)}
            />
          ) : (
            <Panel>
              <EmptyState
                icon={Headphones}
                title="Select a handoff ticket"
                description="When a patient requests human assistance during a live call, select their ticket from the queue to inspect context and join."
              />
            </Panel>
          )}
        </section>
      </div>

      <Dialog
        open={noticeOpen}
        onClose={() => setNoticeOpen(false)}
        title="Supervisor call join unavailable"
        description="Joining an active voice room requires a backend LiveKit supervisor-token endpoint."
      >
        <p className="m-0 text-sm leading-relaxed text-muted">
          The current backend phase covers appointment scheduling, authentication, and RBAC. Live audio room joining will activate once the LiveKit token service is added.
        </p>
      </Dialog>
    </div>
  );
}
