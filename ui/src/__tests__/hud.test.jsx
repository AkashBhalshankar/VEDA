// covers: F3, F4, P1, S1, S2, S3
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Hud from "../Hud.jsx";
import Boot from "../Boot.jsx";
import Orb, { openHud } from "../Orb.jsx";
import Ring from "../components/Ring.jsx";
import { connectLive, formatBytes, wsUrl } from "../api.js";
import { route } from "../main.jsx";

vi.mock("../main.jsx", async () => {
  // main.jsx renders into #root on import; only the pure route() helper is needed here.
  return {
    route: (hash) => (hash.startsWith("#/boot") ? "boot" : hash.startsWith("#/orb") ? "orb" : "hud"),
  };
});

afterEach(cleanup);

const METRICS = {
  type: "metrics", cpu: 23, ram: 61, disk: 98, disk_mount: "C:\\", score: 75, score_reasons: ["C:\\ almost full"],
  battery: { percent: 99, plugged: true }, uptime_sec: 7200, temps: { available: false, sensors: [] },
  alerts: [{ id: "disk-c", level: "high", title: "C: is 98% full", detail: "4.9 GB free",
    actions: [{ label: "Clean junk", command: "clean junk" }, { label: "Review first", command: "what's eating my disk C:" }] }],
};

/** Fake live connection: the test pushes messages and connection status. */
function fakeConnect() {
  const ctl = { send: null, status: null, closed: false };
  ctl.connect = (onMessage, onStatus) => {
    ctl.send = (m) => act(() => onMessage(m));
    ctl.status = (s) => act(() => onStatus(s));
    return () => { ctl.closed = true; };
  };
  return ctl;
}

const briefing = () => Promise.resolve({ greeting: "Good evening, Akash.", lines: ["Health score 75/100", "1 alert"] });

describe("HUD reminders", () => {
  it("shows a reminder banner with snooze and dismiss, and clears it after a while", async () => {
    const live = fakeConnect();
    const post = vi.fn(() => Promise.resolve({ reply: "Snoozed for 10 minutes.", session_id: "s" }));
    render(<Hud connect={live.connect} post={post} loadBriefing={briefing} />);
    expect(screen.queryByTestId("notice")).toBeNull();
    live.send({ type: "reminder", text: "call the bank", id: 7 });
    expect(screen.getByTestId("notice").textContent).toContain("call the bank");
    fireEvent.click(screen.getByText("Snooze 10 min"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "snooze for 10 minutes" }));
    expect(screen.queryByTestId("notice")).toBeNull();
    live.send({ type: "focus", text: "Break over. Back to focus." });
    expect(screen.getByTestId("notice").textContent).toContain("Focus");
    expect(screen.queryByText("Snooze 10 min")).toBeNull();  // only reminders can be snoozed
    fireEvent.click(screen.getByText("Dismiss"));
    expect(screen.queryByTestId("notice")).toBeNull();
    live.send({ type: "notice", text: "The model llama3.2:3b finished downloading." });
    expect(screen.getByTestId("notice").textContent).toContain("VEDA");
    expect(screen.getByTestId("notice").textContent).toContain("finished downloading");
  });
});

