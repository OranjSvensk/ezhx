"""Privacy preferences for standalone provider commands."""

import json

from .core.store import default_home

PRIVACY_DEFAULTS = {
    "claude_disable_telemetry": True,
    "claude_disable_nonessential": True,
    "codex_disable_analytics": True,
    "codex_disable_update_check": True,
    "agy_disable_auto_update": True,
}


def privacy_flags(home=None):
    try:
        saved = json.loads(((home or default_home()) / "privacy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {key: saved[key] if isinstance(saved.get(key), bool) else default
            for key, default in PRIVACY_DEFAULTS.items()}


def claude_env():
    flags = privacy_flags()
    env = {}
    if flags["claude_disable_telemetry"]:
        env.update(DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1")
    if flags["claude_disable_nonessential"]:
        env.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1",
                   CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL="1")
    return env
