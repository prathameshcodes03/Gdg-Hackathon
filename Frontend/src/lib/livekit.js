/**
 * Browser LiveKit transport helpers.
 *
 * The backend mints a short-lived token; this module owns the WebRTC room,
 * remote audio playback, active-speaker state, and the transcription stream
 * that LiveKit Agents publishes on `lk.transcription`.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Room, RoomEvent, Track } from "livekit-client";

/** LiveKit marks agent participants with kind=AGENT (or an agent permission). */
export function isAgentParticipant(participant) {
  if (!participant) return false;
  if (participant.isAgent) return true;
  const name = `${participant.identity || ""} ${participant.name || ""}`;
  return /dental[-_ ]?agent|dentora|receptionist/i.test(name);
}

/**
 * Map a transcription sender to the UI conversation roles.
 *
 * LiveKit Agents sets the sender identity to the transcribed participant, so
 * the local participant is the caller and an AGENT-kind participant is the
 * assistant. Any other human participant (for example a supervisor) is caller.
 */
export function classifySpeaker(participant, localIdentity) {
  if (!participant) return "agent";
  if (localIdentity && participant.identity === localIdentity) return "caller";
  return isAgentParticipant(participant) ? "agent" : "caller";
}

function clockTime() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/**
 * Merge a batch of transcription segments into the transcript array.
 *
 * Segments are upserted by id so the interim (partial) text replaces itself
 * when the final segment arrives instead of duplicating the sentence.
 */
export function mergeTranscriptionTurns(prev, segments, participant, localIdentity) {
  if (!Array.isArray(segments) || segments.length === 0) return prev;
  const speaker = classifySpeaker(participant, localIdentity);
  const time = clockTime();
  let next = prev;

  for (const segment of segments) {
    const text = (segment?.text || "").trim();
    if (!text) continue;
    const id =
      segment.id ||
      `${participant?.identity || "unknown"}:${segment.startTime ?? 0}:${text.slice(0, 16)}`;
    const index = next.findIndex((turn) => turn.id === id);
    const final = Boolean(segment.final);

    if (index >= 0) {
      next = next.slice();
      next[index] = { ...next[index], text, partial: !final, speaker };
    } else {
      next = [
        ...next,
        {
          id,
          speaker,
          text,
          partial: !final,
          time,
        },
      ];
    }
  }
  return next;
}

export function createVoiceRoom() {
  return new Room({
    adaptiveStream: false,
    dynacast: false,
    audioCaptureDefaults: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });
}

/**
 * Shared room lifecycle for the caller page and the staff supervisor panel.
 *
 * `handlers` may change every render; the hook reads the latest object from a
 * ref so event subscriptions stay stable.
 */