describe("HUD mute button", () => {
  it("works in the real app, where no post function is passed in (uses fetch with the CSRF header)", async () => {
    const live = fakeConnect();
    const fetchMock = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ muted: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<Hud connect={live.connect} loadBriefing={briefing} />);
    live.send({ type: "voice_state", state: "idle" });
    fireEvent.click(screen.getByTestId("mute"));
    const [url, init] = fetchMock.mock.calls.find(([u]) => u === "/voice/mute");
    expect(init.method).toBe("POST");
    expect(init.headers["X-VEDA"]).toBe("1");
    expect(JSON.parse(init.body)).toEqual({ muted: true });
    vi.unstubAllGlobals();
  });

  it("is hidden while voice is off, toggles the mic through the API and follows mute events", async () => {
    const live = fakeConnect();
    const post = vi.fn(() => Promise.resolve({ muted: true }));
    render(<Hud connect={live.connect} post={post} loadBriefing={briefing} />);
    expect(screen.queryByTestId("mute")).toBeNull();
    live.send({ type: "voice_state", state: "idle" });
    const button = screen.getByTestId("mute");
    expect(button.textContent).toBe("Mute");
    fireEvent.click(button);
    expect(post).toHaveBeenCalledWith("/voice/mute", { muted: true });
    live.send({ type: "mute", muted: true });
    live.send({ type: "voice_state", state: "muted" });
    expect(screen.getByTestId("voice-chip").textContent).toContain("Muted");
    expect(screen.getByTestId("mute").textContent).toBe("Unmute");
    fireEvent.click(screen.getByTestId("mute"));
    expect(post).toHaveBeenLastCalledWith("/voice/mute", { muted: false });
    live.send({ type: "mute", muted: false });
    live.send({ type: "voice_state", state: "idle" });
    expect(screen.getByTestId("voice-chip").textContent).toContain("Hey Veda");
  });
});

