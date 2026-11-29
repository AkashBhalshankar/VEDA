"""VEDA command line: doctor, chat, serve."""

from __future__ import annotations

import argparse
import logging
import sys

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
    sub.add_parser("serve", help="start the local web API and chat page")
    return parser


def make_assistant(cfg: dict):
    """Build the assistant (imported lazily so `doctor` stays fast)."""
    from veda.agent.assistant import Assistant

    return Assistant(cfg)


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


def run_serve(cfg: dict) -> int:
    """Start the FastAPI server on the configured local address."""
    import uvicorn

    from veda.api import create_app

    host, port = cfg["api"]["host"], int(cfg["api"]["port"])
    if host not in ("127.0.0.1", "localhost"):
        log.warning("api.host is %s; VEDA only answers requests addressed to localhost", host)
    safe_print(f"VEDA web chat: http://127.0.0.1:{port}/  (Ctrl+C to stop)")
    uvicorn.run(create_app(make_assistant(cfg)), host=host, port=port, log_level="warning")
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
    if args.command == "serve":
        return run_serve(cfg)
    return 2  # unreachable: argparse enforces a known command


if __name__ == "__main__":
    sys.exit(main())
