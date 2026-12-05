import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Headphones,
  Info,
  Mic,
  MicOff,
  PhoneOff,
  RefreshCw,
  Volume2,
} from "lucide-react";
import { ENDPOINTS, get, patch, post } from "../api";
import { Button } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Panel } from "../components/ui/Panel";
import { StatusChip } from "../components/ui/StatusChip";
import { useToast } from "../components/ui/Toast";
import { ConnectionStatus } from "../components/voice/ConnectionStatus";
import { Transcript } from "../components/voice/Transcript";
import { HandoffDetail } from "../components/staff/HandoffDetail";
import { HandoffList } from "../components/staff/HandoffList";
import usePolling from "../hooks/usePolling";
import { mergeTranscriptionTurns, useLiveKitRoom } from "../lib/livekit";

const POLL_MS = 6000;

function clockTime() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function Handoffs() {
  const { add } = useToast();
  const [selected, setSelected] = useState(null);

  const fetchHandoffs = useCallback(async (signal) => {
    const data = await get(ENDPOINTS.handoffs, { signal });
    return Array.isArray(data?.handoffs) ? data.handoffs : [];
  }, []);

  const {
    data: handoffData,
    error: handoffsError,
    loading,
    refreshing,
    retrying,
    refresh: refreshHandoffs,
  } = usePolling(fetchHandoffs, { intervalMs: POLL_MS });

  const handoffs = handoffData ?? [];
  const error = handoffsError
    ? handoffsError.status === 401 || handoffsError.status === 403
      ? "Your session cannot read the handoff queue. Sign in as a doctor or admin."
      : handoffsError.message || "Could not load the handoff queue."
    : "";

  const [joined, setJoined] = useState(null);
  const [turns, setTurns] = useState([]);
  const [muted, setMuted] = useState(false);
  const [joining, setJoining] = useState(false);
  const [closing, setClosing] = useState(false);
  const [joinError, setJoinError] = useState("");

  const joinedRef = useRef(null);
  useEffect(() => {
    joinedRef.current = joined;
  }, [joined]);

  const addSystemTurn = useCallback((text) => {
    setTurns((prev) => [...prev, { speaker: "system", text, time: clockTime() }]);
  }, []);

  const handleTranscription = useCallback(
    ({ segments, participant, localIdentity }) => {
      setTurns((prev) =>
        mergeTranscriptionTurns(prev, segments, participant, localIdentity)
      );
    },
    []
  );

  const handleRoomDisconnected = useCallback(() => {
    if (joinedRef.current) {
      setJoinError("The live call disconnected.");
    }
    setJoined(null);
    joinedRef.current = null;
  }, []);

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
    onDisconnected: handleRoomDisconnected,
  });

  const connected = connectionState === "connected";
  const reconnecting = connectionState === "reconnecting";

  // Keep the selected ticket in sync with the freshly polled queue.
  useEffect(() => {
    if (!handoffData) return;
    setSelected((prev) => {
      if (!prev) return null;
      return handoffData.find((ticket) => ticket.id === prev.id) || null;
    });
  }, [handoffData]);

  const handleJoin = async (handoff) => {
    if (!handoff?.id) return;
    setJoining(true);
    setJoinError("");
    setTurns([]);
    setMuted(false);

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((track) => track.stop());
    } catch (_err) {
      setJoinError("Microphone access is needed to join a live call.");
      setJoining(false);
      return;
    }

    try {
      const session = await post(ENDPOINTS.handoffJoin(handoff.id));
      addSystemTurn(`Joining live call ${session.room_name}…`);
      await connect({ url: session.url, token: session.token });
      const ticket = session.ticket || handoff;
      setJoined(ticket);
      joinedRef.current = ticket;
      setSelected(ticket);
      addSystemTurn(
        "Connected as clinic staff. The AI receptionist is paused. You can speak to the caller now."
      );
      add({
        title: "Joined live call",
        message: `Handoff #${ticket.id} is connected.`,
        variant: "success",
        duration: 4000,
      });
      refreshHandoffs({ quiet: true });
    } catch (err) {
      setJoinError(err?.message || "Could not join this call.");
      await disconnect();
    } finally {
      setJoining(false);
    }
  };

  const handleMuteToggle = async () => {
    const nextMuted = !muted;
    try {
      await setRoomMuted(nextMuted);
      setMuted(nextMuted);
    } catch (_err) {
      add({
        title: "Microphone could not be updated",
        message: "Check browser microphone permissions.",
        variant: "warning",
      });
    }
  };

  const handleEnableAudio = async () => {
    try {
      await startAudio();
    } catch (_err) {
      add({
        title: "Audio still blocked",
        message: "Tap the page, then press Enable sound again.",
        variant: "warning",
      });
    }
  };

  const handleLeave = async () => {
    await disconnect();
    setJoined(null);
    joinedRef.current = null;
    setTurns([]);
    setJoinError("");
    refreshHandoffs({ quiet: true });
  };

  const handleClose = async () => {
    if (!joined?.id) return;
    setClosing(true);
    try {
      await patch(ENDPOINTS.handoff(joined.id), { status: "closed" });
      add({
        title: "Handoff closed",
        message: `Ticket #${joined.id} is closed.`,
        variant: "success",
        duration: 3500,
      });
      await handleLeave();
      setSelected(null);
      refreshHandoffs();
    } catch (err) {
      add({
        title: "Could not close handoff",
        message: err?.message || "Try again in a moment.",
        variant: "danger",
      });
    } finally {
      setClosing(false);
    }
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
        <div className="flex flex-wrap items-center gap-2">
          <StatusChip variant={joined ? "confirmed" : "pending"}>
            {joined ? "Staff connected" : "Live queue"}
          </StatusChip>
          {retrying && (
            <StatusChip variant="pending" size="small" role="status">
              Retrying…
            </StatusChip>
          )}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => refreshHandoffs()}
          >
            <RefreshCw size={14} />
            Refresh
          </Button>
        </div>
      </div>

      <div ref={audioContainerRef} className="hidden" aria-hidden="true" />

      {error && (
        <div className="flex items-start gap-3 rounded-2xl border border-danger/25 bg-danger-soft px-4 py-3.5 text-xs leading-relaxed text-danger">
          <Info size={16} className="mt-0.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {joinError && (
        <div className="flex items-start gap-3 rounded-2xl border border-warning/30 bg-warning-soft/75 px-4 py-3.5 text-xs leading-relaxed text-warning">
          <Info size={16} className="mt-0.5 shrink-0" />
          <span>{joinError}</span>
        </div>
      )}

      {joined && (
        <Panel className="border-primary/25">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-3">
            <div>
              <div className="flex items-center gap-2">
                <Headphones size={17} className="text-primary" />
                <h3 className="m-0 font-display text-base font-bold text-ink">
                  Live call · Handoff #{joined.id}
                </h3>
              </div>
              <p className="numeric mt-1 mb-0 font-mono text-[0.6875rem] text-muted">
                Room {joined.call_id}
              </p>
            </div>
            <ConnectionStatus connected={connected} reconnecting={reconnecting} />
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-2.5">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={handleMuteToggle}
              disabled={!connected}
            >
              {muted ? <MicOff size={15} /> : <Mic size={15} />}
              {muted ? "Unmute" : "Mute"}
            </Button>
            {audioBlocked && connected && (
              <Button type="button" variant="secondary" size="sm" onClick={handleEnableAudio}>
                <Volume2 size={15} />
                Enable sound
              </Button>
            )}
            <Button type="button" variant="secondary" size="sm" onClick={handleLeave}>
              <PhoneOff size={15} />
              Leave call
            </Button>
            <Button
              type="button"
              variant="danger"
              size="sm"
              loading={closing}
              onClick={handleClose}
            >
              Close ticket
            </Button>
          </div>

          <div className="mt-4">
            {turns.length === 0 ? (
              <EmptyState
                title="Waiting for conversation audio"
                description="Live transcript segments from the caller and AI receptionist appear here as staff joins."
              />
            ) : (
              <Transcript turns={turns} className="max-h-[280px]" />
            )}
          </div>
        </Panel>
      )}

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
              loading={joining}
              joinedId={joined?.id}
            />
          ) : (
            <Panel>
              <EmptyState
                icon={Headphones}
                title="Select a handoff ticket"
                description="When a patient requests human assistance during a live call, select their ticket to inspect context and join the same LiveKit room."
              />
            </Panel>
          )}
        </section>
      </div>
    </div>
  );
}
