// covers: F3, F4, P1, S1, S2, S3
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Hud, { SCREENS } from "../Hud.jsx";
import Boot from "../Boot.jsx";
import Orb, { openHud } from "../Orb.jsx";
import { Bar, Equalizer, Spark } from "../components/kit.jsx";
import { Approvals } from "../components/Overlays.jsx";
import { connectLive, formatBytes, wsUrl } from "../api.js";
import { route } from "../main.jsx";

vi.mock("../main.jsx", async () => {
  // main.jsx renders into #root on import; only the pure route() helper is needed here.
  return {
    route: (hash) => (hash.startsWith("#/boot") ? "boot" : hash.startsWith("#/orb") ? "orb" : "hud"),
  };
});

beforeEach(() => { window.location.hash = ""; try { localStorage.clear(); } catch { /* ignore */ } });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

const METRICS = {
  type: "metrics", cpu: 23, ram: 61, disk: 98, disk_mount: "C:\\", score: 75, score_reasons: ["C:\\ almost full"],
  battery: { percent: 99, plugged: true }, uptime_sec: 7200,
  temps: { available: true, sensors: [{ label: "CPU", celsius: 71 }] },
  alerts: [{ id: "disk-c", level: "high", title: "C: is 98% full", detail: "4.9 GB free",
    actions: [{ label: "Clean junk", command: "clean junk" }, { label: "Review first", command: "what's eating my disk C:" }] }],
};