export function useLiveKitRoom(handlers = {}) {
  const roomRef = useRef(null);
  const audioContainerRef = useRef(null);
  const listenersRef = useRef([]);
  const handlersRef = useRef(handlers);

  const [connectionState, setConnectionState] = useState("idle");
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [agentSpeaking, setAgentSpeaking] = useState(false);
  const [localIdentity, setLocalIdentity] = useState(null);

  useEffect(() => {
    handlersRef.current = handlers;
  }, [handlers]);

  const detachAudio = useCallback(() => {
    const container = audioContainerRef.current;
    if (!container) return;
    container.querySelectorAll("audio").forEach((el) => el.remove());
  }, []);

  const disconnect = useCallback(async () => {
    listenersRef.current.forEach((off) => {
      try {
        off();
      } catch (_err) {
        // Listener removal is best-effort during teardown.
      }
    });
    listenersRef.current = [];
    const room = roomRef.current;
    roomRef.current = null;
    if (room) {
      try {
        await room.disconnect();
      } catch (_err) {
        // Already disconnected.
      }
    }
    detachAudio();
    setConnectionState("idle");
    setAgentSpeaking(false);
    setLocalIdentity(null);
  }, [detachAudio]);

  const connect = useCallback(
    async ({ url, token }) => {
      await disconnect();
      setConnectionState("connecting");
      setAudioBlocked(false);

      const room = createVoiceRoom();
      roomRef.current = room;
      const on = (event, handler) => {
        room.on(event, handler);
        listenersRef.current.push(() => room.off(event, handler));
      };

      on(RoomEvent.Connected, () => setConnectionState("connected"));
      on(RoomEvent.Reconnecting, () => setConnectionState("reconnecting"));
      on(RoomEvent.SignalReconnecting, () => setConnectionState("reconnecting"));
      on(RoomEvent.Reconnected, () => {
        setConnectionState("connected");
        setAudioBlocked(!room.canPlaybackAudio);
      });
      on(RoomEvent.Disconnected, (reason) => {
        setConnectionState("disconnected");
        setAgentSpeaking(false);
        handlersRef.current.onDisconnected?.(reason);
      });
      on(RoomEvent.TrackSubscribed, (track, publication, participant) => {
        if (track.kind !== Track.Kind.Audio) return;
        const element = track.attach();
        element.autoplay = true;
        element.setAttribute("playsinline", "true");
        element.style.display = "none";
        (audioContainerRef.current || document.body).appendChild(element);
        handlersRef.current.onTrackSubscribed?.({ participant, publication });
      });
      on(RoomEvent.TrackUnsubscribed, (track) => {
        track.detach().forEach((element) => element.remove());
      });
      on(RoomEvent.ActiveSpeakersChanged, (speakers) => {
        const agent = speakers.some(isAgentParticipant);
        setAgentSpeaking(agent);
        handlersRef.current.onActiveSpeakers?.({ speakers, agentSpeaking: agent });
      });
      on(RoomEvent.TranscriptionReceived, (segments, participant) => {
        handlersRef.current.onTranscription?.({
          segments,
          participant,
          localIdentity: room.localParticipant.identity,
        });
      });
      on(RoomEvent.AudioPlaybackStatusChanged, () => {
        setAudioBlocked(!room.canPlaybackAudio);
      });
      on(RoomEvent.ParticipantConnected, (participant) => {
        handlersRef.current.onParticipantConnected?.({
          participant,
          agent: isAgentParticipant(participant),
        });
      });
      on(RoomEvent.ParticipantDisconnected, (participant) => {
        handlersRef.current.onParticipantDisconnected?.({
          participant,
          agent: isAgentParticipant(participant),
        });
      });

      try {
        await room.connect(url, token);
        setLocalIdentity(room.localParticipant.identity);
        try {
          await room.localParticipant.setMicrophoneEnabled(true);
        } catch (err) {
          handlersRef.current.onError?.({ scope: "microphone", error: err });
        }
        try {
          await room.startAudio();
        } catch (_err) {
          // Autoplay can be blocked until the user presses "Enable sound".
        }
        setConnectionState("connected");
        setAudioBlocked(!room.canPlaybackAudio);
        return room;
      } catch (err) {
        setConnectionState("error");
        roomRef.current = null;
        try {
          await room.disconnect();
        } catch (_disconnectErr) {
          // ignore
        }
        listenersRef.current.forEach((off) => off());
        listenersRef.current = [];
        detachAudio();
        throw err;
      }
    },
    [detachAudio, disconnect]
  );

  const setMuted = useCallback(async (muted) => {
    const room = roomRef.current;
    if (!room) return false;
    await room.localParticipant.setMicrophoneEnabled(!muted);
    return true;
  }, []);

  const startAudio = useCallback(async () => {
    const room = roomRef.current;
    if (!room) return false;
    await room.startAudio();
    setAudioBlocked(!room.canPlaybackAudio);
    return room.canPlaybackAudio;
  }, []);

  useEffect(
    () => () => {
      listenersRef.current.forEach((off) => {
        try {
          off();
        } catch (_err) {
          // ignore
        }
      });
      listenersRef.current = [];
      roomRef.current?.disconnect().catch(() => {});
      roomRef.current = null;
    },
    []
  );

  return {
    connect,
    disconnect,
    setMuted,
    startAudio,
    audioContainerRef,
    connectionState,
    audioBlocked,
    agentSpeaking,
    localIdentity,
    roomRef,
  };
}
