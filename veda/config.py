"""Load veda.yaml, merge it over built-in defaults and resolve paths."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

CONFIG_ENV = "VEDA_CONFIG"
DEFAULT_FILE = "veda.yaml"

DEFAULTS: dict[str, Any] = {
    "user_name": "",
    "persona": "jarvis",               # jarvis | friendly
    "address": "sir",                   # what VEDA calls you ("sir", "boss", ...); empty = your name
    "reply_style": "brief",
    "paths": {
        "data_dir": "data",
        "log_dir": "logs",
        "reports_dir": "reports",
        "db_file": "veda.db",
    },
    "logging": {"level": "INFO", "console_level": "WARNING", "max_bytes": 1_000_000, "backups": 3},
    "ollama": {
        "host": "http://localhost:11434",
        "brain_model": "qwen2.5:7b",
        "router_model": "qwen2.5:3b",
        "timeout_sec": 180,
        "chat_model": "qwen2.5:3b",   # plain conversation (no tools): about twice as fast as the brain model
        "chat_tokens": 120,           # longest spoken chat reply, in tokens
        "num_thread": 0,              # 0 = automatic; the physical core count is ~8% faster
        "keep_alive": "30m",      # how long the brain model stays in memory after a question (a reload takes minutes)
    },
    "disk": {"min_free_gb": 10, "critical_free_gb": 2},
    "hotkeys": {"push_to_talk": "ctrl+space", "mute": "ctrl+alt+m"},
    "protected_paths": [],
    "safety": {
        "second_confirm_files": 500,
        "second_confirm_gb": 5,
        "max_files_per_apply": 20000,
        "max_trash_file_gb": 4,
        "proposal_ttl_min": 30,
        "protected_processes": [],
        "ignore_git_at": ["~"],
    },
    "scan": {"default_root": "~", "max_files": 300000, "top_n": 10},
    "junk": {
        "temp_dirs": [],            # empty = the user's %TEMP% folder
        "extra_dirs": [],
        "min_age_hours": 24,        # skip files touched recently (likely in use)
        "installer_age_days": 30,
        "downloads_dir": "~/Downloads",
    },
    "old_files": {"days": 365, "min_mb": 10},
    "duplicates": {"min_mb": 1},
    "api": {"host": "127.0.0.1", "port": 8765},
    "rag": {
        "roots": ["~/Documents", "~/Desktop", "~/Downloads"],   # folders VEDA indexes for file search (read-only)
        "index_file": "rag.db",                  # inside data_dir unless absolute
        "embed_model": "nomic-embed-text",
        "embed_batch": 16,
        "embed_timeout_sec": 120,
        "chunk_chars": 900,
        "chunk_overlap": 150,
        "max_chunks_per_file": 200,              # keyword-searchable passages per file
        "max_embed_chunks": 40,                  # of those, how many get embeddings (CPU embedding is the slow part)
        "max_file_mb": 20,
        "max_pdf_pages": 200,
        "max_files": 100000,
        "ocr": True,                             # read text in images (RapidOCR); off = images found by name only
        "ocr_max_mb": 10,
        "exclude_names": [],                     # extra file-name patterns to never index, e.g. ["*tax*"]
        "top_k": 5,
        "candidates": 40,
        "min_similarity": 0.55,                 # measured with nomic-embed-text: related 0.6-0.8, unrelated 0.4-0.55
    },
    "dev": {
        "test_timeout_sec": 600,
        "test_cmd": {},           # per project, e.g. {"VEDA": ["python", "-m", "pytest", "-q"]}
        "assistant": {"enabled": False, "command": ["claude", "-p"], "timeout_min": 15},
    },
    "web": {
        "enabled": True,          # false = VEDA never touches the internet for search or research
        "backend": "auto",        # auto = your SearXNG, then Brave, then DuckDuckGo | duckduckgo | searxng | brave
        "searxng_url": "",        # e.g. http://localhost:8888 (needs JSON output enabled) - optional, no Docker needed
        "brave_api_key": "",      # optional free-tier key (or env BRAVE_API_KEY): used before DuckDuckGo
        "free_engines": ["auto", "google", "yandex", "bing", "yahoo", "mojeek", "brave"],  # free, tried in order
        "region": "us-en",          # DuckDuckGo region (in-en for India-focused results)
        "max_results": 8,
        "timeout_sec": 12,
        "max_download_mb": 3,
        "user_agent": "",
        "research": {
            "max_sources": 14,    # pages read per report (one page per site)
            "min_sources": 8,     # below this many different sites the report flags a gap
            "fetch_workers": 4,
            "max_minutes": 20,
            "use_model": True,    # false = the report quotes the pages instead of summarizing them
            "home_country": "India",  # added to funding / market searches for startup research
        },
    },
    "routines": {
        "enabled": True,          # false = nothing runs by itself
        "morning_briefing": {"enabled": True, "time": "08:00", "grace_min": 360, "news": False},
        "nightly_cleanup": {"enabled": True, "time": "22:30", "grace_min": 120, "min_mb": 500},  # only suggests
        "weekly_report": {"enabled": True, "day": "sun", "time": "18:00", "grace_min": 1440},
    },
    "modes": {
        "coding": {"open": ["code"], "say": "Coding mode is on."},
        "study": {"focus_minutes": 25, "say": "Study mode: a 25-minute focus block has started."},
        "night": {"mute": True, "say": "Night mode. I'll stay quiet; unmute me when you need me."},
        "job-search": {"open": ["https://www.linkedin.com/jobs/", "https://www.naukri.com/"],
                       "say": "Job-search mode is on."},
        "gaming": {"close": ["onedrive", "teams", "spotify"], "say": "Gaming mode is on."},
    },
    "plugins": {"enabled": True, "dir": "plugins"},
    "weather": {"city": ""},  # blank = wherever you are (found by wttr.in from your connection)
    "history": {"enabled": True, "keep_days": 90},  # your talks with VEDA, kept on this PC
    "study": {"plan_file": "study_plan.json", "plans_dir": "study_plans"},  # your plan; extra plans go in plans_dir
    "telegram": {
        "enabled": False,         # create a bot with @BotFather (free), then fill token and chat_id
        "token": "",              # or env VEDA_TELEGRAM_TOKEN
        "chat_id": 0,             # only this chat is answered; message the bot once to learn it
        "allow_actions": False,   # true = "yes" / "undo" work from the phone too
        "forward_notices": True,  # reminders and finished reports also go to the phone
    },
    "agent": {
        "code_mode": False,       # true = for PC tasks the model writes a few lines of Python against the tool API
        "code_timeout_sec": 120,  # (Cloudflare-style "Code Mode": fewer model round trips, several steps at once)
    },
    "clipboard": {
        "enabled": True,          # remember copied text locally ("what did I copy?"); turn off to stop recording
        "keep_days": 7,
        "max_items": 200,
        "max_chars": 4000,
        "skip_secrets": True,     # never record password / API-key looking text, or anything a password manager copied
    },
    "organizer": {
        "min_age_hours": 2,       # files newer than this are still being downloaded or used: left alone
        "folders": {},            # empty = built-in types (Documents, Images, Videos, Music, Archives, ...)
    },
    "alerts": {"disk_percent": 85, "ram_percent": 85, "cpu_percent": 90, "temp_c": 85, "battery_percent": 15},
    "hud": {
        "interval_sec": 2,
        "temp_interval_sec": 60,
        "history_sec": 60,
        "dist_dir": "ui/dist",
        "internet_check": "1.1.1.1:443",
        "auto_screen": True,      # the HUD switches to the screen an answer is about (system, my day, dev, ...)
    },
    "voice": {
        "models_dir": "models",
        "languages": ["en", "te", "hi"],
        "language": "auto",                     # auto = detect; en|te|hi = skip detection (~0.75 s faster)
        "max_record_sec": 15,
        "idle_unload_sec": 300,
        "mic_level": None,                      # 0.0-1.0: set the Windows microphone volume at start (None = leave it)
        "denoise": False,                       # measured on real clips: spectral gating made recognition worse
        "vad_threshold": 0.4,
        "wake": {
            "enabled": True,
            "phrases": ["hey veda", "rey veda", "hey", "rey"],
            "follow_up_sec": 30,
            "always": False,
            "reply": "",                        # empty = the persona's own ("Yes, sir?")
        },
        "speak": True,
        "max_spoken_chars": 300,                # whole sentences up to this length are spoken
        "start_muted": False,                   # True = the mic stays off until you unmute
        "stream_speech": True,                  # speak each finished sentence while the model writes the next
        "barge_in": True,                       # talk over VEDA: it stops and listens (it ignores its own echo)
        "barge_min_words": 2,                   # a new sentence needs at least this many words to interrupt
        "hotkey_stops_speech": True,            # Ctrl+Space is the one thing that cuts VEDA off mid-sentence
        "tts": {"length_scale": 1.08, "noise_scale": 0.667, "noise_w": 0.8, "sentence_pause_sec": 0.25,
                "lead_in_sec": 0.12, "tail_sec": 0.2,
                "engine": "auto",           # auto = the natural Kokoro voice if installed, else Piper
                "kokoro_voice": "heart", "kokoro_speed": 1.0},
        "stt": {
            "model": "whisper/base",            # detects language + transcribes English
            "wake_model": None,                 # a lighter model for the "Hey Veda" check, e.g. whisper/base
            "refine_command": False,            # true = hear the command again with the accurate model after the wake word  # noqa: E501
            "models": {"te": "whisper/telugu-small-ct2", "hi": "whisper/small"},
            "compute_type": "int8",
            "cpu_threads": 0,                   # 0 = all cores
            "min_avg_logprob": -1.0,            # below this the transcript is "unclear"
            "max_no_speech_prob": 0.6,
        },
        "translate_model": "nllb-200-distilled-600M-ct2",
        "voices": {
            "en": "piper/en_GB-alan-medium.onnx",
            "hi": "piper/hi_IN-pratham-medium.onnx",
            "te": "piper/te_IN-maya-medium.onnx",
        },
    },
}

_SECTIONS = ("paths", "logging", "ollama", "disk", "hotkeys", "safety", "scan", "junk", "old_files", "duplicates",
             "api", "voice", "rag", "clipboard", "organizer", "dev", "web", "agent", "routines", "modes", "plugins", "telegram", "alerts", "hud", "study")  # noqa: E501


class ConfigError(Exception):
    """Raised when the config file cannot be read or is invalid."""


def deep_merge(base: dict, override: dict) -> dict:
    """Return a new dict with `override` merged recursively over `base`."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def expand_path(value: str | os.PathLike, base_dir: Path) -> Path:
    """Expand ~ and env vars, then resolve relative paths against base_dir."""
    text = os.path.expandvars(os.path.expanduser(str(value)))
    path = Path(text)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def find_config_file(path: str | os.PathLike | None = None) -> Path:
    """Pick the config file: explicit path, then $VEDA_CONFIG, then ./veda.yaml."""
    if path:
        return Path(path)
    env = os.environ.get(CONFIG_ENV, "").strip()
    if env:
        return Path(env)
    return Path.cwd() / DEFAULT_FILE


