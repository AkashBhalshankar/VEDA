import { useEffect, useRef, useState } from "react";
import { connectLive } from "./api.js";

/** Live data from /ws: metrics, voice state, mute flag, what VEDA last heard, connection flag, and voice turns. */
export function useLive(onVoiceTurn, connect = connectLive, heardMs = 8000, noticeMs = 60000) {
  const [metrics, setMetrics] = useState(null);
  const [voice, setVoice] = useState("off");
  const [connected, setConnected] = useState(false);
  const [heard, setHeard] = useState(null);
  const [muted, setMuted] = useState(false);
  const [notice, setNotice] = useState(null);
  const noticeTimer = useRef(null);
  const turnRef = useRef(onVoiceTurn);
  turnRef.current = onVoiceTurn;
  const timer = useRef(null);

  useEffect(() => {
    const stop = connect((msg) => {
      if (msg.type === "metrics") setMetrics(msg);
      else if (msg.type === "voice_state") setVoice(msg.state);
      else if (msg.type === "mute") setMuted(!!msg.muted);
      else if (msg.type === "reminder" || msg.type === "focus" || msg.type === "notice") {
        setNotice({ kind: msg.type, text: msg.text, id: msg.id ?? null });
        clearTimeout(noticeTimer.current);
        noticeTimer.current = setTimeout(() => setNotice(null), noticeMs);
      }
      else if (msg.type === "voice_turn" && turnRef.current) turnRef.current(msg);
      else if (msg.type === "heard") {
        setHeard({ text: msg.text, woke: msg.woke });
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setHeard(null), heardMs);
      }
    }, setConnected);
    return () => { clearTimeout(timer.current); clearTimeout(noticeTimer.current); stop(); };
  }, [connect, heardMs, noticeMs]);

  return { metrics, voice, connected, heard, muted, notice, dismissNotice: () => setNotice(null) };
}
