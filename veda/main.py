"""VEDA command line: doctor, chat, serve."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from veda import __version__
from veda.config import ConfigError, load_config
from veda.doctor import format_report, has_failures, run_doctor, safe_print, to_json
from veda.log import setup_logging

log = logging.getLogger("veda.main")


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser."""
    parser = argparse.ArgumentParser(prog="veda", description="VEDA - Voice-Enabled Desktop Assistant")
    parser.add_argument("--version", action="version", version=f"veda {__version__}")
    parser.add_argument("--config", help="path to veda.yaml (default: $VEDA_CONFIG or ./veda.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)
    doc = sub.add_parser("doctor", help="check Ollama, models, disk, mic, config and database")
    doc.add_argument("--json", action="store_true", help="print machine-readable JSON")
    doc.add_argument("--skip-llm", action="store_true", help="do not ask the model for a test reply (faster)")
    chat = sub.add_parser("chat", help="chat in the terminal")
    chat.add_argument("--once", metavar="TEXT", help="answer one message and exit")
    serve = sub.add_parser("serve", help="start the local web API, HUD and chat page")
    serve.add_argument("--voice", action="store_true", help="also run push-to-talk voice inside the server")
    voice = sub.add_parser("voice", help="talk to VEDA (hold the push-to-talk hotkey)")
    voice.add_argument("--file", help="run one turn from an audio file instead of the microphone")
    voice.add_argument("--no-speak", action="store_true", help="show replies without speaking them")
    voice.add_argument("--mic-test", action="store_true", help="record 5 seconds and show what VEDA hears")
    index = sub.add_parser("index", help="build or update the file search index (read-only)")
    index.add_argument("path", nargs="?", help="one folder to index (default: rag.roots in veda.yaml)")
    index.add_argument("--force", action="store_true", help="re-read every file, even unchanged ones")
    auto = sub.add_parser("autostart", help="start VEDA automatically when you log in to Windows")
    auto.add_argument("action", choices=["on", "off", "status"])
    vault = sub.add_parser("vault", help="encrypted password vault (typed passphrase; never spoken)")
    vault.add_argument("action", choices=["init", "add", "get", "list", "delete", "passwd"])
    vault.add_argument("name", nargs="?", help="entry name, e.g. github")
    find = sub.add_parser("find", help="search your files in plain words")
    find.add_argument("query", nargs="+", help="e.g. find the invoice from March")
    return parser


def run_mic_test(cfg: dict, pipeline=None, recorder=None, seconds: float = 5.0, clock=None) -> int:
    """Record a few seconds from the default mic and report level, detected speech and transcript."""
    import time

    from veda.voice.audio import Recorder

    clock = clock or time.monotonic
    if pipeline is None:
        from veda.voice.pipeline import VoicePipeline

        pipeline = VoicePipeline(cfg, make_assistant(cfg))
    recorder = recorder or Recorder()
    safe_print(f"Speak now for {seconds:.0f} seconds (e.g. 'how is my computer doing?')...")
    end = clock() + seconds
    audio = recorder.record(lambda: clock() < end, seconds + 1)
    speech, stats = pipeline.prepare(audio)
    safe_print(f"Recorded {stats['seconds']}s, level rms {stats['rms']}, peak {stats['peak']}, "
               f"boost x{stats['gain']}, speech found {stats['speech_seconds']}s")
    if stats["peak"] < 0.002:
        safe_print("Mic gives (almost) silence: check Windows Settings > Privacy > Microphone, and the input device.")
        return 1
    if stats["speech_seconds"] < 0.3:
        safe_print("No speech detected: speak closer/louder, or lower voice.vad_threshold in veda.yaml.")
        return 1
    heard = pipeline.stt.transcribe(speech)
    safe_print(f"Heard ({heard.language}, {'clear' if heard.confident else 'unclear'}): {heard.text}")
    return 0 if heard.confident else 1


def run_voice(cfg: dict, file: str | None, no_speak: bool, pipeline=None, loop_deps: dict | None = None) -> int:
    """Voice mode: one turn from a file, or the push-to-talk loop."""
    from veda.agent.assistant import Session
    from veda.voice.pipeline import VoicePipeline, format_turn, run_loop

    if no_speak:
        cfg["voice"]["speak"] = False
    pipeline = pipeline or VoicePipeline(cfg, make_assistant(cfg))
    session = Session(pending=pipeline.assistant.safety.latest_pending())
    if file:
        from veda.voice.audio import load_audio

        safe_print(format_turn(pipeline.process(load_audio(file), session)))
        if cfg["voice"].get("speak", True):
            pipeline.player.wait()
        return 0
    deps = loop_deps or {}
    if not deps and (cfg["voice"].get("wake") or {}).get("enabled"):
        import keyboard

        from veda.voice.wake import MicStream, run_wake_loop

        mic = MicStream()
        try:
            run_wake_loop(pipeline, session, mic, keyboard.is_pressed, cfg["hotkeys"]["push_to_talk"], safe_print)
        except KeyboardInterrupt:
            safe_print("bye")
        finally:
            mic.close()
        return 0
    if not deps:
        import keyboard

        from veda.voice.audio import Recorder

        deps = {"recorder": Recorder(), "is_pressed": keyboard.is_pressed, "read_typed": input}
    try:
        run_loop(pipeline, session, deps["recorder"], deps["is_pressed"], cfg["hotkeys"]["push_to_talk"],
                 safe_print, deps["read_typed"], **{k: v for k, v in deps.items() if k in ("should_stop", "sleep")})
    except KeyboardInterrupt:
        safe_print("bye")
    return 0


def make_assistant(cfg: dict):
    """Build the assistant (imported lazily so `doctor` stays fast)."""
    from veda.agent.assistant import Assistant
    from veda.persona import apply_saved

    apply_saved(cfg)  # a style chosen by voice ("talk like a friend") survives restarts
    return Assistant(cfg)


def run_index(cfg: dict, path: str | None = None, force: bool = False, rag=None, sleep=time.sleep,
              out=safe_print) -> int:
    """Build / update the file index in the foreground, printing progress."""

    from veda.rag.service import RagService

    rag = rag or RagService(cfg)
    roots = [Path(path)] if path else None
    if roots and not roots[0].is_dir():
        out(f"Not a folder: {path}")
        return 1
    out("Indexing " + ", ".join(str(r) for r in (roots or rag.indexer.roots())) + " (read-only; Ctrl+C to stop)...")
    rag.indexer.start(roots, force=force)
    last = -1
    try:
        while rag.indexer.status()["running"]:
            st = rag.indexer.status()
            if st["done"] != last and st["total"]:
                out(f"  {st['done']} of {st['total']}")
                last = st["done"]
            sleep(2)
    except KeyboardInterrupt:
        rag.indexer.stop()
        rag.indexer.wait(30)
    st = rag.indexer.status()
    out(f"Error: {st['error']}" if st["error"] else rag.indexer.last_text())
    return 1 if st["error"] else 0


def run_vault(cfg: dict, action: str, name: str | None = None, vault=None, ask=None, ask_secret=None, clipboard=None,
              sleep=time.sleep, out=safe_print, clear_after: float = 20.0) -> int:
    """`veda vault init|add|get|list|delete|passwd`. Passphrases and secrets are typed hidden, never echoed."""
    import getpass

    from veda.vault import Vault, VaultError

    vault = vault or Vault(Path(cfg["paths"]["data_dir"]) / "vault.dat")
    ask = ask or input
    ask_secret = ask_secret or getpass.getpass
    try:
        if action == "init":
            first = ask_secret("Choose a vault passphrase (8+ characters; if you forget it nothing can recover it): ")
            if first != ask_secret("Type it again: "):
                out("The two passphrases differ. Nothing was created.")
                return 1
            vault.create(first)
            out(f"Vault created: {vault.path}")
            return 0
        if not vault.exists():
            out("There is no vault yet. Create one with: python -m veda vault init")
            return 1
        vault.unlock(ask_secret("Vault passphrase: "))
        if action == "list":
            names = vault.names()
            out("\n".join(names) if names else "The vault is empty.")
        elif action == "add":
            entry = name or ask("Name (e.g. github): ").strip()
            existed = entry.lower() in (n.lower() for n in vault.names())
            if existed and ask(f"'{entry}' exists. Replace it? (y/N) ").strip().lower() != "y":
                out("Left unchanged.")
                return 0
            username = ask("Username (optional): ").strip()
            secret = ask_secret("Secret (hidden): ")
            vault.set(entry, secret, username, ask("Note (optional): ").strip())
            out(f"Saved '{entry}'.")
        elif action == "get":
            if not name:
                out("Which entry? python -m veda vault get <name>")
                return 1
            item = vault.get(name)
            if item["username"]:
                out(f"Username: {item['username']}")
            if item["note"]:
                out(f"Note: {item['note']}")
            clip = clipboard or _clipboard()
            if clip.set_text(item["secret"]):
                out(f"The secret is on your clipboard and will be cleared in {int(clear_after)} seconds.")
                sleep(clear_after)
                if clip.get_text() == item["secret"]:
                    clip.set_text("")
                    out("Clipboard cleared.")
            else:
                out("Could not use the clipboard; nothing was shown on screen.")
        elif action == "delete":
            if not name:
                out("Which entry? python -m veda vault delete <name>")
                return 1
            out(f"Deleted '{name}'." if vault.delete(name) else f"No entry called '{name}'.")
        elif action == "passwd":
            new = ask_secret("New passphrase: ")
            if new != ask_secret("Type it again: "):
                out("The two passphrases differ. Nothing was changed.")
                return 1
            vault.change_passphrase(new)
            out("Passphrase changed.")
    except KeyError:
        out(f"No entry called '{name}'.")
        return 1
    except VaultError as exc:
        out(f"[FAIL] vault: {exc}")
        return 1
    return 0


def _clipboard():
    from veda.productivity.clip import WinClipboard

    return WinClipboard()


def run_autostart(action: str, root=None, folder=None, out=safe_print) -> int:
    """`veda autostart on|off|status`: a launcher in the Windows Startup folder."""

    from veda import autostart

    root = root or Path(__file__).resolve().parents[1]
    try:
        if action == "on":
            path = autostart.enable(root, folder)
            out(f"VEDA will start {autostart.DELAY_MS // 1000} seconds after you log in. ({path})")
        elif action == "off":
            out("Autostart turned off." if autostart.disable(folder) else "Autostart was not on.")
        else:
            on, path = autostart.status(folder)
            out(f"Autostart is {'ON' if on else 'off'} ({path}).")
    except OSError as exc:
        out(f"[FAIL] autostart: {exc}")
        return 1
    return 0


def run_chat(cfg: dict, once: str | None, assistant=None, read=input) -> int:
    """Terminal chat. In --once mode a pending proposal from an earlier run can be approved with 'yes'."""
    from veda.agent.assistant import Session

    assistant = assistant or make_assistant(cfg)
    session = Session(pending=assistant.safety.latest_pending())
    if once is not None:
        safe_print(assistant.handle(once, session).text)
        return 0
    safe_print("VEDA ready. Type 'help' for ideas, 'exit' to quit.")
    while True:
        try:
            text = read("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            safe_print("")
            return 0
        if text.lower() in ("exit", "quit", "bye"):
            return 0
        if text:
            safe_print("veda> " + assistant.handle(text, session).text)


def build_server(cfg: dict, voice: bool, assistant=None, voice_deps: dict | None = None):
    """Create the app (and the in-server voice service when asked). Returns (app, voice_service or None)."""
    from veda.api import create_app
    from veda.api.hub import Hub, VoiceService

    assistant = assistant or make_assistant(cfg)
    hub = Hub()
    service = speaker = None
    if voice:
        from veda.agent.assistant import Session
        from veda.voice.pipeline import VoicePipeline

        pipeline = VoicePipeline(cfg, assistant)
        speaker = pipeline.speaker
        service = VoiceService(hub, pipeline, Session(), cfg["hotkeys"]["push_to_talk"], **(voice_deps or {}))
    app = create_app(assistant, hub=hub, speaker=speaker)
    from veda.api.hub import Notifier
    from veda.productivity.scheduler import Scheduler

    prod = assistant.registry.prod
    box = {"speaker": speaker}

    def speak(text: str) -> None:  # the voice pipeline's speaker, or one created on first use
        if box["speaker"] is None:
            from veda.voice.audio import Player
            from veda.voice.tts import Speaker

            box["speaker"] = Speaker(cfg, Player())
        box["speaker"].speak(text, "en")

    notifier = Notifier(hub, cfg, prod, speak)
    app.state.scheduler = Scheduler(prod.reminders, prod.pomodoro, notifier)
    assistant.registry.dev.notify = lambda text: notifier("notice", text, {})  # e.g. "the model finished downloading"
    assistant.registry.web.notify = assistant.registry.dev.notify  # "your research report is ready"
    assistant.registry.ui_event = hub.publish
    auto = assistant.registry.auto
    auto.notify = assistant.registry.dev.notify  # "the Defender scan finished", "3 Windows updates waiting"
    auto.modes.set_muted = hub.set_muted  # night mode mutes the microphone
    auto.routines.deliver = notifier
    auto.routines.briefing_fn = app.state.hud.briefing
    if cfg["routines"]["morning_briefing"].get("news") and cfg["web"].get("enabled", True):
        from veda.web.search import WebSearch

        auto.routines.news_fn = lambda: [r.title for r in WebSearch(cfg).search("top news today", 5)]
    app.state.routines = auto.routines
    app.state.telegram = None
    if cfg["telegram"].get("enabled"):
        from veda.agent.assistant import Session
        from veda.auto.telegram import TelegramBot

        phone = Session()
        bot = TelegramBot(cfg, lambda text: assistant.handle(text, phone).text)
        auto.telegram = bot
        app.state.telegram = bot
        notifier.forward = bot.notify  # reminders and notices reach the phone too
    app.state.clipboard = None
    if cfg["clipboard"].get("enabled", True):
        from veda.productivity.clip import ClipboardMonitor

        try:
            app.state.clipboard = ClipboardMonitor(prod.clips, prod._backend())
        except Exception as exc:  # not Windows / no clipboard access: history just stays empty
            log.warning("clipboard history unavailable: %s", exc)
    return app, service


def run_serve(cfg: dict, voice: bool = False) -> int:
    """Start the FastAPI server on the configured local address."""
    import uvicorn

    host, port = cfg["api"]["host"], int(cfg["api"]["port"])
    if host not in ("127.0.0.1", "localhost"):
        log.warning("api.host is %s; VEDA only answers requests addressed to localhost", host)
    app, service = build_server(cfg, voice)
    if service:
        service.start()
    app.state.scheduler.start()
    app.state.routines.start()
    import threading

    from veda.agent.graph import warm_models

    threading.Thread(target=warm_models, args=(cfg,), name="veda-warmup", daemon=True).start()
    if app.state.telegram and app.state.telegram.start():
        safe_print("Telegram bot: listening.")
    if app.state.clipboard:
        app.state.clipboard.start()
    safe_print(f"VEDA HUD: http://127.0.0.1:{port}/hud/   chat: http://127.0.0.1:{port}/  (Ctrl+C to stop)")
    if service:
        safe_print(f"Voice: hold {cfg['hotkeys']['push_to_talk']} and speak.")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code (0 = ok, 1 = failure)."""
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        safe_print(f"[FAIL] config  {exc}")
        return 1
    if args.command == "doctor":
        if not args.json:
            safe_print("VEDA doctor - checking your system...")
        results = run_doctor(cfg, skip_llm=args.skip_llm)
        safe_print(to_json(results) if args.json else format_report(results))
        return 1 if has_failures(results) else 0
    setup_logging(cfg)
    if args.command == "chat":
        return run_chat(cfg, args.once)
    if args.command == "vault":
        return run_vault(cfg, args.action, args.name)
    if args.command == "autostart":
        return run_autostart(args.action)
    if args.command == "index":
        return run_index(cfg, args.path, args.force)
    if args.command == "find":
        return run_chat(cfg, "find " + " ".join(args.query))
    if args.command == "serve":
        return run_serve(cfg, voice=args.voice)
    if args.command == "voice":
        if args.mic_test:
            return run_mic_test(cfg)
        return run_voice(cfg, args.file, args.no_speak)
    return 2  # unreachable: argparse enforces a known command


if __name__ == "__main__":
    sys.exit(main())