const PANELS = {
  home: { briefing: { greeting: "Good evening, Akash.", lines: ["Health score 75/100", "1 alert"] },
    reminders: [{ id: 1, text: "call the bank", at: "2026-11-30T17:26", repeat: null }],
    todos: [{ id: 1, text: "buy milk", due: null }], focus: { phase: "work", remaining: 1500, block: 1, cycles: 4, minutes_today: 5 },
    notes: 2, pending: [] },
  study: { loaded: true, plan: "90-day study plan", mode: "today", hours_per_day: 6, start: "2026-12-01", end: "2027-02-28", total_days: 90,
    day: { date: "2026-12-01", weekday: "Tuesday", number: 1, week: 1, off: false, focus: "Array basics | Client-server, IP, DNS", done: 1, total: 3 },
    tasks: [{ index: 0, time: "09:00-10:30", track: "DSA (Python)", task: "Two Sum (1)", done: true, state: "done", minutes: 90 },
      { index: 1, time: "10:30-11:30", track: "System design", task: "Theory: Client-server, IP, DNS", done: false, state: "now", minutes: 60 },
      { index: 2, time: "14:00-16:00", track: "GenAI bootcamp", task: "Live session 1", done: false, state: "later", minutes: 120 }],
    next: { index: 1 }, progress: { done: 1, total: 385, percent: 0 },
    tracks: [{ name: "DSA (Python)", done: 1, total: 77 }, { name: "System design", done: 0, total: 77 }],
    week: [{ date: "2026-12-01", weekday: "Tue", off: false, done: 1, total: 3, today: true }, { date: "2026-12-06", weekday: "Sun", off: true, done: 0, total: 0, today: false }],
    upcoming: [{ date: "2026-12-02", weekday: "Wed", focus: "Array basics | TCP vs UDP" }],
    plans: [{ name: "study_plan", title: "90-day study plan", active: true }, { name: "gate", title: "GATE preparation", active: false }],
    topics: [{ id: 1, name: "Chess", minutes: 30 }],
    today_date: "2026-12-01", viewing: false,
    timeline: [{ date: "2026-11-30", weekday: "Mon", number: 0, focus: "Warm-up", done: 1, total: 2, status: "partial" },
      { date: "2026-12-01", weekday: "Tue", number: 1, focus: "Array basics", done: 1, total: 3, status: "today" }],
    behind: [{ date: "2026-11-30", weekday: "Mon", index: 1, time: "10:00-11:00", track: "DSA", task: "Warm-up arrays" }],
    focus: { phase: "idle", remaining: 0, minutes_today: 0 } },
  "study?date=2026-11-30": { loaded: true, plan: "90-day study plan", mode: "viewing", viewing: true, today_date: "2026-12-01", total_days: 90,
    day: { date: "2026-11-30", weekday: "Monday", number: 0, week: 1, off: false, focus: "Warm-up", done: 1, total: 2 },
    tasks: [{ index: 0, time: "09:00-10:00", track: "DSA", task: "Warm-up", done: true, state: "done", minutes: 60 },
      { index: 1, time: "10:00-11:00", track: "DSA", task: "Warm-up arrays", done: false, state: "missed", minutes: 60 }],
    next: null, progress: { done: 1, total: 385, percent: 0 }, tracks: [], week: [], upcoming: [], plans: [], topics: [],
    timeline: [], behind: [], focus: { phase: "idle", remaining: 0, minutes_today: 0 } },
  system: { processes: [{ name: "llama-server.exe", pid: 1, memory: 4 * 1024 ** 3 }], history: [], junk: "Junk: 12 files, 70 MB",
    defender: "Defender: all good", updates: "" },
  day: { date: "2026-11-30T17:00", reminders: [{ id: 1, text: "call the bank", at: "2026-11-30T17:26", repeat: "daily" }],
    todos: [{ id: 2, text: "finish the report", due: null }], notes: [{ id: 1, text: "tea shop idea", ts: "2026-11-30 10:00:00" }],
    focus: { phase: "work", remaining: 1493, block: 1, cycles: 4, minutes_today: 12 },
    expenses: { week: 600, month: 2100, categories: [{ name: "food", amount: 750 }, { name: "travel", amount: 150 }], latest: [] },
    prep: [{ goal: { id: 1, name: "GATE" }, topics: 5, done: 1, percent: 20, days_left: 105, week_minutes: 90, suggest: ["RAG"] }], streak: 3 },
  dev: { projects: [{ name: "VEDA", path: "D:\\VEDA", active: true, stack: "Python" }, { name: "other", path: "D:\\o", active: false, stack: "Node" }],
    active: { name: "VEDA", path: "D:\\VEDA", notes: ["uses SQLite"], git: { branch: "main", changes: 3, ahead: 1, behind: 0 },
      commits: ["abc Phase 8"], checkpoints: [{ ref: "r", label: "before refactor", when: "2026-11-30 10:00" }], last_test: "899 passed" },
    models: [{ name: "qwen2.5:7b", size: 4.4e9, role: "brain" }], brain: "qwen2.5:7b", chat: "qwen2.5:3b" },
  files: { reports: [{ name: "research-x.md", title: "Research: EV scooters", kind: "research", path: "D:\\r", when: "2026-11-30T12:00", kb: 4 },
    { name: "weekly-1.md", title: "VEDA weekly report", kind: "weekly", path: "D:\\w", when: "2026-11-30T18:00", kb: 1 }],
    index: { files: 120, chunks: 900, running: true, done: 5, total: 10, last_indexed: null },
    research: { running: true, topic: "solar panels", stage: "reading pages", sources: 6 } },
  activity: { conversation: [{ id: 5, ts: "2026-11-30 18:40", you: "use a female voice", veda: "Okay, this is Jenny, a British woman." }],
    recent: [{ id: 1, ts: "2026-11-30 10:00", tool: "trash", label: "junk cleanup", status: "applied" },
    { id: 2, ts: "2026-11-30 11:00", tool: "task", label: "commit", status: "undone" }], pending: [] },
  control: { persona: "buddy", muted: false, voice: "idle", telegram: "The Telegram bot is running for your chat.",
    modes: [{ name: "study", active: false, does: ["start a 25-minute focus timer"] }, { name: "night", active: true, does: ["mute my microphone"] }],
    routines: [{ name: "morning_briefing", label: "Morning briefing", enabled: true, time: "08:00", day: "", last: "2026-11-30" },
      { name: "weekly_report", label: "Weekly report", enabled: false, time: "18:00", day: "sun", last: "" }],
    plugins: [{ name: "roll_dice", plugin: "dice.py" }], code_mode: true, stream_speech: true, macros: ["morning setup"] },
};

const load = vi.fn((name) => Promise.resolve(PANELS[name]));
const none = () => Promise.resolve([]);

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

function hud(extra = {}) {
  const live = fakeConnect();
  const post = extra.post || vi.fn(() => Promise.resolve({ session_id: "s", text: "ok" }));
  render(<Hud connect={live.connect} post={post} load={load} loadPending={extra.loadPending || none} />);
  return { live, post };
}

