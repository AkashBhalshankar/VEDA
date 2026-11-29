import { useEffect, useRef, useState } from "react";
import { connectLive } from "./api.js";

/** Live data from /ws: latest metrics, voice state, connection flag, and a callback for voice turns. */
export function useLive(onVoiceTurn, connect = connectLive) {
  const [metrics, setMetrics] = useState(null);
  const [voice, setVoice] = useState("off");
  const [connected, setConnected] = useState(false);
  const turnRef = useRef(onVoiceTurn);
  turnRef.current = onVoiceTurn;

  useEffect(() => connect((msg) => {
    if (msg.type === "metrics") setMetrics(msg);
    else if (msg.type === "voice_state") setVoice(msg.state);
    else if (msg.type === "voice_turn" && turnRef.current) turnRef.current(msg);
  }, setConnected), [connect]);

  return { metrics, voice, connected };
}
