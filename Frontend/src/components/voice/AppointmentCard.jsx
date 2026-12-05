import React from "react";
import { Calendar, Clock, RefreshCw, Stethoscope, Trash2, CheckCircle2 } from "lucide-react";
import { StatusChip } from "../ui/StatusChip";

export function AppointmentCard({
  appointment,
  status,
  onConfirm,
  onCancel,
  onReschedule,
  busy = false,
}) {
  if (!appointment) return null;

  const effectiveStatus = (status || appointment.status || "pending").toLowerCase();
  const statusLabel =
    effectiveStatus === "pending"
      ? "Awaiting confirmation"
      : appointment.status || effectiveStatus.toUpperCase();

  return (
    <div className="rounded-[20px] border border-border bg-surface p-5 shadow-[var(--shadow-sm)]">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
        <div>
          <p className="m-0 text-xs font-semibold uppercase tracking-wider text-primary">
            Appointment Summary
          </p>
          <h4 className="mt-1 mb-0 font-display text-lg font-bold text-ink">
            {appointment.service?.name || "Dental appointment"}
          </h4>
        </div>
        <StatusChip variant={effectiveStatus} size="small">
          {effectiveStatus === "confirmed" && <CheckCircle2 size={12} />}
          {statusLabel}
        </StatusChip>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
        <div className="flex items-center gap-2.5 text-ink">
          <Calendar size={16} className="shrink-0 text-primary" />
          <div>
            <span className="block text-[0.6875rem] font-medium uppercase tracking-wide text-muted">
              Date
            </span>
            <span className="numeric font-semibold">{appointment.appointment_date}</span>
          </div>
        </div>

        <div className="flex items-center gap-2.5 text-ink">
          <Clock size={16} className="shrink-0 text-primary" />
          <div>
            <span className="block text-[0.6875rem] font-medium uppercase tracking-wide text-muted">
              Time
            </span>
            <span className="numeric font-semibold">
              {appointment.start_time} – {appointment.end_time}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2.5 text-ink sm:col-span-2">
          <Stethoscope size={16} className="shrink-0 text-primary" />
          <div>
            <span className="block text-[0.6875rem] font-medium uppercase tracking-wide text-muted">
              Dentist
            </span>
            <span className="font-semibold">
              {appointment.dentist?.full_name || "Assigned dentist"}
              {appointment.dentist?.specialization
                ? ` · ${appointment.dentist.specialization}`
                : ""}
            </span>
          </div>
        </div>
      </div>

      {appointment.booking_reference && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-surface-soft/80 px-3.5 py-2.5 text-xs">
          <span className="font-medium text-muted">Booking reference</span>
          <span className="numeric font-mono font-bold tracking-wide text-ink">
            {appointment.booking_reference}
          </span>
        </div>
      )}

      {effectiveStatus === "pending" && (onConfirm || onCancel) && (
        <div className="mt-4 flex flex-wrap gap-2.5">
          {onConfirm && (
            <button type="button" className="btn btn-primary btn-sm" onClick={onConfirm} disabled={busy}>
              Confirm booking
            </button>
          )}
          {onCancel && (
            <button type="button" className="btn btn-secondary btn-sm" onClick={onCancel} disabled={busy}>
              Discard
            </button>
          )}
        </div>
      )}

      {effectiveStatus === "confirmed" && (onReschedule || onCancel) && (
        <div className="mt-4 flex flex-wrap gap-2.5 border-t border-border pt-4">
          {onReschedule && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onReschedule}
              disabled={busy}
            >
              <RefreshCw size={14} />
              Reschedule
            </button>
          )}
          {onCancel && (
            <button
              type="button"
              className="btn btn-ghost btn-sm text-danger hover:bg-danger-soft"
              onClick={onCancel}
              disabled={busy}
            >
              <Trash2 size={14} />
              Cancel appointment
            </button>
          )}
        </div>
      )}
    </div>
  );
}