describe("shell: navigation, keys and look", () => {
  it("shows eight screens, starts on Home, and the nav and number keys switch between them", async () => {
    hud();
    expect(SCREENS.map(([id]) => id)).toEqual(["home", "study", "system", "day", "dev", "files", "activity", "control"]);
    expect(await screen.findByTestId("screen-home")).toBeTruthy();
    expect(screen.getByTestId("nav-home").getAttribute("aria-current")).toBe("page");
    fireEvent.click(screen.getByTestId("nav-system"));
    expect(await screen.findByTestId("screen-system")).toBeTruthy();
    fireEvent.keyDown(window, { key: "4" });
    expect(await screen.findByTestId("screen-day")).toBeTruthy();
    fireEvent.keyDown(window, { key: "8" });
    expect(await screen.findByTestId("screen-control")).toBeTruthy();
    fireEvent.click(screen.getByTestId("nav-dev"));
    expect(await screen.findByTestId("screen-dev")).toBeTruthy();
    expect(screen.queryByLabelText("message")).toBeNull();  // there is no chat box any more
  });

  it("opens the screen named in the URL (#/files)", async () => {
    window.location.hash = "#/files";
    hud();
    expect(await screen.findByTestId("screen-files")).toBeTruthy();
  });

  it("switches screens by itself when VEDA says so (\"show me the system screen\")", async () => {
    const { live } = hud();
    await screen.findByTestId("screen-home");
    live.send({ type: "navigate", screen: "day" });
    expect(await screen.findByTestId("screen-day")).toBeTruthy();
    live.send({ type: "navigate", screen: "dev" });
    expect(await screen.findByTestId("screen-dev")).toBeTruthy();
  });

  it("remembers the accent colour; there is no green and no light theme", () => {
    hud();
    expect(document.documentElement.dataset.accent).toBe("arc");
    fireEvent.click(screen.getByLabelText("Stark gold"));
    expect(document.documentElement.dataset.accent).toBe("stark");
    expect(localStorage.getItem("veda-accent")).toBe("stark");
    fireEvent.click(screen.getByLabelText("Violet"));
    expect(document.documentElement.dataset.accent).toBe("violet");
    expect(screen.queryByLabelText("toggle theme")).toBeNull();
  });
});

describe("header: voice meter, heard text, mute", () => {
  it("shows the voice state with the equalizer instead of an orb, and what was heard", () => {
    vi.useFakeTimers();
    const { live } = hud();
    expect(screen.getByText("Connecting to VEDA...")).toBeTruthy();
    live.status(true);
    live.send({ type: "voice_state", state: "idle" });
    expect(screen.getByTestId("voice-chip").textContent).toContain("Hey Veda");
    expect(screen.getByTestId("voice-chip").querySelector(".eq").dataset.state).toBe("idle");
    live.send({ type: "voice_state", state: "listening" });
    expect(screen.getByTestId("voice-chip").dataset.state).toBe("listening");
    live.send({ type: "voice_state", state: "speaking" });
    expect(screen.getByTestId("voice-chip").textContent).toContain("Speaking");
    live.send({ type: "heard", text: "What is this system?", woke: false });
    expect(screen.getByTestId("heard").textContent).toBe('Heard "What is this system?" - say "Hey Veda" first');
    live.send({ type: "heard", text: "Hey Veda, clean junk", woke: true });
    expect(screen.getByTestId("heard").textContent).toBe('Heard: "Hey Veda, clean junk"');
    act(() => { vi.advanceTimersByTime(8100); });
    expect(screen.queryByTestId("heard")).toBeNull();
    live.send(METRICS);
    live.status(false);
    expect(screen.getByText("Backend offline - retrying...")).toBeTruthy();
  });

  it("works in the real app, where no post function is passed in (fetch with the CSRF header)", () => {
    const live = fakeConnect();
    const fetchMock = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ muted: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    render(<Hud connect={live.connect} load={load} loadPending={none} />);
    live.send({ type: "voice_state", state: "idle" });
    fireEvent.click(screen.getByTestId("mute"));
    const [, init] = fetchMock.mock.calls.find(([u]) => u === "/voice/mute");
    expect(init.method).toBe("POST");
    expect(init.headers["X-VEDA"]).toBe("1");
    expect(JSON.parse(init.body)).toEqual({ muted: true });
    vi.unstubAllGlobals();
  });

  it("hides mute while voice is off, toggles the mic and follows mute events", () => {
    const { live, post } = hud();
    expect(screen.queryByTestId("mute")).toBeNull();
    live.send({ type: "voice_state", state: "idle" });
    expect(screen.getByTestId("mute").textContent).toBe("Mute");
    fireEvent.click(screen.getByTestId("mute"));
    expect(post).toHaveBeenCalledWith("/voice/mute", { muted: true });
    live.send({ type: "mute", muted: true });
    expect(screen.getByTestId("voice-chip").textContent).toContain("Muted");
    expect(screen.getByTestId("mute").textContent).toBe("Unmute");
    fireEvent.click(screen.getByTestId("mute"));
    expect(post).toHaveBeenLastCalledWith("/voice/mute", { muted: false });
  });

  it("shows reminders, focus and VEDA notices as a banner, with snooze and dismiss", () => {
    const { live, post } = hud();
    expect(screen.queryByTestId("notice")).toBeNull();
    live.send({ type: "reminder", text: "call the bank", id: 7 });
    expect(screen.getByTestId("notice").textContent).toContain("call the bank");
    fireEvent.click(screen.getByText("Snooze 10 min"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "snooze for 10 minutes" }));
    expect(screen.queryByTestId("notice")).toBeNull();
    live.send({ type: "focus", text: "Break over." });
    expect(screen.getByTestId("notice").textContent).toContain("Focus");
    expect(screen.queryByText("Snooze 10 min")).toBeNull();
    fireEvent.click(screen.getByText("Dismiss"));
    live.send({ type: "notice", text: "The model finished downloading." });
    expect(screen.getByTestId("notice").textContent).toContain("VEDA");
  });
});

