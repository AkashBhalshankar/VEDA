import { useEffect, useRef, useState } from "react";
import { connectLive } from "./api.js";

const KEEP = 90; // samples of CPU / RAM / disk kept for the live graphs (about three minutes)

/**
 * Live data from /ws: metrics (+ a short history for graphs), voice state, mute flag, what VEDA last heard,
 * connection flag, voice turns, notices, screen changes ("navigate") and new approvals ("proposal").
 */
export function useLive(onVoiceTurn, connect = connectLive, heardMs = 8000, noticeMs = 60000) {
  const [metrics, setMetrics] = useState(null);
  const [history, setHistory] = useState([]);
  const [voice, setVoice] = useState("off");
  const [connected, setConnected] = useState(false);
  const [heard, setHeard] = useState(null);
  const [muted, setMuted] = useState(false);
  const [notice, setNotice] = useState(null);
  const [navigate, setNavigate] = useState(null); // { screen, n }: n changes on every event
  const [proposalPulse, setProposalPulse] = useState(0);
  const noticeTimer = useRef(null);
  const turnRef = useRef(onVoiceTurn);
  turnRef.current = onVoiceTurn;
  const timer = useRef(null);
  const navCount = useRef(0);

  useEffect(() => {
    const stop = connect((msg) => {
      if (msg.type === "metrics") {
        setMetrics(msg);
        setHistory((h) => [...h, { cpu: msg.cpu, ram: msg.ram, disk: msg.disk }].slice(-KEEP));
      } else if (msg.type === "voice_state") setVoice(msg.state);
      else if (msg.type === "mute") setMuted(!!msg.muted);
      else if (msg.type === "navigate") setNavigate({ screen: msg.screen, n: ++navCount.current });
      else if (msg.type === "proposal") setProposalPulse((n) => n + 1);
      else if (msg.type === "reminder" || msg.type === "focus" || msg.type === "notice") {
        setNotice({ kind: msg.type, text: msg.text, id: msg.id ?? null });
        clearTimeout(noticeTimer.current);
        noticeTimer.current = setTimeout(() => setNotice(null), noticeMs);
      } else if (msg.type === "voice_turn") {
        setProposalPulse((n) => n + 1);
        if (turnRef.current) turnRef.current(msg);
      } else if (msg.type === "heard") {
        setHeard({ text: msg.text, woke: msg.woke });
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setHeard(null), heardMs);
      }
    }, setConnected);
    return () => { clearTimeout(timer.current); clearTimeout(noticeTimer.current); stop(); };
  }, [connect, heardMs, noticeMs]);

  return { metrics, history, voice, connected, heard, muted, notice, navigate, proposalPulse,
    dismissNotice: () => setNotice(null) };
}
