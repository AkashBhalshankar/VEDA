// covers: F4, P1
import { describe, expect, it } from "vitest";
import path from "node:path";
import lib from "../../electron/lib.cjs";

const { isAllowedUrl, isOpenableLink, orbPosition, clampOrb, companionLayout, backendCommand, ORIGIN, WIDGET_SIZE, ORB_SIZE } = lib;

describe("electron shell helpers", () => {
  it("only allows the local VEDA backend", () => {
    expect(ORIGIN).toBe("http://127.0.0.1:8765");
    expect(isAllowedUrl("http://127.0.0.1:8765/hud/#/boot")).toBe(true);
    expect(isAllowedUrl("http://localhost:8765/hud/")).toBe(false);
    expect(isAllowedUrl("https://evil.example/")).toBe(false);
    expect(isAllowedUrl("http://127.0.0.1:9999/")).toBe(false);
    expect(isAllowedUrl("not a url")).toBe(false);
  });

  it("puts the round orb in the bottom-right corner of the work area", () => {
    expect(WIDGET_SIZE).toEqual({ width: ORB_SIZE, height: ORB_SIZE });
    expect(ORB_SIZE).toBe(104);
    expect(orbPosition({ x: 0, y: 0, width: 1920, height: 1040 }, 96, 24)).toEqual({ x: 1800, y: 920 });
    expect(orbPosition({ x: 1920, y: 0, width: 1280, height: 720 })).toEqual({ x: 3072, y: 592 });
    expect(orbPosition({ x: 0, y: 0, width: 1000, height: 800 }, { width: 200, height: 40 }, 10)).toEqual({ x: 790, y: 750 });
  });

  it("keeps the orb on screen and opens the panel toward the middle of the screen", () => {
    const wa = { x: 0, y: 0, width: 1920, height: 1040 };
    expect(clampOrb({ x: 5000, y: -50 }, wa)).toEqual({ x: 1816, y: 0 });
    const closed = companionLayout({ orb: { x: 1764, y: 884 }, open: false }, wa);
    expect(closed.bounds).toEqual({ x: 1764, y: 884, width: 104, height: 104 });
    const br = companionLayout({ orb: { x: 1764, y: 884 }, open: true, panelHeight: 300 }, wa);
    expect(br.anchor).toEqual({ x: "right", y: "bottom" });
    expect(br.bounds).toEqual({ x: 1438, y: 578, width: 430, height: 410 });
    expect(br.orbRect).toEqual({ x: 326, y: 306, width: 104, height: 104 }); // the orb has not moved on screen
    expect(br.panelRect).toEqual({ x: 0, y: 0, width: 430, height: 300 });
    const tl = companionLayout({ orb: { x: 50, y: 60 }, open: true, panelHeight: 300 }, wa);
    expect(tl.anchor).toEqual({ x: "left", y: "top" });
    expect(tl.bounds.x).toBe(50);
    expect(tl.panelRect.y).toBe(110); // the panel is below the orb
    expect(companionLayout({ orb: { x: 50, y: 60 }, open: true, panelHeight: 5000 }, wa).bounds.height).toBeLessThanOrEqual(1040);
  });

  it("opens only plain web links from cards", () => {
    expect(isOpenableLink("https://www.youtube.com/results?search_query=x")).toBe(true);
    expect(isOpenableLink("http://example.com")).toBe(true);
    expect(isOpenableLink("file:///C:/Windows/system32/cmd.exe")).toBe(false);
    expect(isOpenableLink("javascript:alert(1)")).toBe(false);
    expect(isOpenableLink("ms-settings:")).toBe(false);
  });

  it("finds the project Python, overridable by env vars", () => {
    const shellDir = path.join("D:", "VEDA", "ui", "electron");
    const def = backendCommand({}, shellDir);
    expect(def.home).toBe(path.resolve(shellDir, "..", ".."));
    expect(def.python).toBe(path.join(def.home, ".venv", "Scripts", "python.exe"));
    expect(def.args).toEqual(["-m", "veda", "serve", "--voice"]);
    const custom = backendCommand({ VEDA_HOME: "E:\\veda", VEDA_PYTHON: "py.exe" }, shellDir);
    expect(custom).toMatchObject({ home: "E:\\veda", python: "py.exe" });
  });
});
