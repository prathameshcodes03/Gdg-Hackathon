import React, { useCallback, useEffect, useRef, useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  CalendarCheck,
  CalendarClock,
  Info,
  LogOut,
  Search,
  ShieldCheck,
  Stethoscope,
  Volume2,
} from "lucide-react";
import { ENDPOINTS, del, get, patch, post } from "../api";
import { getCurrentUser, getTokenRole, logout } from "../auth";
import { DEFAULT_CLINIC_NAME, VOICE_INTEGRATION_ENABLED } from "../config";
import {
  classifySpeaker,
  mergeTranscriptionTurns,
  useLiveKitRoom,
} from "../lib/livekit";
import { DentoraLogo } from "../components/brand/DentoraLogo";
import ProfileAvatar from "../components/brand/ProfileAvatar";
import { useProfile } from "../auth/ProfileContext";
import { VoiceOrb } from "../components/voice/VoiceOrb";
import { Transcript } from "../components/voice/Transcript";
import { CallControls, MicrophonePermission } from "../components/voice/CallControls";
import { ConnectionStatus } from "../components/voice/ConnectionStatus";
import { AppointmentCard } from "../components/voice/AppointmentCard";
import { Button } from "../components/ui/Button";
import { Dialog } from "../components/ui/Dialog";
import { EmptyState } from "../components/ui/EmptyState";
import { Field } from "../components/ui/Field";
import { Input } from "../components/ui/Input";
import { Select } from "../components/ui/Select";
import { SkeletonText } from "../components/ui/Skeleton";
import { StatusChip } from "../components/ui/StatusChip";
import { useToast } from "../components/ui/Toast";
import { gsap, prefersReducedMotion } from "../lib/motion";

const STATE_LABELS = {
  idle: "Ready for voice setup",
  connecting: "Checking microphone & voice gateway…",
  listening: "Listening",
  thinking: "Checking availability…",
  speaking: "Speaking",
  muted: "Muted",
  reconnecting: "Reconnecting…",
  ended: "Session ended",
  error: "Voice gateway unavailable",
};

function defaultTomorrowIso() {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return d.toISOString().slice(0, 10);
}

function nextWorkingDayIso(workingDays) {
  const allowed = Array.isArray(workingDays) && workingDays.length ? new Set(workingDays) : null;
  for (let offset = 1; offset <= 7; offset += 1) {
    const d = new Date();
    d.setDate(d.getDate() + offset);
    const isoDay = d.getDay() === 0 ? 7 : d.getDay();
    if (!allowed || allowed.has(isoDay)) {
      return d.toISOString().slice(0, 10);
    }
  }
  return defaultTomorrowIso();
}

