"""VEDA command line. Phase 0 provides `doctor`."""

from __future__ import annotations

import argparse
import sys

from veda import __version__
from veda.config import ConfigError, load_config
from veda.doctor import format_report, has_failures, run_doctor, safe_print, to_json


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser."""
    parser = argparse.ArgumentParser(prog="veda", description="VEDA - Voice-Enabled Desktop Assistant")
    parser.add_argument("--version", action="version", version=f"veda {__version__}")
    parser.add_argument("--config", help="path to veda.yaml (default: $VEDA_CONFIG or ./veda.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)
    doc = sub.add_parser("doctor", help="check Ollama, models, disk, mic, config and database")
    doc.add_argument("--json", action="store_true", help="print machine-readable JSON")
    doc.add_argument("--skip-llm", action="store_true", help="do not ask the model for a test reply (faster)")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code (0 = ok, 1 = a check failed)."""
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
    return 2  # unreachable: argparse enforces a known command


if __name__ == "__main__":
    sys.exit(main())