describe("Home and System (S1)", () => {
  it("shows live vitals, health score, alerts and the briefing; updates as metrics arrive", async () => {
    const { live } = hud();
    live.status(true);
    live.send(METRICS);
    expect(screen.getByLabelText("CPU 23 percent")).toBeTruthy();
    expect(screen.getByLabelText("RAM 61 percent")).toBeTruthy();
    expect(screen.getByLabelText("Disk C: 98 percent")).toBeTruthy();
    expect(screen.getByTestId("score").textContent).toContain("75");
    expect(screen.getByText("C: is 98% full")).toBeTruthy();
    expect(await screen.findByText("Good evening, Akash.")).toBeTruthy();
    expect(screen.getByText("call the bank")).toBeTruthy();
    expect(screen.getByText("buy milk", { exact: false })).toBeTruthy();
    expect(screen.getByText("25:00", { exact: false })).toBeTruthy();  // the focus timer
    expect(screen.getByTestId("clock").textContent).toMatch(/\d\d:\d\d/);
    live.send({ ...METRICS, cpu: 80 });
    expect(screen.getByLabelText("CPU 80 percent")).toBeTruthy();
  });

  it("the system screen has gauges, graphs, temperatures, programs and housekeeping", async () => {
    const { live } = hud();
    live.send(METRICS);
    live.send({ ...METRICS, cpu: 40 });
    live.send({ ...METRICS, cpu: 60 });
    fireEvent.click(screen.getByTestId("nav-system"));
    expect(await screen.findByText("llama-server.exe")).toBeTruthy();
    expect(screen.getByTestId("spark-cpu").querySelectorAll("polyline").length).toBe(2);
    expect(screen.getByText("71°C")).toBeTruthy();
    expect(screen.getByText(/Junk: 12 files/)).toBeTruthy();
    expect(screen.getByText("Defender: all good")).toBeTruthy();
    expect(screen.getByText("4.0 GB")).toBeTruthy();
  });

  it("shows a friendly line while data loads or when it cannot be fetched", async () => {
    const live = fakeConnect();
    const failing = vi.fn(() => Promise.reject(new Error("down")));
    render(<Hud connect={live.connect} post={vi.fn()} load={failing} loadPending={none} />);
    expect((await screen.findAllByText("Data unavailable. Retrying...")).length).toBeGreaterThan(0);
  });
});

