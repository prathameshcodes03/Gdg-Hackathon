import React, { useEffect, useState } from "react";
import { CalendarDays, Clock3, Info, Stethoscope } from "lucide-react";
import { get, ENDPOINTS } from "../api";
import { useProfile } from "../auth/ProfileContext";
import ProfileAvatar from "../components/brand/ProfileAvatar";
import { Panel } from "../components/ui/Panel";

const WEEKDAYS = ["", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function useSchedule() {
  const { user } = useProfile();
  const [schedule, setSchedule] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!user?.dentist_id) return;
    let active = true;
    setLoading(true);
    setError("");
    get(ENDPOINTS.dentistSchedule(user.dentist_id))
      .then((result) => { if (active) setSchedule(Array.isArray(result) ? result : []); })
      .catch((err) => { if (active) setError(err.message || "The schedule could not be loaded."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [user?.dentist_id]);

  return { schedule, loading, error, user };
}

function ScheduleRows({ schedule, loading, error, dentistId }) {
  if (!dentistId) return <p className="m-0 text-sm text-muted">No dentist profile is linked to this account. Ask an administrator to review the account setup.</p>;
  if (loading) return <p className="m-0 text-sm text-muted">Loading your schedule…</p>;
  if (error) return <p role="alert" className="m-0 text-sm text-danger">{error}</p>;
  const activeDays = schedule.filter((item) => item.active);
  if (!activeDays.length) return <p className="m-0 text-sm text-muted">No active schedule is currently recorded for your dentist profile.</p>;
  return (
    <div className="divide-y divide-border">
      {activeDays.map((item) => (
        <div key={item.id} className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between">
          <span className="text-sm font-semibold text-ink">{WEEKDAYS[item.working_day] || `Day ${item.working_day}`}</span>
          <span className="inline-flex items-center gap-2 text-sm text-muted"><Clock3 size={15} className="text-primary" />{item.start_time} – {item.end_time}</span>
        </div>
      ))}
    </div>
  );
}

export function DoctorDashboard() {
  const { schedule, loading, error, user } = useSchedule();
  const { profile } = useProfile();
  const displayName = profile?.full_name || user?.full_name || "Doctor";
  return (
    <div className="flex flex-col gap-6">
      <section className="flex flex-col gap-5 rounded-3xl bg-[#0E7C7B] p-6 text-white shadow-[var(--shadow-sm)] sm:flex-row sm:items-center sm:justify-between sm:p-8">
        <div>
          <p className="mb-2 mt-0 text-xs font-semibold uppercase tracking-[0.15em] text-white/70">Doctor portal</p>
          <h2 className="m-0 font-display text-2xl font-bold tracking-tight sm:text-3xl">Welcome, {displayName}</h2>
          <p className="mb-0 mt-2 text-sm text-white/75">Your clinic workspace and availability at a glance.</p>
        </div>
        <ProfileAvatar profile={profile || user} size="lg" className="border-white/30" />
      </section>

      <div className="grid gap-5 lg:grid-cols-2">
        <Panel>
          <div className="mb-4 flex items-center gap-2"><CalendarDays size={18} className="text-primary" /><h3 className="m-0 font-display text-base font-bold text-ink">Appointments</h3></div>
          <div className="rounded-2xl border border-[#E8EDEB] bg-[#F8FAF9] p-4">
            <p className="mb-1 mt-0 text-sm font-semibold text-ink">Appointment list unavailable</p>
            <p className="m-0 text-sm leading-6 text-muted">The backend does not currently provide an authenticated endpoint to list appointments for the signed-in doctor. No appointment details are fabricated.</p>
          </div>
        </Panel>
        <Panel>
          <div className="mb-4 flex items-center gap-2"><Stethoscope size={18} className="text-primary" /><h3 className="m-0 font-display text-base font-bold text-ink">Your availability</h3></div>
          <ScheduleRows schedule={schedule} loading={loading} error={error} dentistId={user?.dentist_id} />
        </Panel>
      </div>

      <div className="flex items-start gap-3 rounded-2xl border border-[#D7E9E5] bg-[#F1F8F6] p-4 text-sm leading-6 text-[#47615C]">
        <Info size={17} className="mt-0.5 shrink-0 text-primary" />
        <p className="m-0">Schedule settings are currently read-only. Editing availability requires a doctor-authorized schedule management endpoint.</p>
      </div>
    </div>
  );
}

export function DoctorAppointments() {
  return (
    <div className="mx-auto max-w-3xl">
      <p className="mb-2 mt-0 text-xs font-bold uppercase tracking-[0.15em] text-primary">Doctor workspace</p>
      <h2 className="mb-2 mt-0 font-display text-2xl font-bold tracking-tight text-ink">Appointments</h2>
      <p className="mb-6 mt-0 text-sm text-muted">Appointments assigned to your dentist profile.</p>
      <Panel>
        <div className="flex items-start gap-3 rounded-2xl border border-[#E8EDEB] bg-[#F8FAF9] p-5">
          <Info size={18} className="mt-0.5 shrink-0 text-primary" />
          <div>
            <h3 className="mb-1 mt-0 text-sm font-bold text-ink">Appointment listing needs a backend endpoint</h3>
            <p className="m-0 text-sm leading-6 text-muted">The available API supports reading an individual appointment when its ID is known, but does not list appointments for the authenticated dentist. This page will not guess or expose another doctor’s records.</p>
          </div>
        </div>
      </Panel>
    </div>
  );
}

export function DoctorSchedule() {
  const { schedule, loading, error, user } = useSchedule();
  return (
    <div className="mx-auto max-w-3xl">
      <p className="mb-2 mt-0 text-xs font-bold uppercase tracking-[0.15em] text-primary">Doctor workspace</p>
      <h2 className="mb-2 mt-0 font-display text-2xl font-bold tracking-tight text-ink">My schedule</h2>
      <p className="mb-6 mt-0 text-sm text-muted">The availability currently saved for your dentist profile.</p>
      <Panel>
        <ScheduleRows schedule={schedule} loading={loading} error={error} dentistId={user?.dentist_id} />
      </Panel>
      <p className="mb-0 mt-4 text-xs leading-5 text-muted">This schedule is read-only because no doctor-authorized update endpoint is available.</p>
    </div>
  );
}