describe("HUD (S1)", () => {
  it("updates the rings live and shows score, alerts, briefing and voice chip", async () => {
    const live = fakeConnect();
    render(<Hud connect={live.connect} post={vi.fn()} loadBriefing={briefing} />);
    expect(screen.getByRole("status").textContent).toContain("Connecting");
    live.status(true);
    live.send(METRICS);
    expect(screen.getByLabelText("CPU 23 percent")).toBeTruthy();
    expect(screen.getByLabelText("RAM 61 percent")).toBeTruthy();
    expect(screen.getByLabelText("Disk C: 98 percent")).toBeTruthy();
    expect(screen.getByTestId("score").textContent).toBe("75/100");
    expect(screen.getByText("C: is 98% full")).toBeTruthy();
    expect(await screen.findByText("Good evening, Akash.")).toBeTruthy();
    live.send({ ...METRICS, cpu: 80 });
    expect(screen.getByLabelText("CPU 80 percent")).toBeTruthy();
    live.send({ type: "voice_state", state: "listening" });
    expect(screen.getByTestId("voice-chip").textContent).toContain("Listening");
    live.status(false);
    expect(screen.getByRole("status").textContent).toContain("Backend offline");
  });

  it("alert button triggers a proposal, approval card approves it", async () => {
    const live = fakeConnect();
    const post = vi.fn(async (path) => {
      if (path === "/alerts/action") {
        return { session_id: "s1", text: "Dry run: 2 files, 1.5 GB -> Recycle Bin.",
          proposal: { id: 7, status: "proposed", kind: "trash", count: 2, total_bytes: 1610612736 } };
      }
      if (path === "/proposals/7/approve") return { session_id: "s1", text: "Moved 2 files (1.5 GB) to the Recycle Bin." };
      throw new Error(path);
    });
    render(<Hud connect={live.connect} post={post} loadBriefing={briefing} />);
    live.status(true);
    live.send(METRICS);
    fireEvent.click(screen.getByText("Clean junk"));
    expect(await screen.findByText(/Dry run: 2 files/)).toBeTruthy();
    expect(post).toHaveBeenCalledWith("/alerts/action", { command: "clean junk", session_id: null });
    expect(screen.getByText("2 files, 1.5 GB to the Recycle Bin")).toBeTruthy();
    fireEvent.click(screen.getByText("Approve"));
    expect(await screen.findByText("Moved 2 files (1.5 GB) to the Recycle Bin.")).toBeTruthy();
    expect(post).toHaveBeenCalledWith("/proposals/7/approve", { session_id: "s1", second_confirm: false });
    expect(screen.queryByText("Approve")).toBeNull();
  });

  it("asks for a second confirmation, rejects, undoes and reports errors", async () => {
    const live = fakeConnect();
    const prop = { id: 3, status: "proposed", kind: "trash", count: 900, total_bytes: 10 };
    const post = vi.fn(async (path, body) => {
      if (path === "/chat" && body.message === "clean junk") return { session_id: "s", text: "Dry run", proposal: prop };
      if (path === "/chat" && body.message === "again") return { session_id: "s", text: "Dry run 2", proposal: { ...prop, id: 4 } };
      if (path === "/proposals/3/approve" && !body.second_confirm) return { session_id: "s", text: "Large job", needs_second_confirm: true };
      if (path === "/proposals/3/approve") return { session_id: "s", text: "Moved 900 files" };
      if (path === "/proposals/4/reject") return { ok: true, message: "Cancelled. Nothing was changed." };
      if (path === "/undo") return { ok: true, message: "Restored 900 files." };
      throw new Error("down");
    });
    render(<Hud connect={live.connect} post={post} loadBriefing={briefing} />);
    const input = screen.getByLabelText("message");
    fireEvent.change(input, { target: { value: "clean junk" } });
    fireEvent.submit(input.closest("form"));
    fireEvent.click(await screen.findByText("Approve"));
    fireEvent.click(await screen.findByText("Confirm again"));
    expect(await screen.findByText("Moved 900 files")).toBeTruthy();
    fireEvent.change(input, { target: { value: "again" } });
    fireEvent.submit(input.closest("form"));
    fireEvent.click(await screen.findByText("Reject"));
    expect(await screen.findByText("Cancelled. Nothing was changed.")).toBeTruthy();
    fireEvent.click(screen.getByText("Undo"));
    expect(await screen.findByText("Restored 900 files.")).toBeTruthy();
    fireEvent.change(input, { target: { value: "boom" } });
    fireEvent.submit(input.closest("form"));
    expect(await screen.findByText(/Can't reach VEDA/)).toBeTruthy();
  });

  it("shows voice turns in the chat with their language", async () => {
    const live = fakeConnect();
    render(<Hud connect={live.connect} post={vi.fn()} loadBriefing={briefing} />);
    live.send({ type: "voice_turn", heard: "నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది", language: "te", reply: "CPU 12%", proposal: null });
    expect(screen.getByText("నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది")).toBeTruthy();
    expect(screen.getByText("CPU 12%")).toBeTruthy();
    expect(screen.getAllByText("te").length).toBe(2);
  });

  it("shows what VEDA heard, so ignored speech is never silent, then clears it", () => {
    vi.useFakeTimers();
    const live = fakeConnect();
    render(<Hud connect={live.connect} post={vi.fn()} loadBriefing={briefing} />);
    expect(screen.queryByTestId("heard")).toBeNull();
    live.send({ type: "heard", text: "What is this system?", woke: false });
    expect(screen.getByTestId("heard").textContent).toBe('Heard "What is this system?" - say "Hey Veda" first');
    live.send({ type: "heard", text: "Hey Veda, clean junk", woke: true });
    expect(screen.getByTestId("heard").textContent).toBe('Heard: "Hey Veda, clean junk"');
    act(() => { vi.advanceTimersByTime(8100); });
    expect(screen.queryByTestId("heard")).toBeNull();
    vi.useRealTimers();
  });

  it("toggles the theme", () => {
    render(<Hud connect={fakeConnect().connect} post={vi.fn()} loadBriefing={briefing} />);
    document.documentElement.dataset.theme = "light";
    fireEvent.click(screen.getByLabelText("toggle theme"));
    expect(document.documentElement.dataset.theme).toBe("dark");
  });
});

describe("Ring", () => {
  it("clamps values and draws the arc", () => {
    render(<Ring label="CPU" value={150} color="teal" />);
    expect(screen.getByLabelText("CPU 100 percent")).toBeTruthy();
    expect(screen.getByTestId("ring-CPU").getAttribute("stroke-dashoffset")).toBe("0");
    cleanup();
    render(<Ring label="RAM" value={undefined} color="amber" />);
    expect(screen.getByLabelText("RAM 0 percent")).toBeTruthy();
  });
});

describe("Boot (S2)", () => {
  it("shows checks one by one, speaks the greeting and moves to the HUD", async () => {
    vi.useFakeTimers();
    const status = { ok: true, greeting: "Good evening, Akash, all systems online.",
      checks: [{ name: "Backend", status: "ok", detail: "online" }, { name: "Ollama", status: "ok", detail: "up" },
        { name: "Internet", status: "warn", detail: "offline" }] };
    const speak = vi.fn(() => Promise.resolve({ spoken: true }));
    const done = vi.fn();
    render(<Boot load={() => Promise.resolve(status)} speak={speak} done={done} stepMs={100} holdMs={200} />);
    expect(screen.getByText("Initializing Veda...")).toBeTruthy();
    await act(async () => { await Promise.resolve(); });
    await act(async () => { vi.advanceTimersByTime(100); });
    expect(screen.getByTestId("boot-checks").children.length).toBe(1);
    for (let i = 0; i < 2; i += 1) {
      await act(async () => { vi.advanceTimersByTime(100); }); // each step schedules the next after render
    }
    expect(screen.getByTestId("boot-checks").children.length).toBe(3);
    expect(screen.getByText("Good evening, Akash, all systems online.")).toBeTruthy();
    expect(speak).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(200); });
    await act(async () => { vi.advanceTimersByTime(600); });
    expect(done).toHaveBeenCalledTimes(1);
    expect(speak).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });

  it("waits for the backend and retries", async () => {
    vi.useFakeTimers();
    const load = vi.fn().mockRejectedValueOnce(new Error("down")).mockResolvedValue({ ok: true, greeting: "hi", checks: [] });
    render(<Boot load={load} speak={() => Promise.resolve()} done={() => {}} retryMs={500} />);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getByText("Waiting for VEDA backend...")).toBeTruthy();
    await act(async () => { vi.advanceTimersByTime(500); await Promise.resolve(); });
    expect(load).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });
});

