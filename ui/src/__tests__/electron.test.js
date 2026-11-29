// covers: F4, P1
import { describe, expect, it } from "vitest";
import path from "node:path";
import lib from "../../electron/lib.cjs";

const { isAllowedUrl, orbPosition, backendCommand, ORIGIN } = lib;

describe("electron shell helpers", () => {
  it("only allows the local VEDA backend", () => {
    expect(ORIGIN).toBe("http://127.0.0.1:8765");
    expect(isAllowedUrl("http://127.0.0.1:8765/hud/#/boot")).toBe(true);
    expect(isAllowedUrl("http://localhost:8765/hud/")).toBe(false);
    expect(isAllowedUrl("https://evil.example/")).toBe(false);
    expect(isAllowedUrl("http://127.0.0.1:9999/")).toBe(false);
    expect(isAllowedUrl("not a url")).toBe(false);
  });

  it("puts the orb in the bottom-right corner of the work area", () => {
    expect(orbPosition({ x: 0, y: 0, width: 1920, height: 1040 }, 96, 24)).toEqual({ x: 1800, y: 920 });
    expect(orbPosition({ x: 1920, y: 0, width: 1280, height: 720 })).toEqual({ x: 3080, y: 600 });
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
