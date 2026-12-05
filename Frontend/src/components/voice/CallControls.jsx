import React from "react";
import { Mic, MicOff, PhoneOff, Headphones, Loader2, Phone } from "lucide-react";

export function CallControls({
  muted = false,
  connected = false,
  started = false,
  onStartCall,
  onMuteToggle,
  onEndCall,
  onRequestHuman,
  humanSupported = false,
  ending = false,
}) {
  return (
    <div className="flex flex-wrap items-center justify-center gap-2.5">
      {!connected && (
        <button type="button" className="btn btn-primary" onClick={onStartCall}>
          <Phone size={16} />
          {started ? "Retry voice check" : "Start voice call"}
        </button>
      )}

      {connected && (
        <>
          <button
            type="button"
            className={[
              "inline-flex min-h-[44px] items-center gap-2 rounded-full border px-4.5 py-2.5 text-sm font-semibold transition-all duration-150",
              muted
                ? "border-primary bg-primary-soft text-primary"
                : "border-control-border bg-surface text-ink hover:bg-surface-soft",
            ].join(" ")}
            onClick={onMuteToggle}
            aria-pressed={muted}
            title={muted ? "Unmute microphone" : "Mute microphone"}
          >
            {muted ? <MicOff size={17} /> : <Mic size={17} />}
            <span>{muted ? "Unmute" : "Mute"}</span>
          </button>

          {humanSupported && (
            <button
              type="button"
              className="inline-flex min-h-[44px] items-center gap-2 rounded-full border border-control-border bg-surface px-4.5 py-2.5 text-sm font-semibold text-ink transition-all duration-150 hover:bg-surface-soft"
              onClick={onRequestHuman}
              title="Request human assistance"
            >
              <Headphones size={17} />
              <span>Human help</span>
            </button>
          )}

          <button
            type="button"
            className="inline-flex min-h-[44px] items-center gap-2 rounded-full border border-danger bg-danger px-4.5 py-2.5 text-sm font-semibold text-white transition-all duration-150 hover:bg-[#972330]"
            onClick={onEndCall}
            aria-label="End call"
            disabled={ending}
          >
            {ending ? <Loader2 size={17} className="animate-spin" /> : <PhoneOff size={17} />}
            <span>{ending ? "Ending…" : "End call"}</span>
          </button>
        </>
      )}
    </div>
  );
}

export function MicrophonePermission({ granted, onRetry }) {
  if (granted) return null;
  return (
    <div className="flex flex-col items-start justify-between gap-3 rounded-2xl border border-warning/30 bg-warning-soft/75 p-4 sm:flex-row sm:items-center">
      <div className="text-sm text-warning">
        <p className="m-0 font-semibold">Microphone access is blocked or unavailable</p>
        <p className="mt-0.5 mb-0 text-xs opacity-90">
          Allow microphone permissions in your browser site settings, then click Retry. You can still book, reschedule, or cancel appointments directly on the right.
        </p>
      </div>
      <button type="button" className="btn btn-secondary btn-sm shrink-0" onClick={onRetry}>
        Retry access
      </button>
    </div>
  );
}