describe("Orb (S3)", () => {
  it("shows voice state and offline", () => {
    const live = fakeConnect();
    render(<Orb connect={live.connect} />);
    const orb = screen.getByRole("button");
    expect(orb.dataset.state).toBe("offline");
    expect(document.body.classList.contains("orb-mode")).toBe(true);
    live.status(true);
    live.send({ type: "voice_state", state: "thinking" });
    expect(orb.dataset.state).toBe("thinking");
  });

  it("opens the HUD through Electron, Tauri or the hash route", () => {
    const showMain = vi.fn();
    openHud({ veda: { showMain } });
    expect(showMain).toHaveBeenCalled();
    const invoke = vi.fn();
    openHud({ __TAURI__: { core: { invoke } } });
    expect(invoke).toHaveBeenCalledWith("show_main");
    const win = { location: { hash: "#/orb" } };
    openHud(win);
    expect(win.location.hash).toBe("#/");
  });
});

describe("api helpers", () => {
  it("builds the websocket url and formats sizes", () => {
    expect(wsUrl("/ws", { protocol: "http:", host: "127.0.0.1:8765" })).toBe("ws://127.0.0.1:8765/ws");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(route("#/orb")).toBe("orb");
  });

  it("reconnects after the socket closes", async () => {
    vi.useFakeTimers();
    const sockets = [];
    class FakeWS { constructor() { sockets.push(this); } close() { this.onclose?.(); } }
    const status = [];
    const msgs = [];
    const stop = connectLive((m) => msgs.push(m), (s) => status.push(s), { retryMs: 100, WS: FakeWS });
    sockets[0].onopen();
    sockets[0].onmessage({ data: '{"type":"metrics"}' });
    sockets[0].onmessage({ data: "not json" });
    sockets[0].onclose();
    vi.advanceTimersByTime(100);
    expect(sockets.length).toBe(2);
    expect(status).toEqual([true, false]);
    expect(msgs).toEqual([{ type: "metrics" }]);
    stop();
    vi.advanceTimersByTime(500);
    expect(sockets.length).toBe(2);
    vi.useRealTimers();
  });
});
