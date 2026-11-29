# covers: F2, P1
"""Logging setup (F2)."""

import logging

from veda.log import level_from_name, setup_logging


def test_creates_log_dir_and_writes_file(cfg):
    log_file = setup_logging(cfg)
    assert log_file.parent.is_dir()
    logging.getLogger("veda.test").info("hello log")
    for handler in logging.getLogger("veda").handlers:
        handler.flush()
    assert "hello log" in log_file.read_text(encoding="utf-8")


def test_console_shows_warnings_only_by_default(cfg, capsys):
    setup_logging(cfg)
    logging.getLogger("veda.test").info("quiet info")
    logging.getLogger("veda.test").warning("loud warning")
    err = capsys.readouterr().err
    assert "loud warning" in err
    assert "quiet info" not in err


def test_second_call_does_not_duplicate_handlers(cfg):
    setup_logging(cfg)
    setup_logging(cfg)
    assert len(logging.getLogger("veda").handlers) == 2


def test_unknown_level_falls_back_to_info():
    assert level_from_name("debug") == logging.DEBUG
    assert level_from_name("nonsense") == logging.INFO