def _read_yaml(file: Path) -> dict[str, Any]:
    """Read a YAML mapping from file; raise ConfigError on any problem."""
    try:
        loaded = yaml.safe_load(file.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {file}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Cannot read {file}: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigError(f"{file} must contain a mapping at the top level")
    return loaded


def load_dotenv(folder: Path) -> list[str]:
    """Read KEY=value lines from `folder/.env` into the environment (a real environment variable wins).

    This is where secrets (Telegram token, search API key) can live: `.env` is git-ignored. Returns the keys set.
    """
    file = Path(folder) / ".env"
    keys: list[str] = []
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return keys
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip().removeprefix("export ").strip(), value.strip().strip("\"'")
        if key and value and key not in os.environ:
            os.environ[key] = value
            keys.append(key)
    return keys


def load_config(path: str | os.PathLike | None = None) -> dict[str, Any]:
    """Load the config and return a dict with resolved `Path` objects under `paths`.

    An explicitly named file (argument or $VEDA_CONFIG) must exist; the default ./veda.yaml is optional.
    Extra keys added: `config_file` (Path or None) and `config_found` (bool).
    """
    if not os.environ.get("VEDA_NO_DOTENV"):  # tests set this so your real secrets never leak into them
        load_dotenv(Path.cwd())
        if path and Path(path).parent.is_dir():
            load_dotenv(Path(path).resolve().parent)
    explicit = bool(path) or bool(os.environ.get(CONFIG_ENV, "").strip())
    file = find_config_file(path)
    found = file.is_file()
    if not found and explicit:
        raise ConfigError(f"Config file not found: {file}")
    data = _read_yaml(file) if found else {}

    cfg = deep_merge(DEFAULTS, data)
    for section in _SECTIONS:
        if not isinstance(cfg.get(section), dict):
            raise ConfigError(f"'{section}' in {file} must be a mapping")
    base_dir = file.parent.resolve() if found else Path.cwd().resolve()

    env_host = os.environ.get("OLLAMA_HOST", "").strip()
    if env_host:
        cfg["ollama"]["host"] = env_host if "://" in env_host else f"http://{env_host}"

    paths = cfg["paths"]
    for key in ("data_dir", "log_dir", "reports_dir"):
        paths[key] = expand_path(paths[key], base_dir)
    paths["db_file"] = expand_path(paths["db_file"], paths["data_dir"])
    cfg["protected_paths"] = [expand_path(p, base_dir) for p in cfg.get("protected_paths") or []]
    junk = cfg["junk"]
    junk["temp_dirs"] = [expand_path(p, base_dir) for p in junk.get("temp_dirs") or []]
    junk["extra_dirs"] = [expand_path(p, base_dir) for p in junk.get("extra_dirs") or []]
    junk["downloads_dir"] = expand_path(junk["downloads_dir"], base_dir)
    cfg["scan"]["default_root"] = expand_path(cfg["scan"]["default_root"], base_dir)
    cfg["safety"]["ignore_git_at"] = [expand_path(p, base_dir) for p in cfg["safety"].get("ignore_git_at") or []]
    rag = cfg["rag"]
    rag["roots"] = [expand_path(p, base_dir) for p in rag.get("roots") or []]
    rag["index_file"] = expand_path(rag["index_file"], paths["data_dir"])
    cfg["plugins"]["dir"] = expand_path(cfg["plugins"]["dir"], base_dir)
    cfg["study"]["plan_file"] = expand_path(cfg["study"]["plan_file"], base_dir)
    cfg["study"]["plans_dir"] = expand_path(cfg["study"]["plans_dir"], base_dir)
    voice = cfg["voice"]
    voice["models_dir"] = expand_path(voice["models_dir"], base_dir)
    cfg["hud"]["dist_dir"] = expand_path(cfg["hud"]["dist_dir"], base_dir)
    cfg["config_file"] = file.resolve() if found else None
    cfg["config_found"] = found
    return cfg
