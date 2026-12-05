import React, { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, PhoneOff } from "lucide-react";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { SkeletonText } from "../components/ui/Skeleton";
import { Transcript } from "../components/voice/Transcript";
import { AppointmentCard } from "../components/voice/AppointmentCard";

export default function CallDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [call, setCall] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    const t = setTimeout(() => {
      setLoading(false);
      setCall(null);
    }, 350);
    return () => clearTimeout(t);
  }, [id]);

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
          Call #{id}
        </h2>
      </div>

      {loading ? (
        <Panel>
          <SkeletonText lines={4} />
        </Panel>
      ) : call ? (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Panel>
            <h3 className="m-0 font-display text-base font-bold text-ink">Transcript</h3>
            <Transcript turns={call.transcript || []} />
          </Panel>
          <Panel>
            <h3 className="m-0 font-display text-base font-bold text-ink">Appointment</h3>
            <AppointmentCard
              appointment={call.appointment}
              status={call.appointment ? "confirmed" : undefined}
            />
          </Panel>
        </div>
      ) : (
        <Panel>
          <EmptyState
            icon={PhoneOff}
            title="Call record not available"
            description="No call record was found for this ID because call-detail persistence is not yet implemented on the backend."
            action={() => navigate("/staff/calls")}
            actionLabel="Return to call history"
          />
        </Panel>
      )}
    </div>
  );
}