function makeIdempotencyKey() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return `web-${crypto.randomUUID()}`;
  }
  return `web-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export default function Call() {
  const navigate = useNavigate();
  const location = useLocation();
  const { add } = useToast();
  const { profile, user: authenticatedUser } = useProfile();
  const pageRef = useRef(null);

  // Voice UI state (real LiveKit room; backend mints the token)
  const [state, setState] = useState("idle");
  const [muted, setMuted] = useState(false);
  const [started, setStarted] = useState(false);
  const [ending, setEnding] = useState(false);
  const [micPermission, setMicPermission] = useState("unknown"); // unknown | granted | denied
  const [turns, setTurns] = useState([]);
  const [duration, setDuration] = useState(0);
  const [voiceUnavailable, setVoiceUnavailable] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  const [callId, setCallId] = useState(null);
  const [startTime, setStartTime] = useState(null);
  const timerRef = useRef(null);
  const callIdRef = useRef(null);
  const endingRef = useRef(false);

  // User & clinic state
  const [user, setUser] = useState(null);
  const [clinic, setClinic] = useState(null);
  const [services, setServices] = useState([]);
  const [dentists, setDentists] = useState([]);
  const [bootLoading, setBootLoading] = useState(true);

  // Booking & lookup tabs
  const [activeTab, setActiveTab] = useState("book");
  const [serviceId, setServiceId] = useState("");
  const [dentistFilterId, setDentistFilterId] = useState("");
  const [bookingDate, setBookingDate] = useState(defaultTomorrowIso);
  const [adminPatientId, setAdminPatientId] = useState("");

  const [slotsLoading, setSlotsLoading] = useState(false);
  const [availability, setAvailability] = useState(null);
  const [slotsError, setSlotsError] = useState("");
  const [selectedSlot, setSelectedSlot] = useState(null);

  const [bookingBusy, setBookingBusy] = useState(false);
  const [activeAppointment, setActiveAppointment] = useState(null);

  // Lookup existing appointment
  const [lookupId, setLookupId] = useState("");
  const [lookupLoading, setLookupLoading] = useState(false);
  const [lookupError, setLookupError] = useState("");

  // Reschedule & cancel dialogs
  const [rescheduleOpen, setRescheduleOpen] = useState(false);
  const [rescheduleDate, setRescheduleDate] = useState(defaultTomorrowIso);
  const [rescheduleDentistId, setRescheduleDentistId] = useState("");
  const [rescheduleSlots, setRescheduleSlots] = useState([]);
  const [rescheduleSlotsLoading, setRescheduleSlotsLoading] = useState(false);
  const [rescheduleSlot, setRescheduleSlot] = useState(null);
  const [rescheduleError, setRescheduleError] = useState("");
  const [rescheduleBusy, setRescheduleBusy] = useState(false);

  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelBusy, setCancelBusy] = useState(false);

  const role = user?.role || authenticatedUser?.role;

  useEffect(() => {
    if (location.hash === "#book") {
      const el = document.getElementById("book");
      if (el) {
        el.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
      }
    }
  }, [location.hash]);

  useEffect(() => {
    if (prefersReducedMotion() || !pageRef.current) return;
    const ctx = gsap.context(() => {
      gsap.from(".call-panel-enter", {
        y: 14,
        opacity: 0,
        duration: 0.45,
        stagger: 0.08,
        ease: "power2.out",
        clearProps: "transform,opacity",
      });
    }, pageRef);
    return () => ctx.revert();
  }, []);

  useEffect(() => {
    let mounted = true;
    async function bootstrap() {
      try {
        const [meRes, clinicRes, svcRes, dentRes] = await Promise.allSettled([
          getCurrentUser(),
          get(ENDPOINTS.clinic),
          get(ENDPOINTS.services),
          get(ENDPOINTS.dentists),
        ]);
        if (!mounted) return;
        if (meRes.status === "fulfilled") {
          setUser(meRes.value);
        } else if (meRes.reason?.status === 401) {
          logout();
          navigate("/login", { replace: true });
          return;
        }
        if (clinicRes.status === "fulfilled") {
          setClinic(clinicRes.value);
          setBookingDate(nextWorkingDayIso(clinicRes.value?.working_days));
        }
        if (svcRes.status === "fulfilled" && Array.isArray(svcRes.value)) {
          setServices(svcRes.value);
          if (svcRes.value.length > 0) {
            setServiceId(String(svcRes.value[0].id));
          }
        }
        if (dentRes.status === "fulfilled" && Array.isArray(dentRes.value)) {
          setDentists(dentRes.value);
        }
      } finally {
        if (mounted) setBootLoading(false);
      }
    }
    bootstrap();
    return () => {
      mounted = false;
    };
  }, [navigate]);

  useEffect(() => {
    if (started && startTime && state !== "ended" && state !== "error") {
      timerRef.current = setInterval(() => {
        setDuration(Math.floor((Date.now() - startTime) / 1000));
      }, 1000);
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [started, startTime, state]);

  const formatDuration = (s) => {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return `${m}:${sec.toString().padStart(2, "0")}`;
  };

  const formatTime = () =>
    new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  const addTurn = useCallback((speaker, text, partial = false) => {
    setTurns((prev) => [...prev, { speaker, text, partial, time: formatTime() }]);
  }, []);

  const handleTranscription = useCallback(
    ({ segments, participant, localIdentity }) => {
      setTurns((prev) =>
        mergeTranscriptionTurns(prev, segments, participant, localIdentity)
      );
      const callerFinished = segments.some(
        (segment) =>
          segment.final && classifySpeaker(participant, localIdentity) === "caller"
      );
      if (callerFinished) {
        setState((prev) =>
          prev === "ended" || prev === "error" ? prev : "thinking"
        );
      }
    },
    []
  );

  const handleActiveSpeakers = useCallback(
    ({ agentSpeaking: agentNowSpeaking }) => {
      if (agentNowSpeaking) {
        setState((prev) =>
          prev === "ended" || prev === "error" ? prev : "speaking"
        );
        return;
      }
      setState((prev) => {
        if (prev === "ended" || prev === "error" || prev === "connecting") {
          return prev;
        }
        return muted ? "muted" : "listening";
      });
    },
    [muted]
  );

  const handleRoomDisconnected = useCallback(() => {
    setState((prev) => (prev === "ended" ? prev : "ended"));
    if (!endingRef.current) {
      addTurn("system", "The voice session disconnected.");
    }
  }, [addTurn]);

  const handleParticipantConnected = useCallback(
    ({ agent, participant }) => {
      if (agent) addTurn("system", "Dentora receptionist joined the call.");
      if (participant?.identity?.startsWith("staff:")) {
        addTurn("system", "Clinic staff joined. You can speak to them now.");
      }
    },
    [addTurn]
  );

  const handleParticipantDisconnected = useCallback(
    ({ agent, participant }) => {
      if (agent) addTurn("system", "The voice receptionist left the call.");
      if (participant?.identity?.startsWith("staff:")) {
        addTurn("system", "A clinic staff member left the call.");
      }
    },
    [addTurn]
  );

  const handleVoiceError = useCallback(
    ({ scope }) => {
      if (scope === "microphone") {
        setMicPermission("denied");
        addTurn(
          "system",
          "The microphone could not be published. Check browser permissions, then try again."
        );
      }
    },
    [addTurn]
  );

  const {
    connect,
    disconnect,
    setMuted: setRoomMuted,
    startAudio,
    audioContainerRef,
    connectionState,
    audioBlocked,
  } = useLiveKitRoom({
    onTranscription: handleTranscription,
    onActiveSpeakers: handleActiveSpeakers,
    onDisconnected: handleRoomDisconnected,
    onParticipantConnected: handleParticipantConnected,
    onParticipantDisconnected: handleParticipantDisconnected,
    onError: handleVoiceError,
  });

  const connected = connectionState === "connected";
  const reconnecting = connectionState === "reconnecting";

  useEffect(() => {
    if (connectionState === "reconnecting") {
      setState("reconnecting");
    } else if (connectionState === "connected") {
      setState((prev) =>
        prev === "connecting" || prev === "reconnecting"
          ? muted
            ? "muted"
            : "listening"
          : prev
      );
    }
  }, [connectionState, muted]);

  const handleStartCall = async () => {
    setVoiceUnavailable(false);
    setVoiceError("");
    endingRef.current = false;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((t) => t.stop());
      setMicPermission("granted");
    } catch (_e) {
      setMicPermission("denied");
      add({
        title: "Microphone permission needed",
        message: "Allow microphone access or use the booking desk on the right.",
        variant: "warning",
      });
      return;
    }

    setStarted(true);
    setStartTime(Date.now());
    setDuration(0);
    setState("connecting");
    addTurn("system", "Microphone verified. Connecting to the clinic receptionist…");

    try {
      const session = await post(ENDPOINTS.livekitToken, { dispatch_agent: true });
      callIdRef.current = session.room_name;
      setCallId(session.room_name);
      await connect({ url: session.url, token: session.token });
      setStartTime(Date.now());
      setState(muted ? "muted" : "listening");
      addTurn(
        "system",
        `Connected to the AI receptionist (session ${session.room_name}). The assistant will disclose AI use before it books, reschedules, or cancels anything.`
      );
    } catch (err) {
      setStarted(false);
      setState("error");
      setVoiceUnavailable(true);
      if (err?.status === 401) {
        logout();
        navigate("/login", { replace: true });
        return;
      }
      const message =
        err?.status === 503
          ? "Voice calling is not configured on this backend yet. You can still book, reschedule, or cancel using the Appointment Desk below."
          : err?.message || "Could not reach the voice gateway. Check your connection and try again.";
      setVoiceError(message);
      addTurn("system", message);
      add({
        title: "Voice unavailable",
        message,
        variant: "warning",
        duration: 6500,
      });
    }
  };

  const handleMuteToggle = async () => {
    const nextMuted = !muted;
    try {
      await setRoomMuted(nextMuted);
      setMuted(nextMuted);
      setState(nextMuted ? "muted" : "listening");
    } catch (_err) {
      add({
        title: "Microphone could not be updated",
        message: "Check browser microphone permissions and try again.",
        variant: "warning",
      });
    }
  };

  const handleEndCall = async () => {
    endingRef.current = true;
    setEnding(true);
    addTurn("system", "Voice session ended.");
    await disconnect();
    setStarted(false);
    setEnding(false);
    setState("ended");
    callIdRef.current = null;
    setCallId(null);
  };

  const handleRequestHuman = async () => {
    if (!callIdRef.current) {
      addTurn("system", "Start a voice call before requesting clinic staff.");
      return;
    }
    addTurn("caller", "I'd like to speak with clinic staff.");
    const fallback = clinic?.contact_number
      ? `You can also call the clinic at ${clinic.contact_number} during opening hours.`
      : "You can also contact the clinic during opening hours.";
    try {
      const ticket = await post(ENDPOINTS.handoffs, {
        call_id: callIdRef.current,
        reason: "caller_request",
        summary: "Caller requested human assistance from the browser reception desk.",
      });
      addTurn(
        "system",
        `Staff request #${ticket.id} is in the queue. Stay on the line if you can. ${fallback}`
      );
      add({
        title: "Clinic staff notified",
        message: fallback,
        variant: "success",
        duration: 5500,
      });
    } catch (err) {
      addTurn(
        "system",
        `The staff queue is unavailable. Please try again in a moment. ${fallback}`
      );
      add({
        title: "Handoff request failed",
        message: err?.message || "Could not notify clinic staff.",
        variant: "danger",
      });
    }
  };

  const handleEnableAudio = async () => {
    try {
      await startAudio();
    } catch (_err) {
      add({
        title: "Audio still blocked",
        message: "Tap anywhere on the page, then press Enable sound again.",
        variant: "warning",
      });
    }
  };

  const handleLogout = () => {
    logout();
    add({ title: "Signed out", message: "Your session has ended.", duration: 3500 });
    navigate("/", { replace: true });
  };

  // Real API: check availability
  const handleCheckAvailability = async (e) => {
    e?.preventDefault();
    if (!serviceId || !bookingDate) {
      setSlotsError("Select a service and appointment date.");
      return;
    }
    setSlotsError("");
    setSelectedSlot(null);
    setSlotsLoading(true);
    try {
      const params = new URLSearchParams({
        service_id: serviceId,
        date: bookingDate,
      });
      if (dentistFilterId) {
        params.set("dentist_id", dentistFilterId);
      }
      const res = await get(`${ENDPOINTS.availability}?${params.toString()}`);
      setAvailability(res);
    } catch (err) {
      setAvailability(null);
      setSlotsError(err.message || "Could not load availability.");
    } finally {
      setSlotsLoading(false);
    }
  };

  // Real API: confirm booking
  const handleConfirmBooking = async () => {
    if (!selectedSlot) return;
    const effectivePatientId =
      role === "ADMIN" ? Number(adminPatientId) : user?.patient_id;
    if (!effectivePatientId || Number.isNaN(effectivePatientId)) {
      add({
        title: "Patient ID required",
        message:
          role === "ADMIN"
            ? "Enter a valid numeric patient ID before booking."
            : "Your account has no linked patient profile.",
        variant: "warning",
      });
      return;
    }

    setBookingBusy(true);
    try {
      const res = await post(ENDPOINTS.appointments, {
        patient_id: effectivePatientId,
        service_id: Number(serviceId),
        dentist_id: selectedSlot.dentist_id,
        appointment_date: selectedSlot.appointment_date,
        start_time: selectedSlot.start_time,
        idempotency_key: makeIdempotencyKey(),
      });
      setActiveAppointment(res.appointment);
      setSelectedSlot(null);
      addTurn(
        "agent",
        `Confirmed ${res.appointment.service?.name} on ${res.appointment.appointment_date} at ${res.appointment.start_time} with ${res.appointment.dentist?.full_name}. Reference: ${res.appointment.booking_reference}.`
      );
      add({
        title: "Appointment confirmed",
        message: `Reference ${res.appointment.booking_reference}`,
        variant: "success",
      });
      handleCheckAvailability();
    } catch (err) {
      add({
        title: "Booking failed",
        message: err.message || "Could not book this slot.",
        variant: "danger",
      });
    } finally {
      setBookingBusy(false);
    }
  };

  // Real API: lookup appointment by ID
  const handleLookupAppointment = async (e) => {
    e.preventDefault();
    const idNum = Number(lookupId.trim());
    if (!idNum || idNum <= 0) {
      setLookupError("Enter a valid numeric appointment ID.");
      return;
    }
    setLookupError("");
    setLookupLoading(true);
    try {
      const res = await get(ENDPOINTS.appointment(idNum));
      setActiveAppointment(res);
      add({
        title: "Appointment loaded",
        message: `Loaded reference ${res.booking_reference}`,
        variant: "info",
      });
    } catch (err) {
      setLookupError(err.message || "Appointment not found.");
    } finally {
      setLookupLoading(false);
    }
  };

  // Real API: reschedule
  const openRescheduleDialog = () => {
    if (!activeAppointment) return;
    setRescheduleDate(activeAppointment.appointment_date || defaultTomorrowIso());
    setRescheduleDentistId(
      activeAppointment.dentist?.id ? String(activeAppointment.dentist.id) : ""
    );
    setRescheduleSlots([]);
    setRescheduleSlot(null);
    setRescheduleError("");
    setRescheduleOpen(true);
  };

  const handleLoadRescheduleSlots = async () => {
    if (!activeAppointment?.service?.id || !rescheduleDate) return;
    setRescheduleError("");
    setRescheduleSlot(null);
    setRescheduleSlotsLoading(true);
    try {
      const params = new URLSearchParams({
        service_id: String(activeAppointment.service.id),
        date: rescheduleDate,
      });
      if (rescheduleDentistId) params.set("dentist_id", rescheduleDentistId);
      const res = await get(`${ENDPOINTS.availability}?${params.toString()}`);
      setRescheduleSlots(res.slots || []);
    } catch (err) {
      setRescheduleSlots([]);
      setRescheduleError(err.message || "Could not fetch slots.");
    } finally {
      setRescheduleSlotsLoading(false);
    }
  };

  const handleConfirmReschedule = async () => {
    if (!activeAppointment || !rescheduleSlot) return;
    setRescheduleBusy(true);
    setRescheduleError("");
    try {
      const res = await patch(
        ENDPOINTS.appointmentReschedule(activeAppointment.appointment_id),
        {
          appointment_date: rescheduleSlot.appointment_date,
          start_time: rescheduleSlot.start_time,
          dentist_id: rescheduleSlot.dentist_id,
        }
      );
      setActiveAppointment(res.appointment);
      setRescheduleOpen(false);
      addTurn(
        "agent",
        `Appointment #${res.appointment.appointment_id} rescheduled to ${res.appointment.appointment_date} at ${res.appointment.start_time}.`
      );
      add({
        title: "Appointment rescheduled",
        message: `${res.appointment.appointment_date} at ${res.appointment.start_time}`,
        variant: "success",
      });
    } catch (err) {
      setRescheduleError(err.message || "Could not reschedule appointment.");
    } finally {
      setRescheduleBusy(false);
    }
  };

  // Real API: cancel
  const handleConfirmCancel = async () => {
    if (!activeAppointment) return;
    setCancelBusy(true);
    try {
      const res = await del(ENDPOINTS.appointment(activeAppointment.appointment_id));
      setActiveAppointment(res.appointment);
      setCancelOpen(false);
      addTurn(
        "agent",
        `Appointment ${res.appointment.booking_reference} has been cancelled and the slot is now open.`
      );
      add({
        title: "Appointment cancelled",
        message: `${res.appointment.booking_reference} marked CANCELLED.`,
        variant: "info",
      });
    } catch (err) {
      add({
        title: "Cancellation failed",
        message: err.message || "Could not cancel appointment.",
        variant: "danger",
      });
    } finally {
      setCancelBusy(false);
    }
  };

  const draftAppointment = selectedSlot
    ? {
        appointment_date: selectedSlot.appointment_date,
        start_time: selectedSlot.start_time,
        end_time: selectedSlot.end_time,
        dentist: {
          id: selectedSlot.dentist_id,
          full_name: selectedSlot.dentist_name,
          specialization: selectedSlot.specialization,
        },
        service: services.find((s) => String(s.id) === String(serviceId)) || {
          name: availability?.service_name,
          duration_minutes: availability?.duration_minutes,
        },
      }
    : null;

  return (
    <div ref={pageRef} className="flex min-h-screen flex-col bg-canvas">
      {/* LiveKit attaches remote audio elements here. */}
      <div ref={audioContainerRef} className="hidden" aria-hidden="true" />
      {/* Header */}
      <header className="sticky top-0 z-40 border-b border-border bg-surface/95 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-[1360px] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <NavLink
              to="/"
              className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-border bg-surface text-muted transition-colors hover:bg-surface-soft hover:text-ink"
              title="Back to home"
              aria-label="Back to home"
              end
            >
              <ArrowLeft size={16} />
            </NavLink>
            <NavLink to="/" className="hidden sm:inline-flex" end>
              <DentoraLogo size="small" />
            </NavLink>
            <div className="h-5 w-px bg-border hidden sm:block" />
            <div>
              <p className="m-0 text-sm font-bold text-ink leading-tight">
                {clinic?.name || DEFAULT_CLINIC_NAME}
              </p>
              <div className="mt-0.5 flex items-center gap-2 text-xs text-muted">
                <ConnectionStatus
                  connected={connected}
                  reconnecting={reconnecting}
                  unavailable={voiceUnavailable}
                />
                <span className="numeric font-semibold text-ink">
                  {formatDuration(duration)}
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <NavLink to="/profile" className="inline-flex items-center gap-2 rounded-xl px-1.5 py-1 text-xs font-semibold text-ink hover:bg-surface-soft" aria-label="My profile">
              <ProfileAvatar profile={profile || user} />
              <span className="hidden sm:inline">Profile</span>
            </NavLink>
            {(role === "ADMIN" || role === "DOCTOR") && (
              <NavLink to="/staff/handoffs" className="btn btn-secondary btn-sm">
                <ShieldCheck size={15} />
                <span className="hidden sm:inline">Staff Console</span>
              </NavLink>
            )}
            <button type="button" className="btn btn-secondary btn-sm" onClick={handleLogout}>
              <LogOut size={15} />
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-[1360px] flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        {micPermission === "denied" && (
          <div className="mb-6">
            <MicrophonePermission granted={false} onRetry={handleStartCall} />
          </div>
        )}

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start">
          {/* LEFT: Voice Receptionist + Transcript */}
          <div className="call-panel-enter flex flex-col gap-6 lg:col-span-5">
            <section className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)]">
              <div className="flex items-center justify-between gap-2 border-b border-border pb-4">
                <div>
                  <h1 className="m-0 font-display text-lg font-bold text-ink">
                    Voice Receptionist
                  </h1>
                  <p className="mt-0.5 mb-0 text-xs text-muted">
                    {STATE_LABELS[state] || "Ready"}
                  </p>
                </div>
                <StatusChip variant={state} size="small">
                  {state}
                </StatusChip>
              </div>

              <div className="my-6 flex flex-col items-center justify-center rounded-2xl border border-border/70 bg-canvas/70 py-7 px-4">
                <VoiceOrb state={state} size="large" showLabel />
              </div>

              {voiceUnavailable && (
                <div className="mb-5 flex items-start gap-2.5 rounded-2xl border border-warning/30 bg-warning-soft/75 p-3.5 text-xs leading-relaxed text-warning">
                  <Info size={16} className="mt-0.5 shrink-0" />
                  <div>
                    <p className="m-0 font-semibold">Voice gateway unavailable</p>
                    <p className="mt-0.5 mb-0 opacity-90">
                      {voiceError ||
                        "The live voice gateway could not be reached. You can still book, reschedule, and cancel using the Appointment Desk beside this panel."}
                    </p>
                  </div>
                </div>
              )}

              {connected && audioBlocked && (
                <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-warning/30 bg-warning-soft/75 p-3.5 text-xs leading-relaxed text-warning">
                  <div className="flex items-start gap-2.5">
                    <Volume2 size={16} className="mt-0.5 shrink-0" />
                    <div>
                      <p className="m-0 font-semibold">Browser audio is blocked</p>
                      <p className="mt-0.5 mb-0 opacity-90">
                        Press Enable sound so you can hear the receptionist.
                      </p>
                    </div>
                  </div>
                  <Button type="button" size="sm" variant="secondary" onClick={handleEnableAudio}>
                    <Volume2 size={14} />
                    Enable sound
                  </Button>
                </div>
              )}

              <CallControls
                muted={muted}
                connected={connected}
                started={started}
                ending={ending}
                onStartCall={handleStartCall}
                onMuteToggle={handleMuteToggle}
                onEndCall={handleEndCall}
                onRequestHuman={handleRequestHuman}
                humanSupported={true}
              />
            </section>

            {/* Transcript */}
            <section className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)]">
              <div className="mb-4 flex items-center justify-between border-b border-border pb-3">
                <h2 className="m-0 font-display text-base font-bold text-ink">
                  Activity &amp; Transcript
                </h2>
                <div className="flex items-center gap-2 text-xs text-muted">
                  {callId && (
                    <span className="numeric font-mono text-[0.6875rem]">
                      {callId}
                    </span>
                  )}
                  <span className="numeric font-semibold">
                    {turns.length} event{turns.length !== 1 ? "s" : ""}
                  </span>
                </div>
              </div>

              {turns.length === 0 ? (
                <EmptyState
                  title="No conversation yet"
                  description="Check voice readiness or book an appointment to see verified confirmations here."
                />
              ) : (
                <Transcript turns={turns} className="max-h-[280px]" />
              )}
            </section>
          </div>

          {/* RIGHT: Real Appointment Booking / Reschedule / Cancel Desk */}
          <div className="call-panel-enter flex flex-col gap-6 lg:col-span-7">
            <section
              id="book"
              className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)]"
            >
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
                <div>
                  <h2 className="m-0 font-display text-xl font-bold text-ink">
                    Appointment Desk
                  </h2>
                  <p className="mt-0.5 mb-0 text-xs text-muted">
                    {user
                      ? `Signed in as ${user.email} (${user.role}${
                          user.patient_id ? ` · Patient #${user.patient_id}` : ""
                        })`
                      : "Loading session…"}
                  </p>
                </div>

                <div className="inline-flex rounded-xl border border-border bg-surface-soft p-1">
                  <button
                    type="button"
                    onClick={() => setActiveTab("book")}
                    className={[
                      "rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors",
                      activeTab === "book"
                        ? "bg-surface text-ink shadow-xs"
                        : "text-muted hover:text-ink",
                    ].join(" ")}
                  >
                    Book new
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab("manage")}
                    className={[
                      "rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors",
                      activeTab === "manage"
                        ? "bg-surface text-ink shadow-xs"
                        : "text-muted hover:text-ink",
                    ].join(" ")}
                  >
                    Lookup by ID
                  </button>
                </div>
              </div>

              {bootLoading ? (
                <div className="mt-6">
                  <SkeletonText lines={4} />
                </div>
              ) : role === "DOCTOR" && activeTab === "book" ? (
                <div className="mt-6 rounded-2xl border border-border bg-surface-soft/60 p-5 text-sm text-muted">
                  <div className="flex items-start gap-3">
                    <Stethoscope size={18} className="mt-0.5 shrink-0 text-primary" />
                    <div>
                      <p className="m-0 font-semibold text-ink">
                        Doctor accounts cannot book patient appointments
                      </p>
                      <p className="mt-1 mb-0 text-xs leading-relaxed">
                        Per clinic RBAC policy, only patient or admin accounts can schedule visits. Open the{" "}
                        <NavLink to="/staff/handoffs" className="font-semibold text-primary underline">
                          Staff Console
                        </NavLink>{" "}
                        to view clinic operations.
                      </p>
                    </div>
                  </div>
                </div>
              ) : activeTab === "book" ? (
                <div className="mt-5 flex flex-col gap-5">
                  <form
                    onSubmit={handleCheckAvailability}
                    className="grid grid-cols-1 gap-4 sm:grid-cols-3"
                  >
                    <Field label="Service" htmlFor="book-service" required>
                      <Select
                        id="book-service"
                        value={serviceId}
                        onChange={(e) => setServiceId(e.target.value)}
                      >
                        {services.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name} ({s.duration_minutes}m)
                          </option>
                        ))}
                      </Select>
                    </Field>

                    <Field label="Date" htmlFor="book-date" required>
                      <Input
                        id="book-date"
                        type="date"
                        value={bookingDate}
                        onChange={(e) => setBookingDate(e.target.value)}
                      />
                    </Field>

                    <Field label="Dentist (optional)" htmlFor="book-dentist">
                      <Select
                        id="book-dentist"
                        value={dentistFilterId}
                        onChange={(e) => setDentistFilterId(e.target.value)}
                      >
                        <option value="">Any qualified dentist</option>
                        {dentists.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.full_name}
                          </option>
                        ))}
                      </Select>
                    </Field>

                    {role === "ADMIN" && (
                      <Field
                        label="Target Patient ID (Admin)"
                        htmlFor="admin-patient-id"
                        required
                        className="sm:col-span-3"
                      >
                        <Input
                          id="admin-patient-id"
                          type="number"
                          min="1"
                          placeholder="Enter patient ID (e.g. 1)"
                          value={adminPatientId}
                          onChange={(e) => setAdminPatientId(e.target.value)}
                        />
                      </Field>
                    )}

                    <div className="sm:col-span-3">
                      <Button type="submit" loading={slotsLoading}>
                        <CalendarClock size={16} />
                        Check availability
                      </Button>
                    </div>
                  </form>

                  {slotsError && (
                    <div
                      role="alert"
                      className="rounded-xl border border-danger/25 bg-danger-soft px-3.5 py-2.5 text-xs font-medium text-danger"
                    >
                      {slotsError}
                    </div>
                  )}

                  {slotsLoading && <SkeletonText lines={3} />}

                  {!slotsLoading && availability && (
                    <div className="rounded-2xl border border-border bg-canvas/60 p-4">
                      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                        <h3 className="m-0 text-sm font-bold text-ink">
                          Available slots · {availability.appointment_date}
                        </h3>
                        <span className="text-xs text-muted">
                          {availability.slots?.length || 0} open
                        </span>
                      </div>

                      {availability.slots?.length === 0 ? (
                        <EmptyState
                          title="No open slots on this date"
                          description="Try another working day or clear the dentist filter."
                        />
                      ) : (
                        <div className="grid max-h-[240px] grid-cols-2 gap-2 overflow-y-auto pr-1 sm:grid-cols-3">
                          {availability.slots.map((slot) => {
                            const isPicked =
                              selectedSlot &&
                              selectedSlot.start_time === slot.start_time &&
                              selectedSlot.dentist_id === slot.dentist_id;
                            return (
                              <button
                                key={`${slot.dentist_id}-${slot.start_time}`}
                                type="button"
                                onClick={() => setSelectedSlot(slot)}
                                className={[
                                  "flex flex-col items-start rounded-xl border p-2.5 text-left transition-all duration-150",
                                  isPicked
                                    ? "border-primary bg-primary-soft/80 ring-2 ring-primary/20"
                                    : "border-border bg-surface hover:border-primary/45 hover:bg-surface-soft/50",
                                ].join(" ")}
                              >
                                <span className="numeric text-sm font-bold text-ink">
                                  {slot.start_time}
                                </span>
                                <span className="mt-0.5 w-full truncate text-[0.6875rem] text-muted">
                                  {slot.dentist_name}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}

                  {draftAppointment && (
                    <AppointmentCard
                      appointment={draftAppointment}
                      status="pending"
                      onConfirm={handleConfirmBooking}
                      onCancel={() => setSelectedSlot(null)}
                      busy={bookingBusy}
                    />
                  )}
                </div>
              ) : (
                <div className="mt-5 flex flex-col gap-4">
                  <form
                    onSubmit={handleLookupAppointment}
                    className="flex flex-col gap-3 sm:flex-row sm:items-end"
                  >
                    <Field
                      label="Appointment ID"
                      htmlFor="lookup-appt-id"
                      className="flex-1"
                      error={lookupError}
                    >
                      <Input
                        id="lookup-appt-id"
                        type="number"
                        min="1"
                        placeholder="Enter your numeric appointment ID"
                        value={lookupId}
                        onChange={(e) => {
                          setLookupId(e.target.value);
                          if (lookupError) setLookupError("");
                        }}
                      />
                    </Field>
                    <Button type="submit" loading={lookupLoading}>
                      <Search size={16} />
                      Find appointment
                    </Button>
                  </form>
                </div>
              )}
            </section>

            {/* Confirmed / Loaded Appointment Card */}
            {activeAppointment && (
              <section className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)]">
                <div className="mb-4 flex items-center gap-2">
                  <CalendarCheck size={18} className="text-primary" />
                  <h3 className="m-0 font-display text-base font-bold text-ink">
                    Verified Clinic Record
                  </h3>
                </div>
                <AppointmentCard
                  appointment={activeAppointment}
                  onReschedule={
                    activeAppointment.status === "CONFIRMED"
                      ? openRescheduleDialog
                      : undefined
                  }
                  onCancel={
                    activeAppointment.status === "CONFIRMED"
                      ? () => setCancelOpen(true)
                      : undefined
                  }
                />
              </section>
            )}
          </div>
        </div>
      </main>

      {/* Reschedule Dialog */}
      <Dialog
        open={rescheduleOpen}
        onClose={() => setRescheduleOpen(false)}
        title="Reschedule appointment"
        description="Choose a new date and slot. Availability is checked live against the clinic schedule."
      >
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label="New date" htmlFor="resched-date">
              <Input
                id="resched-date"
                type="date"
                value={rescheduleDate}
                onChange={(e) => setRescheduleDate(e.target.value)}
              />
            </Field>
            <Field label="Dentist" htmlFor="resched-dentist">
              <Select
                id="resched-dentist"
                value={rescheduleDentistId}
                onChange={(e) => setRescheduleDentistId(e.target.value)}
              >
                <option value="">Keep or auto-pick</option>
                {dentists.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.full_name}
                  </option>
                ))}
              </Select>
            </Field>
          </div>

          <Button
            type="button"
            variant="secondary"
            onClick={handleLoadRescheduleSlots}
            loading={rescheduleSlotsLoading}
          >
            Find open slots
          </Button>

          {rescheduleError && (
            <p className="m-0 rounded-xl border border-danger/25 bg-danger-soft px-3 py-2 text-xs text-danger">
              {rescheduleError}
            </p>
          )}

          {rescheduleSlots.length > 0 && (
            <div className="grid max-h-[180px] grid-cols-2 gap-2 overflow-y-auto sm:grid-cols-3">
              {rescheduleSlots.map((s) => {
                const picked =
                  rescheduleSlot &&
                  rescheduleSlot.start_time === s.start_time &&
                  rescheduleSlot.dentist_id === s.dentist_id;
                return (
                  <button
                    key={`${s.dentist_id}-${s.start_time}`}
                    type="button"
                    onClick={() => setRescheduleSlot(s)}
                    className={[
                      "rounded-xl border p-2 text-left text-xs transition-colors",
                      picked
                        ? "border-primary bg-primary-soft font-semibold text-primary"
                        : "border-border bg-surface hover:bg-surface-soft",
                    ].join(" ")}
                  >
                    <div className="numeric font-bold text-ink">{s.start_time}</div>
                    <div className="truncate text-[0.6875rem] text-muted">{s.dentist_name}</div>
                  </button>
                );
              })}
            </div>
          )}

          <div className="flex justify-end gap-2.5 border-t border-border pt-4">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setRescheduleOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              disabled={!rescheduleSlot}
              loading={rescheduleBusy}
              onClick={handleConfirmReschedule}
            >
              Confirm reschedule
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Cancel Dialog */}
      <Dialog
        open={cancelOpen}
        onClose={() => setCancelOpen(false)}
        title="Cancel appointment"
        description="This marks your appointment as CANCELLED and frees the slot for other patients."
      >
        <div className="flex flex-col gap-4">
          {activeAppointment && (
            <div className="rounded-xl border border-border bg-surface-soft/70 p-3.5 text-sm">
              <p className="m-0 font-semibold text-ink">
                {activeAppointment.service?.name}
              </p>
              <p className="numeric mt-1 mb-0 text-xs text-muted">
                {activeAppointment.appointment_date} · {activeAppointment.start_time} ·{" "}
                {activeAppointment.booking_reference}
              </p>
            </div>
          )}
          <div className="flex justify-end gap-2.5">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setCancelOpen(false)}
            >
              Keep appointment
            </Button>
            <Button
              type="button"
              variant="danger"
              loading={cancelBusy}
              onClick={handleConfirmCancel}
            >
              Yes, cancel appointment
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
