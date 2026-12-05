import React, { useCallback, useState } from "react";
import { CalendarDays, RefreshCw } from "lucide-react";
import { ENDPOINTS, get } from "../api";
import { Button } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { StatusChip } from "../components/ui/StatusChip";
import usePolling from "../hooks/usePolling";

const POLL_MS = 10000;

function localDay(offsetDays = 0) {
  const day = new Date();
  day.setDate(day.getDate() + offsetDays);
  const month = String(day.getMonth() + 1).padStart(2, "0");
  const date = String(day.getDate()).padStart(2, "0");
  return `${day.getFullYear()}-${month}-${date}`;
}

function clock(value) {
  if (!value) return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

const STATUS_OPTIONS = [
  { value: "", label: "All statuses" },
  { value: "CONFIRMED", label: "Confirmed" },
  { value: "CANCELLED", label: "Cancelled" },
  { value: "COMPLETED", label: "Completed" },
  { value: "NO_SHOW", label: "No-show" },
];

export default function Appointments({
  title = "Appointments",
  description = "Every slot booked at the clinic, including bookings the voice agent commits during a call.",
}) {
  const [dateFrom, setDateFrom] = useState(() => localDay(0));
  const [dateTo, setDateTo] = useState(() => localDay(13));
  const [status, setStatus] = useState("");

  const fetchAppointments = useCallback(
    async (signal) => {
      const params = new URLSearchParams({
        date_from: dateFrom,
        date_to: dateTo,
      });
      if (status) params.set("status", status);
      const data = await get(`${ENDPOINTS.appointments}?${params.toString()}`, { signal });
      return Array.isArray(data?.appointments) ? data.appointments : [];
    },
    [dateFrom, dateTo, status]
  );

  const {
    data,
    error,
    loading,
    refreshing,
    lastUpdated,
    refresh,
  } = usePolling(fetchAppointments, { intervalMs: POLL_MS });

  const rows = data ?? [];
  const message = error
    ? error.status === 401 || error.status === 403
      ? "Your session cannot read the clinic appointment list. Sign in as a doctor or admin."
      : error.message || "Could not load appointments."
    : "";

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="mb-2 mt-0 text-xs font-bold uppercase tracking-[0.15em] text-primary">
            Clinic schedule
          </p>
          <h1 className="m-0 font-display text-2xl font-bold tracking-tight text-ink">{title}</h1>
          <p className="mb-0 mt-2 max-w-2xl text-sm text-muted">{description}</p>
        </div>
        <Button type="button" variant="secondary" onClick={() => refresh()} loading={refreshing}>
          <RefreshCw size={16} /> Refresh
        </Button>
      </div>

      <Panel className="gap-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="flex flex-col gap-1.5 text-xs font-semibold text-muted">
            From
            <input
              type="date"
              value={dateFrom}
              max={dateTo}
              onChange={(event) => setDateFrom(event.target.value)}
              className="min-h-11 rounded-xl border border-border bg-surface px-3 text-sm text-ink"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-xs font-semibold text-muted">
            To
            <input
              type="date"
              value={dateTo}
              min={dateFrom}
              onChange={(event) => setDateTo(event.target.value)}
              className="min-h-11 rounded-xl border border-border bg-surface px-3 text-sm text-ink"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-xs font-semibold text-muted">
            Status
            <select
              value={status}
              onChange={(event) => setStatus(event.target.value)}
              className="min-h-11 rounded-xl border border-border bg-surface px-3 text-sm text-ink"
            >
              {STATUS_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="m-0 text-xs text-muted" role="status">
          {loading
            ? "Loading appointments…"
            : `${rows.length} appointment${rows.length === 1 ? "" : "s"}`}
          {lastUpdated ? ` · updated ${clock(lastUpdated)}` : ""} · refreshes every 10 seconds
        </p>
      </Panel>

      {message && (
        <div
          role="alert"
          className="rounded-2xl border border-danger/25 bg-danger-soft px-4 py-3 text-sm text-danger"
        >
          {message}
        </div>
      )}

      {!loading && rows.length === 0 && !message ? (
        <EmptyState
          icon={CalendarDays}
          title="No appointments in this range"
          description="New browser or voice-agent bookings appear here within ten seconds."
        />
      ) : (
        <div className="flex flex-col gap-3">
          {rows.map((row) => (
            <article
              key={row.appointment_id}
              className="grid gap-4 rounded-[20px] border border-border bg-surface p-5 shadow-[var(--shadow-sm)] sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_auto] sm:items-center"
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusChip variant={String(row.status).toLowerCase()} size="small">
                    {row.status}
                  </StatusChip>
                  <span className="text-xs text-muted">{row.booking_reference}</span>
                </div>
                <p className="mb-0 mt-2 text-sm font-bold text-ink">
                  {row.appointment_date} · {row.start_time}–{row.end_time}
                </p>
                <p className="mb-0 mt-1 text-sm text-muted">
                  {row.service?.name} · {row.dentist?.full_name}
                </p>
              </div>
              <div className="min-w-0">
                <p className="mb-0 text-sm font-semibold text-ink">{row.patient?.full_name}</p>
                <p className="mb-0 mt-1 text-sm text-muted">{row.patient?.contact_number}</p>
                <p className="mb-0 mt-1 text-xs text-muted">
                  Requested {clock(row.created_at)}
                </p>
              </div>
              <div className="text-sm text-muted sm:text-right">
                <p className="mb-0 font-semibold text-ink">#{row.appointment_id}</p>
                <p className="mb-0 mt-1 text-xs">{row.starts_at}</p>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
