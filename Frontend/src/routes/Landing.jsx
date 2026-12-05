import React, { useEffect, useRef, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import {
  ArrowRight,
  CalendarCheck,
  CalendarClock,
  CheckCircle2,
  Clock,
  Headphones,
  Lock,
  MapPin,
  Mic,
  Phone,
  RefreshCw,
  ShieldCheck,
  Smile,
  Stethoscope,
  UserCheck,
} from "lucide-react";
import { ENDPOINTS, get } from "../api";
import { DEFAULT_CLINIC_NAME } from "../config";
import Header from "../components/layout/Header";
import Footer from "../components/layout/Footer";
import { VoiceOrb } from "../components/voice/VoiceOrb";
import { Transcript } from "../components/voice/Transcript";
import { StatusChip } from "../components/ui/StatusChip";
import { SkeletonText } from "../components/ui/Skeleton";
import { gsap, prefersReducedMotion } from "../lib/motion";

const SAMPLE_TRANSCRIPT = [
  {
    speaker: "agent",
    text: `Hello! Welcome to ${DEFAULT_CLINIC_NAME}. How can I help with your appointment today?`,
    time: "10:02",
  },
  {
    speaker: "caller",
    text: "Hi, I'd like to book a braces consultation for Friday morning.",
    time: "10:03",
  },
  {
    speaker: "agent",
    text: "Dr. Rohan Verma (Orthodontics) is available at 10:00 AM. Shall I reserve that 45-minute slot for you?",
    time: "10:03",
  },
];

const WORKFLOW_STEPS = [
  {
    step: "01",
    title: "Natural conversation",
    desc: "Patients state the service they need, preferred dentist, or ideal day in plain language.",
    Icon: Mic,
  },
  {
    step: "02",
    title: "Deterministic slot check",
    desc: "Dentora queries clinic hours, dentist schedules, breaks, and existing bookings in PostgreSQL.",
    Icon: CalendarClock,
  },
  {
    step: "03",
    title: "Verified confirmation",
    desc: "Every booking, reschedule, or cancellation is committed transactionally and read back before confirmation.",
    Icon: CheckCircle2,
  },
];

const CAPABILITIES = [
  {
    title: "Appointment booking",
    desc: "Auto-assigns qualified dentists or lets patients pick their preferred specialist with zero overlap.",
    Icon: CalendarCheck,
  },
  {
    title: "Reschedule & cancel",
    desc: "Safely moves or cancels existing visits with state-transition checks and freed-slot updates.",
    Icon: RefreshCw,
  },
  {
    title: "Specialization matching",
    desc: "Matches services like orthodontics or oral surgery only to credentialed dentists on duty.",
    Icon: Stethoscope,
  },
  {
    title: "Ownership & role control",
    desc: "Argon2 + JWT authentication enforces strict patient ownership and admin-controlled doctor onboarding.",
    Icon: Lock,
  },
  {
    title: "Idempotent reliability",
    desc: "Prevents duplicate bookings on network retries using canonical request hashing and PostgreSQL constraints.",
    Icon: ShieldCheck,
  },
  {
    title: "Staff handoff ready",
    desc: "Seamless escalation path so clinic receptionists and doctors can step in whenever human support is needed.",
    Icon: Headphones,
  },
];

const WEEKDAY_NAMES = {
  1: "Mon",
  2: "Tue",
  3: "Wed",
  4: "Thu",
  5: "Fri",
  6: "Sat",
  7: "Sun",
};

export default function Landing() {
  const rootRef = useRef(null);
  const location = useLocation();
  const [orbDemoState, setOrbDemoState] = useState("speaking");
  const [clinicData, setClinicData] = useState({
    loading: true,
    clinic: null,
    dentists: [],
    services: [],
    error: false,
  });

  useEffect(() => {
    if (!location.hash) return;
    const id = location.hash.replace(/^#/, "");
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
    }
  }, [location.hash]);

  useEffect(() => {
    let active = true;
    async function loadClinicInfo() {
      try {
        const [clinic, dentists, services] = await Promise.all([
          get(ENDPOINTS.clinic),
          get(ENDPOINTS.dentists),
          get(ENDPOINTS.services),
        ]);
        if (!active) return;
        setClinicData({
          loading: false,
          clinic,
          dentists: Array.isArray(dentists) ? dentists : [],
          services: Array.isArray(services) ? services : [],
          error: false,
        });
      } catch (_err) {
        if (!active) return;
        setClinicData((prev) => ({ ...prev, loading: false, error: true }));
      }
    }
    loadClinicInfo();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (prefersReducedMotion() || !rootRef.current) return;

    const ctx = gsap.context(() => {
      gsap.from(".hero-reveal", {
        y: 22,
        opacity: 0,
        duration: 0.65,
        stagger: 0.08,
        ease: "power3.out",
        clearProps: "transform,opacity",
      });

      gsap.from(".hero-demo-card", {
        y: 24,
        opacity: 0,
        duration: 0.75,
        delay: 0.15,
        ease: "power3.out",
        clearProps: "transform,opacity",
      });

      gsap.utils.toArray(".scroll-section").forEach((section) => {
        gsap.from(section, {
          y: 24,
          opacity: 0,
          duration: 0.6,
          ease: "power2.out",
          clearProps: "transform,opacity",
          scrollTrigger: {
            trigger: section,
            start: "top 86%",
            once: true,
          },
        });
      });
    }, rootRef);

    return () => ctx.revert();
  }, []);

  const workingDaysText = clinicData.clinic?.working_days?.length
    ? clinicData.clinic.working_days.map((d) => WEEKDAY_NAMES[d] || d).join(" · ")
    : "Mon – Sat";

  return (
    <div ref={rootRef} className="flex min-h-screen flex-col bg-canvas">
      <Header />

      <main className="flex-1">
        {/* HERO SECTION */}
        <section className="relative overflow-hidden border-b border-border/70 bg-gradient-to-b from-surface via-canvas to-canvas">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -top-24 right-[-10%] h-[420px] w-[420px] rounded-full bg-primary/[0.06] blur-3xl"
          />
          <div className="mx-auto grid max-w-[1360px] grid-cols-1 items-center gap-12 px-4 py-14 sm:px-6 md:py-20 lg:grid-cols-12 lg:gap-12 lg:px-8 lg:py-24">
            {/* Left column */}
            <div className="lg:col-span-6">
              <div className="hero-reveal inline-flex items-center gap-2 rounded-full border border-primary/20 bg-primary-soft/80 px-3.5 py-1.5 text-xs font-semibold text-primary">
                <Smile size={14} />
                <span>Dentora AI Receptionist</span>
              </div>

              <h1 className="hero-reveal mt-5 mb-0 font-display text-[clamp(2.25rem,4.6vw,3.85rem)] font-bold leading-[1.07] tracking-[-0.03em] text-ink">
                Dental care starts with a conversation.
              </h1>

              <p className="hero-reveal mt-5 mb-0 max-w-[540px] text-base leading-[1.65] text-muted sm:text-[1.0625rem]">
                Book, reschedule, or cancel dental visits and answer clinic questions in seconds. Every slot is checked against your live PostgreSQL clinic schedule — verified before confirmation, never guessed.
              </p>

              <div className="hero-reveal mt-8 flex flex-wrap items-center gap-3.5">
                <NavLink to="/call" className="btn btn-primary min-h-[48px] px-6 text-[0.9375rem]">
                  <Phone size={17} />
                  Start a call
                </NavLink>
                <NavLink to="/call#book" className="btn btn-secondary min-h-[48px] px-6 text-[0.9375rem]">
                  <CalendarCheck size={17} />
                  Book an appointment
                </NavLink>
              </div>

              <div className="hero-reveal mt-8 flex flex-wrap items-center gap-x-6 gap-y-2.5 border-t border-border/80 pt-6 text-xs font-medium text-muted">
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2 size={14} className="text-primary" />
                  Zero double-booking guarantee
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <ShieldCheck size={14} className="text-primary" />
                  Receptionist-only safety scope
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <UserCheck size={14} className="text-primary" />
                  Patient &amp; staff RBAC
                </span>
              </div>
            </div>

            {/* Right column — Rich AI Receptionist Preview */}
            <div className="hero-demo-card lg:col-span-6">
              <div className="rounded-[28px] border border-border bg-surface p-5 shadow-[var(--shadow-float)] sm:p-6">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-4">
                  <div className="flex items-center gap-2.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-primary animate-pulse" />
                    <span className="text-xs font-semibold text-ink">
                      Sample Receptionist Preview
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {["idle", "listening", "speaking"].map((st) => (
                      <button
                        key={st}
                        type="button"
                        onClick={() => setOrbDemoState(st)}
                        className={[
                          "rounded-full px-2.5 py-1 text-[0.6875rem] font-semibold capitalize transition-colors",
                          orbDemoState === st
                            ? "bg-primary-soft text-primary"
                            : "bg-surface-soft text-muted hover:text-ink",
                        ].join(" ")}
                      >
                        {st}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="mt-5 grid grid-cols-1 items-center gap-5 sm:grid-cols-[160px_1fr]">
                  <div className="flex flex-col items-center justify-center rounded-2xl border border-border/80 bg-canvas/70 py-4">
                    <VoiceOrb state={orbDemoState} size="small" showLabel />
                  </div>

                  <div className="rounded-2xl border border-border/80 bg-canvas/50 p-3.5">
                    <Transcript turns={SAMPLE_TRANSCRIPT} className="max-h-[300px]" />
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-primary/20 bg-primary-soft/55 px-4 py-3 text-xs">
                  <div className="flex items-center gap-2.5">
                    <CalendarCheck size={16} className="shrink-0 text-primary" />
                    <div>
                      <span className="font-semibold text-ink">Braces Consultation</span>
                      <span className="mx-1.5 text-muted">·</span>
                      <span className="text-muted">Dr. Rohan Verma · 10:00–10:45</span>
                    </div>
                  </div>
                  <StatusChip variant="confirmed" size="small">
                    Sample verified
                  </StatusChip>
                </div>

                <p className="mt-3 mb-0 text-center text-[0.6875rem] text-muted">
                  Illustrative interface preview — live audio connects once a LiveKit room-token endpoint is enabled.
                </p>
              </div>
            </div>
          </div>
        </section>

        {/* SECTION 1: HOW DENTORA WORKS */}
        <section id="how-it-works" className="scroll-section border-b border-border/70 py-16 sm:py-20">
          <div className="mx-auto max-w-[1360px] px-4 sm:px-6 lg:px-8">
            <div className="max-w-2xl">
              <p className="m-0 text-xs font-semibold uppercase tracking-widest text-primary">
                How Dentora works
              </p>
              <h2 className="mt-2 mb-0 font-display text-[clamp(1.75rem,3.2vw,2.5rem)] font-bold leading-[1.15] tracking-[-0.02em] text-ink">
                Built on database truth, not guesswork.
              </h2>
              <p className="mt-3 mb-0 text-sm leading-relaxed text-muted sm:text-base">
                Every patient request passes through deterministic schedule checks, transactional writes, and read-back verification.
              </p>
            </div>

            <div className="mt-10 grid grid-cols-1 gap-6 md:grid-cols-3">
              {WORKFLOW_STEPS.map(({ step, title, desc, Icon }) => (
                <div
                  key={step}
                  className="group relative rounded-[22px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)] transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/35 hover:shadow-[var(--shadow-md)]"
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex h-11 w-11 items-center justify-center rounded-xl bg-primary-soft text-primary transition-colors group-hover:bg-primary group-hover:text-white">
                      <Icon size={20} />
                    </span>
                    <span className="numeric font-display text-sm font-bold text-muted/70">
                      {step}
                    </span>
                  </div>
                  <h3 className="mt-5 mb-0 font-display text-lg font-bold text-ink">{title}</h3>
                  <p className="mt-2 mb-0 text-sm leading-relaxed text-muted">{desc}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* SECTION 2: KEY CAPABILITIES */}
        <section id="capabilities" className="scroll-section border-b border-border/70 bg-surface py-16 sm:py-20">
          <div className="mx-auto max-w-[1360px] px-4 sm:px-6 lg:px-8">
            <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
              <div className="max-w-2xl">
                <p className="m-0 text-xs font-semibold uppercase tracking-widest text-primary">
                  Key capabilities
                </p>
                <h2 className="mt-2 mb-0 font-display text-[clamp(1.75rem,3.2vw,2.5rem)] font-bold leading-[1.15] tracking-[-0.02em] text-ink">
                  Everything a modern front desk needs.
                </h2>
              </div>
              <NavLink to="/call" className="inline-flex items-center gap-1.5 text-sm font-semibold text-primary hover:underline">
                Try the Patient Desk
                <ArrowRight size={15} />
              </NavLink>
            </div>

            <div className="mt-10 grid grid-cols-1 overflow-hidden rounded-[24px] border border-border bg-border sm:grid-cols-2 lg:grid-cols-3" style={{ gap: "1px" }}>
              {CAPABILITIES.map(({ title, desc, Icon }) => (
                <div
                  key={title}
                  className="flex flex-col gap-3 bg-surface p-6 transition-colors hover:bg-canvas/65 sm:p-7"
                >
                  <div className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-primary-soft text-primary">
                    <Icon size={19} />
                  </div>
                  <h3 className="m-0 font-display text-base font-bold text-ink">{title}</h3>
                  <p className="m-0 text-sm leading-relaxed text-muted">{desc}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* SECTION 3: APPOINTMENT BOOKING WORKFLOW */}
        <section id="workflow" className="scroll-section border-b border-border/70 py-16 sm:py-20">
          <div className="mx-auto grid max-w-[1360px] grid-cols-1 items-center gap-10 px-4 sm:px-6 lg:grid-cols-12 lg:px-8">
            <div className="lg:col-span-5">
              <p className="m-0 text-xs font-semibold uppercase tracking-widest text-primary">
                Appointment workflow
              </p>
              <h2 className="mt-2 mb-0 font-display text-[clamp(1.75rem,3.2vw,2.5rem)] font-bold leading-[1.15] tracking-[-0.02em] text-ink">
                From availability query to verified reference in milliseconds.
              </h2>
              <p className="mt-4 mb-0 text-sm leading-relaxed text-muted sm:text-base">
                Dentora separates discovery from transactional booking so two callers can never claim the same dentist slot simultaneously.
              </p>
              <div className="mt-6 flex flex-wrap gap-3">
                <NavLink to="/call#book" className="btn btn-primary">
                  Open booking desk
                  <ArrowRight size={16} />
                </NavLink>
                <NavLink to="/register" className="btn btn-secondary">
                  Create patient account
                </NavLink>
              </div>
            </div>

            <div className="lg:col-span-7">
              <div className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-md)]">
                <div className="flex flex-col gap-4">
                  {[
                    {
                      badge: "GET /api/availability",
                      title: "1. Compute deterministic open slots",
                      detail: "Filters by clinic hours, dentist schedule, break windows, service duration, and confirmed appointments.",
                    },
                    {
                      badge: "POST /api/appointments",
                      title: "2. Lock & verify inside a DB transaction",
                      detail: "Re-validates inside PostgreSQL with idempotency hashing and a GiST no-overlap exclusion constraint.",
                    },
                    {
                      badge: "PATCH / DELETE",
                      title: "3. Self-serve reschedule or soft-cancel",
                      detail: "Enforces JWT patient ownership, updates audit logs, and immediately frees cancelled slots.",
                    },
                  ].map((item) => (
                    <div
                      key={item.badge}
                      className="flex flex-col gap-1.5 rounded-2xl border border-border/80 bg-canvas/60 p-4 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
                    >
                      <div>
                        <h3 className="m-0 text-sm font-bold text-ink">{item.title}</h3>
                        <p className="mt-1 mb-0 text-xs leading-relaxed text-muted">{item.detail}</p>
                      </div>
                      <code className="shrink-0 self-start rounded-lg border border-border bg-surface px-2.5 py-1 font-mono text-[0.6875rem] font-semibold text-primary sm:self-center">
                        {item.badge}
                      </code>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* SECTION 4: AI RECEPTIONIST BENEFITS */}
        <section className="scroll-section border-b border-border/70 bg-surface py-16 sm:py-20">
          <div className="mx-auto grid max-w-[1360px] grid-cols-1 gap-8 px-4 sm:px-6 lg:grid-cols-12 lg:px-8">
            <div className="rounded-[24px] border border-border bg-canvas p-7 lg:col-span-7">
              <p className="m-0 text-xs font-semibold uppercase tracking-widest text-primary">
                Why clinics choose Dentora
              </p>
              <h2 className="mt-2 mb-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink sm:text-3xl">
                Consistent front-desk coverage without sacrificing clinical safety.
              </h2>
              <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2">
                {[
                  {
                    title: "Zero missed slot conflicts",
                    text: "PostgreSQL exclusion constraints guarantee no overlapping confirmed visits per dentist.",
                  },
                  {
                    title: "Strict receptionist boundary",
                    text: "Never diagnoses conditions, recommends treatments, or prescribes medication.",
                  },
                  {
                    title: "Verified audit trail",
                    text: "Every booking, reschedule, and cancellation records the authenticated actor safely.",
                  },
                  {
                    title: "Patient & staff separation",
                    text: "Role-based access keeps patient bookings isolated from doctor and admin consoles.",
                  },
                ].map((b) => (
                  <div key={b.title} className="rounded-2xl border border-border bg-surface p-4">
                    <h3 className="m-0 text-sm font-bold text-ink">{b.title}</h3>
                    <p className="mt-1.5 mb-0 text-xs leading-relaxed text-muted">{b.text}</p>
                  </div>
                ))}
              </div>
            </div>

            <div className="flex flex-col justify-between rounded-[24px] bg-primary p-7 text-white shadow-[var(--shadow-md)] lg:col-span-5">
              <div>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 px-3 py-1 text-xs font-semibold text-white">
                  <ShieldCheck size={13} />
                  Clinical Guardrails
                </span>
                <h3 className="mt-4 mb-0 font-display text-2xl font-bold leading-snug">
                  Receptionist-first design, built for real healthcare teams.
                </h3>
                <p className="mt-3 mb-0 text-sm leading-relaxed text-white/85">
                  Urgent clinical questions are routed toward human clinic staff rather than automated advice, keeping patient care safe and accountable.
                </p>
              </div>
              <div className="mt-8 border-t border-white/20 pt-5">
                <NavLink
                  to="/staff/handoffs"
                  className="inline-flex items-center gap-2 text-sm font-semibold text-white hover:underline"
                >
                  Explore Staff Console
                  <ArrowRight size={15} />
                </NavLink>
              </div>
            </div>
          </div>
        </section>

        {/* SECTION 5: LIVE CLINIC INFORMATION */}
        <section id="clinic-info" className="scroll-section border-b border-border/70 py-16 sm:py-20">
          <div className="mx-auto max-w-[1360px] px-4 sm:px-6 lg:px-8">
            <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
              <div>
                <p className="m-0 text-xs font-semibold uppercase tracking-widest text-primary">
                  Clinic information
                </p>
                <h2 className="mt-2 mb-0 font-display text-[clamp(1.75rem,3.2vw,2.5rem)] font-bold leading-[1.15] tracking-[-0.02em] text-ink">
                  {clinicData.clinic?.name || DEFAULT_CLINIC_NAME}
                </h2>
              </div>
              {clinicData.clinic && (
                <StatusChip variant="confirmed">
                  {clinicData.clinic.timezone} · {clinicData.clinic.opening_hours}–{clinicData.clinic.closing_hours}
                </StatusChip>
              )}
            </div>

            {clinicData.loading ? (
              <div className="mt-8 rounded-[24px] border border-border bg-surface p-6">
                <SkeletonText lines={4} />
              </div>
            ) : clinicData.error || !clinicData.clinic ? (
              <div className="mt-8 rounded-[24px] border border-border bg-surface p-6 text-sm text-muted">
                Live clinic details are currently unavailable (verify the FastAPI backend is running on port 8000).
              </div>
            ) : (
              <div className="mt-8 grid grid-cols-1 gap-6 lg:grid-cols-12">
                <div className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)] lg:col-span-4">
                  <h3 className="m-0 font-display text-base font-bold text-ink">Hours &amp; Location</h3>
                  <dl className="mt-4 mb-0 flex flex-col gap-3.5 text-sm">
                    <div className="flex items-start gap-2.5">
                      <MapPin size={16} className="mt-0.5 shrink-0 text-primary" />
                      <div>
                        <dt className="text-xs font-medium text-muted">Address</dt>
                        <dd className="m-0 font-medium text-ink">{clinicData.clinic.address}</dd>
                      </div>
                    </div>
                    <div className="flex items-start gap-2.5">
                      <Phone size={16} className="mt-0.5 shrink-0 text-primary" />
                      <div>
                        <dt className="text-xs font-medium text-muted">Contact</dt>
                        <dd className="numeric m-0 font-medium text-ink">{clinicData.clinic.contact_number}</dd>
                      </div>
                    </div>
                    <div className="flex items-start gap-2.5">
                      <Clock size={16} className="mt-0.5 shrink-0 text-primary" />
                      <div>
                        <dt className="text-xs font-medium text-muted">Working Days &amp; Hours</dt>
                        <dd className="m-0 font-medium text-ink">
                          {workingDaysText} · {clinicData.clinic.opening_hours}–{clinicData.clinic.closing_hours}
                        </dd>
                      </div>
                    </div>
                  </dl>
                </div>

                <div className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)] lg:col-span-4">
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Dentists ({clinicData.dentists.length})
                  </h3>
                  <ul className="mt-4 mb-0 flex list-none flex-col gap-3 p-0">
                    {clinicData.dentists.map((d) => (
                      <li
                        key={d.id}
                        className="flex items-center justify-between gap-2 rounded-xl border border-border/70 bg-canvas/60 px-3.5 py-2.5"
                      >
                        <div className="min-w-0">
                          <p className="m-0 truncate text-sm font-semibold text-ink">{d.full_name}</p>
                          <p className="m-0 truncate text-xs text-muted">{d.specialization}</p>
                        </div>
                        <StatusChip variant="idle" size="small">Active</StatusChip>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)] lg:col-span-4">
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Services ({clinicData.services.length})
                  </h3>
                  <ul className="mt-4 mb-0 flex list-none flex-col gap-2.5 p-0">
                    {clinicData.services.map((s) => (
                      <li
                        key={s.id}
                        className="flex items-center justify-between gap-3 rounded-xl border border-border/70 bg-canvas/60 px-3.5 py-2.5 text-sm"
                      >
                        <div className="min-w-0">
                          <p className="m-0 truncate font-semibold text-ink">{s.name}</p>
                          <p className="numeric m-0 text-xs text-muted">{s.duration_minutes} min</p>
                        </div>
                        {s.price != null && (
                          <span className="numeric shrink-0 font-semibold text-primary">
                            ₹{Number(s.price).toLocaleString()}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
          </div>
        </section>

        {/* SECTION 6: FINAL CTA */}
        <section className="scroll-section py-16 sm:py-20">
          <div className="mx-auto max-w-[1360px] px-4 sm:px-6 lg:px-8">
            <div className="flex flex-col items-start justify-between gap-6 rounded-[28px] bg-ink px-6 py-10 text-white shadow-[var(--shadow-float)] sm:px-10 md:flex-row md:items-center">
              <div className="max-w-xl">
                <h2 className="m-0 font-display text-2xl font-bold tracking-[-0.02em] sm:text-3xl">
                  Ready to book or manage your dental visit?
                </h2>
                <p className="mt-2 mb-0 text-sm leading-relaxed text-white/75 sm:text-base">
                  Sign in as a patient to check live dentist availability and receive an instant verified booking reference.
                </p>
              </div>
              <div className="flex flex-wrap gap-3">
                <NavLink to="/call" className="btn btn-primary min-h-[48px] px-6">
                  <Phone size={16} />
                  Talk to us
                </NavLink>
                <NavLink
                  to="/register"
                  className="inline-flex min-h-[48px] items-center justify-center rounded-[12px] border border-white/25 bg-white/10 px-6 text-sm font-semibold text-white transition-colors hover:bg-white/20"
                >
                  Create patient account
                </NavLink>
              </div>
            </div>
          </div>
        </section>
      </main>

      <Footer />
    </div>
  );
}