describe("the other screens", () => {
  const open = async (id, testId) => {
    const ctl = hud();
    fireEvent.click(screen.getByTestId(`nav-${id}`));
    expect(await screen.findByTestId(testId)).toBeTruthy();
    return ctl;
  };

  it("Study: today's schedule, the current slot, tick-offs and the Start button", async () => {
    const { post } = await open("study", "screen-study");
    expect(await screen.findByText("Theory: Client-server, IP, DNS")).toBeTruthy();
    expect(screen.getByTestId("study-focus").textContent).toContain("Array basics");
    expect(within(screen.getByTestId("study-tasks")).getByText("Now")).toBeTruthy();
    fireEvent.click(screen.getByTestId("tick-1"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/task", { date: "2026-12-01", index: 1, done: true }));
    fireEvent.click(screen.getByTestId("study-start"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/start"));
    expect(screen.getByTestId("study-week").textContent).toContain("off");
  });

  it("Study: look back at an earlier day, tick what you finished, mark a whole day done", async () => {
    const { post } = await open("study", "screen-study");
    expect(await screen.findByTestId("study-behind")).toBeTruthy();
    expect(screen.getByTestId("day-2026-11-30").getAttribute("data-status")).toBe("partial");
    fireEvent.click(screen.getByTestId("behind-2026-11-30-1"));  // catch-up tick without opening the day
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/task", { date: "2026-11-30", index: 1, done: true }));
    fireEvent.click(screen.getByTestId("day-2026-11-30"));  // open the earlier day
    expect((await screen.findByTestId("study-viewing")).textContent).toContain("2026-11-30");
    expect(within(screen.getByTestId("study-tasks")).getByText("Missed")).toBeTruthy();
    fireEvent.click(screen.getByTestId("day-complete"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/day", { date: "2026-11-30", done: true }));
    fireEvent.click(screen.getByTestId("study-back"));
    expect(await screen.findByTestId("study-start")).toBeTruthy();
  });

  it("Study: add and remove your own topics and switch plans", async () => {
    const { post } = await open("study", "screen-study");
    expect(await screen.findByText("Chess")).toBeTruthy();
    fireEvent.change(screen.getByTestId("topic-name"), { target: { value: "Spanish" } });
    fireEvent.click(screen.getByTestId("topic-add"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/topic", { name: "Spanish", minutes: 30 }));
    fireEvent.click(screen.getByTestId("topic-remove-1"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/topic/remove", { id: 1 }));
    fireEvent.click(screen.getByTestId("plan-gate"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/plan", { name: "gate" }));
  });

  it("Study: says so when there is no plan file", async () => {
    const plan = PANELS.study;
    PANELS.study = { loaded: false, file: "D:\VEDA\study_plan.json" };
    try {
      await open("study", "screen-study");
      expect(await screen.findByText(/No study plan found/)).toBeTruthy();
    } finally { PANELS.study = plan; }
  });

  it("My day: reminders, to-do, notes, money, preparation and the focus timer", async () => {
    await open("day", "screen-day");
    expect(await screen.findByText("tea shop idea")).toBeTruthy();
    expect(within(screen.getByTestId("reminders")).getByText("call the bank")).toBeTruthy();
    expect(within(screen.getByTestId("todos")).getByText(/finish the report/)).toBeTruthy();
    expect(screen.getByTestId("focus-time").textContent).toBe("24:53");
    expect(screen.getByTestId("spent-week").textContent).toContain("600");
    expect(within(screen.getByTestId("prep")).getByText("GATE")).toBeTruthy();
    expect(screen.getByText(/1 of 5 topics - 105 days left/)).toBeTruthy();
    expect(screen.getByText("3-day streak")).toBeTruthy();
  });

  it("Dev: projects, git state, commits, checkpoints, models and quick actions", async () => {
    const { post } = await open("dev", "screen-dev");
    expect(await screen.findByText("main")).toBeTruthy();
    expect(screen.getByText(/abc Phase 8/)).toBeTruthy();
    expect(screen.getByText("before refactor")).toBeTruthy();
    expect(within(screen.getByTestId("models")).getByText(/qwen2.5:7b/)).toBeTruthy();
    fireEvent.click(screen.getByText("Run tests"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "run the tests" }));
    fireEvent.click(screen.getByText("other"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "switch to project other" }));
  });

  it("Files: reports with their kind, the index and a running research job", async () => {
    const { post } = await open("files", "screen-files");
    expect(await screen.findByText("Research: EV scooters")).toBeTruthy();
    expect(within(screen.getByTestId("reports")).getByText("weekly")).toBeTruthy();
    expect(screen.getByTestId("research-running").textContent).toContain("solar panels");
    expect(screen.getByText("5 of 10 files")).toBeTruthy();
    fireEvent.click(screen.getByText("Update index"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "index my files" }));
  });

  it("Activity: what VEDA did, and an undo button", async () => {
    const post = vi.fn(async (path) => (path === "/undo" ? { ok: true, message: "Restored 900 files." } : {}));
    hud({ post });
    fireEvent.click(screen.getByTestId("nav-activity"));
    expect(await screen.findByText("junk cleanup")).toBeTruthy();
    expect(within(screen.getByTestId("conversation")).getByText("use a female voice")).toBeTruthy();
    expect(within(screen.getByTestId("history")).getByText("undone")).toBeTruthy();
    fireEvent.click(screen.getByText("Undo last action"));
    expect(await screen.findByText("Restored 900 files.")).toBeTruthy();
  });

  it("Control: personality, modes, routines, colour and mute are all one click away", async () => {
    const { post, live } = await open("control", "screen-control");
    expect(await screen.findByText("Morning briefing")).toBeTruthy();
    expect(screen.getByText(/The Telegram bot is running/)).toBeTruthy();
    fireEvent.click(screen.getByText("Jarvis"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "be formal" }));
    fireEvent.click(screen.getByText("Friend"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "talk to me like a friend" }));
    fireEvent.click(within(screen.getByTestId("modes")).getByText("Start"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "switch to study mode" }));
    fireEvent.click(within(screen.getByTestId("modes")).getByText("Active"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "exit mode" }));
    fireEvent.click(within(screen.getByTestId("routines")).getByText("Off"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "turn on the weekly report" }));
    fireEvent.click(within(screen.getByTestId("routines")).getByText("On"));
    expect(post).toHaveBeenCalledWith("/chat", expect.objectContaining({ message: "turn off the morning briefing" }));
    fireEvent.click(within(screen.getByTestId("accents")).getByText("Violet"));
    expect(document.documentElement.dataset.accent).toBe("violet");
    live.send({ type: "mute", muted: true });
    fireEvent.click(screen.getByTestId("control-mute"));
    expect(post).toHaveBeenCalledWith("/voice/mute", { muted: false });
  });
});

describe("approvals and answers (no chat box)", () => {
  it("an alert button asks, the approval card shows the dry run on any screen, and Approve applies it", async () => {
    let pending = [];
    const loadPending = vi.fn(() => Promise.resolve(pending));
    const post = vi.fn(async (path) => {
      if (path === "/alerts/action") {
        pending = [{ id: 7, status: "proposed", summary: "Dry run: 2 files, 1.5 GB -> Recycle Bin." }];
        return { session_id: "s1", text: "Dry run: 2 files, 1.5 GB -> Recycle Bin.", proposal: pending[0] };
      }
      if (path === "/proposals/7/approve") { pending = []; return { session_id: "s1", text: "Moved 2 files (1.5 GB) to the Recycle Bin." }; }
      throw new Error(path);
    });
    const { live } = hud({ post, loadPending });
    live.send(METRICS);
    fireEvent.click(await screen.findByText("Clean junk"));
    expect(post).toHaveBeenCalledWith("/alerts/action", { command: "clean junk", session_id: null });
    fireEvent.click(screen.getByTestId("nav-system"));  // the card follows you to other screens
    expect((await screen.findByTestId("approval-text")).textContent).toContain("Dry run: 2 files");
    fireEvent.click(screen.getByTestId("approve"));
    expect(await screen.findByText("Moved 2 files (1.5 GB) to the Recycle Bin.")).toBeTruthy();
    expect(post).toHaveBeenCalledWith("/proposals/7/approve", { second_confirm: false });
  });

  it("asks for a second confirmation, rejects, and reports a lost connection", async () => {
    let pending = [{ id: 3, status: "proposed", summary: "Dry run: 900 files" }];
    const loadPending = () => Promise.resolve(pending);
    const post = vi.fn(async (path, body) => {
      if (path === "/proposals/3/approve" && !body.second_confirm) return { text: "Large job: confirm again.", needs_second_confirm: true };
      if (path === "/proposals/3/approve") { pending = []; return { text: "Moved 900 files" }; }
      if (path === "/proposals/4/reject") { pending = []; return { message: "Cancelled. Nothing was changed." }; }
      throw new Error("down");
    });
    render(<Approvals post={post} load={loadPending} refreshMs={50} />);
    fireEvent.click(await screen.findByTestId("approve"));
    expect(await screen.findByText("Confirm again")).toBeTruthy();
    fireEvent.click(screen.getByTestId("approve"));
    expect(await screen.findByText("Moved 900 files")).toBeTruthy();
    pending = [{ id: 4, status: "proposed", summary: "Dry run: x" }];
    fireEvent.click(await screen.findByTestId("reject"));
    expect(await screen.findByText("Cancelled. Nothing was changed.")).toBeTruthy();
    pending = [{ id: 5, status: "proposed", summary: "Dry run: y" }];
    fireEvent.click(await screen.findByTestId("approve"));
    expect(await screen.findByText("Can't reach VEDA.")).toBeTruthy();
  });

  it("shows nothing when nothing needs approval", () => {
    render(<Approvals post={vi.fn()} load={none} />);
    expect(screen.queryByTestId("approval")).toBeNull();
  });

  it("the hidden command bar opens with / or Ctrl+K, sends the command and shows the answer, Esc closes", async () => {
    const post = vi.fn(async () => ({ session_id: "s", text: "Showing the system screen." }));
    hud({ post });
    expect(screen.queryByTestId("command-bar")).toBeNull();
    fireEvent.keyDown(window, { key: "/" });
    const input = within(screen.getByTestId("command-bar")).getByLabelText("Type a command");
    fireEvent.change(input, { target: { value: "show me the system screen" } });
    fireEvent.submit(input.closest("form"));
    expect(post).toHaveBeenCalledWith("/chat", { message: "show me the system screen", session_id: null });
    expect(await screen.findByText("Showing the system screen.")).toBeTruthy();
    expect(screen.queryByTestId("command-bar")).toBeNull();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByTestId("command-bar")).toBeTruthy();
    fireEvent.keyDown(screen.getByLabelText("Type a command"), { key: "Escape" });
    expect(screen.queryByTestId("command-bar")).toBeNull();
    fireEvent.click(screen.getByTestId("open-command"));
    expect(screen.getByTestId("command-bar")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("reply")).toBeNull();  // Esc also clears the answer card
  });

  it("shows a voice turn as a short-lived answer card, not a chat history", () => {
    const { live } = hud();
    live.send({ type: "voice_turn", heard: "how is my computer", language: "en", reply: "CPU 12%", proposal: null });
    const card = screen.getByTestId("reply");
    expect(card.textContent).toContain("how is my computer");
    expect(card.textContent).toContain("CPU 12%");
    live.send({ type: "voice_turn", heard: "and the disk", language: "en", reply: "Disk 40%", proposal: null });
    expect(screen.getAllByTestId("reply").length).toBe(1);  // the newest answer replaces the old one
    fireEvent.click(screen.getByLabelText("close"));
    expect(screen.queryByTestId("reply")).toBeNull();
  });

  it("reports a lost connection when a typed command fails", async () => {
    const post = vi.fn(() => Promise.reject(new Error("down")));
    hud({ post });
    fireEvent.click(screen.getByTestId("open-command"));
    const input = screen.getByLabelText("Type a command");
    fireEvent.change(input, { target: { value: "boom" } });
    fireEvent.submit(input.closest("form"));
    expect(await screen.findByText(/Can't reach VEDA/)).toBeTruthy();
  });
});

describe("kit", () => {
  it("bars clamp, graphs need two points, the equalizer follows the state", () => {
    render(<Bar label="CPU" value={150} testId="b" />);
    expect(screen.getByLabelText("CPU 100 percent")).toBeTruthy();
    expect(screen.getByTestId("b").querySelectorAll(".seg i.on").length).toBe(40);
    cleanup();
    render(<Bar label="RAM" value={undefined} />);
    expect(screen.getByLabelText("RAM 0 percent")).toBeTruthy();
    cleanup();
    render(<Spark values={[1]} />);
    expect(screen.getByText("collecting...")).toBeTruthy();
    cleanup();
    const { container } = render(<Spark values={[10, 50, 90]} label="g" />);
    expect(container.querySelectorAll("polyline").length).toBe(2);
    cleanup();
    const eq = render(<Equalizer state="thinking" />);
    expect(eq.container.querySelector(".eq").dataset.state).toBe("thinking");
    expect(eq.container.querySelectorAll("i").length).toBe(18);
  });

  it("uses no circles anywhere in the markup", () => {
    const { container } = render(<Hud connect={fakeConnect().connect} post={vi.fn()} load={load} loadPending={none} />);
    expect(container.innerHTML).not.toMatch(/rounded-full|<circle/);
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
    expect(screen.getByText("Initializing...")).toBeTruthy();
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

describe("the floating companion (S3)", () => {
  const WEATHER = { type: "voice_turn", heard: "what is the weather in Hyderabad", reply: "It is 29 degrees and sunny in Hyderabad.",
    intent: "weather", data: { city: "Hyderabad", temp_c: 29, feels_c: 31, desc: "sunny", humidity: 60, wind_kmph: 11, hi_c: 33, lo_c: 22, rain_chance: 10 } };
  const click = (el) => { fireEvent.mouseDown(el, { screenX: 1, screenY: 1, button: 0 }); fireEvent.mouseUp(window); };

  it("is one round robot orb that follows the voice state, offline, muted", () => {
    const live = fakeConnect();
    render(<Orb connect={live.connect} />);
    const orb = screen.getByTestId("orb");
    expect(orb.dataset.state).toBe("offline");
    expect(document.body.classList.contains("orb-mode")).toBe(true);
    live.status(true);
    live.send({ type: "voice_state", state: "speaking" });
    expect(orb.dataset.state).toBe("speaking");
    expect(orb.querySelector(".robo").dataset.state).toBe("speaking");
    live.send({ type: "mute", muted: true });
    expect(orb.dataset.state).toBe("muted");
    expect(screen.getByTestId("sleeping")).toBeTruthy(); // muted = asleep (z z z), not a red slash
    expect(orb.querySelector(".robo-slash")).toBeNull();
    live.send({ type: "mute", muted: false });
    expect(screen.queryByTestId("sleeping")).toBeNull();
    expect(screen.queryByTestId("cmp-panel")).toBeNull(); // nothing else on screen until you talk
  });

  it("opens by itself when it hears you, writes the answer and shows a card that fits it", async () => {
    const live = fakeConnect();
    render(<Orb connect={live.connect} />);
    live.status(true);
    live.send({ type: "voice_state", state: "listening" });
    expect(await screen.findByTestId("cmp-panel")).toBeTruthy();
    live.send({ ...WEATHER });
    expect(screen.getByTestId("cmp-heard").textContent).toContain("weather in Hyderabad");
    await waitFor(() => expect(screen.getByTestId("cmp-reply").dataset.done).toBe("true"), { timeout: 3000 });
    expect(screen.getByTestId("cmp-reply").textContent).toBe("It is 29 degrees and sunny in Hyderabad.");
    expect(within(screen.getByTestId("card-weather")).getByText("Hyderabad")).toBeTruthy();
    expect(screen.getByTestId("chips").textContent).toContain("Weather tomorrow");
  });

  it("typed messages go to /chat and the answer brings its own cards, links open in the browser", async () => {
    const live = fakeConnect();
    const post = vi.fn(async () => ({ session_id: "s1", text: "Top web results", intent: "web_search",
      data: { results: [{ title: "Piano music", url: "https://www.youtube.com/watch?v=1", snippet: "" }] } }));
    const open = vi.fn();
    window.veda = { openLink: open };
    try {
      render(<Orb connect={live.connect} post={post} />);
      live.status(true);
      click(screen.getByTestId("orb"));
      fireEvent.change(await screen.findByTestId("cmp-input"), { target: { value: "search the web for piano" } });
      fireEvent.submit(screen.getByTestId("cmp-input"));
      await waitFor(() => expect(post).toHaveBeenCalledWith("/chat", { message: "search the web for piano", session_id: null }));
      const card = await screen.findByTestId("card-results");
      fireEvent.click(within(card).getByText("Open"));
      expect(open).toHaveBeenCalledWith("https://www.youtube.com/watch?v=1");
    } finally { delete window.veda; }
  });

  it("an approval shows approve and reject buttons in the panel", async () => {
    const live = fakeConnect();
    const post = vi.fn(async () => ({ text: "Moved 3 files to the Recycle Bin." }));
    render(<Orb connect={live.connect} post={post} />);
    live.status(true);
    live.send({ type: "voice_turn", heard: "clean junk", reply: "Dry run: 3 files", intent: "clean_junk", data: null,
      proposal: { id: 7, summary: "Move 3 junk files to the Recycle Bin" } });
    fireEvent.click(await screen.findByTestId("approve"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/proposals/7/approve", { second_confirm: false }));
    expect(await screen.findByText("Moved 3 files to the Recycle Bin.")).toBeTruthy();
  });

  it("tells the window how big the panel is and asks to be moved when you drag the orb", async () => {
    const live = fakeConnect();
    const layout = vi.fn();
    const moveBy = vi.fn();
    window.veda = { layout, moveBy };
    try {
      render(<Orb connect={live.connect} />);
      live.status(true);
      const orb = screen.getByTestId("orb");
      fireEvent.mouseDown(orb, { screenX: 100, screenY: 100, button: 0 });
      fireEvent.mouseMove(window, { screenX: 130, screenY: 90 });
      fireEvent.mouseUp(window);
      expect(moveBy).toHaveBeenCalledWith(30, -10);
      expect(screen.queryByTestId("cmp-panel")).toBeNull(); // a drag is not a click
      click(orb);
      expect(await screen.findByTestId("cmp-panel")).toBeTruthy();
      expect(layout).toHaveBeenCalledWith(true, expect.any(Number));
    } finally { delete window.veda; }
  });

  it("the study card ticks a task and starts a session", async () => {
    const live = fakeConnect();
    const post = vi.fn(async () => ({}));
    const loadStudy = vi.fn(async () => PANELS.study);
    render(<Orb connect={live.connect} post={post} load={loadStudy} />);
    live.status(true);
    live.send({ type: "voice_turn", heard: "what is my study plan", reply: "Day 1 of 90", intent: "study_today", data: null });
    const card = await screen.findByTestId("card-study");
    fireEvent.click(within(card).getAllByRole("button", { name: /Tick/ })[0]);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/task", { date: "2026-12-01", index: 1, done: true }));
    fireEvent.click(within(card).getByText("Start studying"));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/study/start"));
  });

  it("has two looks, a robot face and an aurora sphere, and remembers the one you pick", () => {
    const live = fakeConnect();
    render(<Orb connect={live.connect} />);
    live.status(true);
    expect(screen.getByTestId("orb").querySelector(".robo").dataset.look).toBe("robot");
    expect(screen.getByTestId("orb").querySelector(".robot-eye")).toBeTruthy();
    fireEvent.mouseDown(screen.getByTestId("orb"), { screenX: 1, screenY: 1, button: 0 });
    fireEvent.mouseUp(window);
    fireEvent.click(screen.getByTestId("cmp-look"));
    expect(screen.getByTestId("orb").querySelector(".robo").dataset.look).toBe("aurora");
    expect(screen.getByTestId("orb").querySelector(".aurora")).toBeTruthy();
    expect(localStorage.getItem("veda-look")).toBe("aurora");
  });

  it("closes itself after a quiet while and with Escape", () => {
    vi.useFakeTimers();
    const live = fakeConnect();
    render(<Orb connect={live.connect} />);
    live.status(true);
    live.send({ type: "voice_state", state: "idle" });
    click(screen.getByTestId("orb"));
    expect(screen.getByTestId("cmp-panel")).toBeTruthy();
    act(() => { vi.advanceTimersByTime(23000); });
    expect(screen.queryByTestId("cmp-panel")).toBeNull();
    click(screen.getByTestId("orb"));
    expect(screen.getByTestId("cmp-panel")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("cmp-panel")).toBeNull();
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
