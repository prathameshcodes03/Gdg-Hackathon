import React, { useEffect, useRef } from "react";
import {
  AlertCircle,
  AudioLines,
  Loader2,
  Mic,
  MicOff,
  PhoneOff,
  RefreshCw,
} from "lucide-react";
import { gsap, prefersReducedMotion } from "../../lib/motion";

const STATE_CONFIG = {
  idle: {
    label: "Ready",
    outer: "bg-primary/10 border-primary/20",
    mid: "bg-primary/15 border-primary/25",
    core: "bg-gradient-to-br from-[#0E7C7B] to-[#0A5958] text-white shadow-[0_14px_32px_-8px_rgba(14,124,123,0.45)]",
    ringAnim: "orb-ring-breathe",
    pulse: false,
    Icon: AudioLines,
  },
  connecting: {
    label: "Connecting…",
    outer: "bg-accent-ice/70 border-accent-cornflower/40",
    mid: "bg-accent-cornflower/25 border-accent-cornflower/40",
    core: "bg-gradient-to-br from-[#4775CF] to-[#0E7C7B] text-white shadow-[0_14px_32px_-8px_rgba(71,117,207,0.4)]",
    ringAnim: "orb-ring-spin",
    pulse: true,
    Icon: Loader2,
    iconSpin: true,
  },
  listening: {
    label: "Listening",
    outer: "bg-primary/15 border-primary/35",
    mid: "bg-primary/20 border-primary/40",
    core: "bg-gradient-to-br from-[#129492] to-[#0E7C7B] text-white shadow-[0_16px_38px_-6px_rgba(14,124,123,0.55)]",
    ringAnim: "orb-ring-breathe",
    pulse: true,
    Icon: Mic,
  },
  thinking: {
    label: "Checking availability…",
    outer: "bg-accent-cream border-accent-apricot/45",
    mid: "bg-accent-apricot/25 border-accent-apricot/50",
    core: "bg-gradient-to-br from-[#0E7C7B] to-[#3B6D6C] text-white shadow-[0_12px_28px_-8px_rgba(14,124,123,0.4)]",
    ringAnim: "orb-ring-spin",
    pulse: false,
    Icon: Loader2,
    iconSpin: true,
  },
  speaking: {
    label: "Speaking",
    outer: "bg-primary/15 border-primary/30",
    mid: "bg-accent-ice/60 border-primary/30",
    core: "bg-gradient-to-br from-[#0E7C7B] via-[#129392] to-[#4775CF] text-white shadow-[0_18px_42px_-6px_rgba(14,124,123,0.5)]",
    ringAnim: "orb-ring-breathe",
    pulse: true,
    Icon: AudioLines,
  },
  muted: {
    label: "Muted",
    outer: "bg-surface-soft border-border",
    mid: "bg-surface-soft border-control-border/40",
    core: "bg-muted/85 text-white shadow-sm",
    ringAnim: "",
    pulse: false,
    Icon: MicOff,
  },
  reconnecting: {
    label: "Reconnecting…",
    outer: "bg-warning-soft/70 border-warning/25",
    mid: "bg-warning-soft border-warning/30",
    core: "bg-warning text-white shadow-sm",
    ringAnim: "orb-ring-spin",
    pulse: false,
    Icon: RefreshCw,
    iconSpin: true,
  },
  ended: {
    label: "Call ended",
    outer: "bg-surface-soft border-border",
    mid: "bg-surface-soft border-border",
    core: "bg-ink/75 text-white shadow-sm",
    ringAnim: "",
    pulse: false,
    Icon: PhoneOff,
  },
  error: {
    label: "Voice unavailable",
    outer: "bg-danger-soft/70 border-danger/25",
    mid: "bg-danger-soft border-danger/30",
    core: "bg-danger text-white shadow-sm",
    ringAnim: "",
    pulse: false,
    Icon: AlertCircle,
  },
};

const SIZE_DIMS = {
  small: { wrap: "h-28 w-28", core: "h-14 w-14", icon: 22 },
  medium: { wrap: "h-36 w-36", core: "h-20 w-20", icon: 28 },
  large: { wrap: "h-48 w-48 sm:h-52 sm:w-52", core: "h-24 w-24 sm:h-28 sm:w-28", icon: 34 },
};

export function VoiceOrb({ state = "idle", size = "large", className = "", showLabel = false }) {
  const cfg = STATE_CONFIG[state] || STATE_CONFIG.idle;
  const dims = SIZE_DIMS[size] || SIZE_DIMS.large;
  const Icon = cfg.Icon;
  const coreRef = useRef(null);

  useEffect(() => {
    if (prefersReducedMotion() || !coreRef.current) return;
    const ctx = gsap.context(() => {
      gsap.fromTo(
        coreRef.current,
        { scale: 0.94 },
        { scale: 1, duration: 0.4, ease: "power2.out" }
      );
    }, coreRef);
    return () => ctx.revert();
  }, [state]);

  return (
    <div className={["inline-flex flex-col items-center gap-3", className].filter(Boolean).join(" ")}>
      <div
        className={["relative flex items-center justify-center", dims.wrap].join(" ")}
        role="status"
        aria-label={`Voice assistant: ${cfg.label}`}
      >
        {cfg.pulse && (
          <span
            aria-hidden="true"
            className={[
              "orb-ring-pulse absolute inset-1 rounded-full border",
              cfg.outer,
            ].join(" ")}
          />
        )}
        <span
          aria-hidden="true"
          className={[
            "absolute inset-2 rounded-full border border-dashed transition-all duration-300",
            cfg.outer,
            cfg.ringAnim,
          ].join(" ")}
        />
        <span
          aria-hidden="true"
          className={[
            "absolute inset-6 rounded-full border transition-all duration-300",
            cfg.mid,
          ].join(" ")}
        />
        <div
          ref={coreRef}
          className={[
            "relative z-10 flex items-center justify-center rounded-full transition-colors duration-300",
            dims.core,
            cfg.core,
          ].join(" ")}
        >
          <Icon size={dims.icon} className={cfg.iconSpin ? "animate-spin" : ""} strokeWidth={2} />
        </div>
      </div>

      {showLabel && (
        <span className="text-xs font-semibold tracking-wide text-muted">{cfg.label}</span>
      )}
    </div>
  );
}

export default VoiceOrb;
