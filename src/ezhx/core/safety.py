"""Spot text and files that look like they hold a secret. It catches common shapes, not every secret."""

import re
from pathlib import PurePosixPath

SECRETS = {
    "a GitHub token": r"\bgh[pousr]_[\w-]{12,}|\bgithub_pat_[\w-]{12,}",
    "an AWS key": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "a private key": r"-----BEGIN [^-\n]*PRIVATE KEY-----",
    "an API key": r"\bsk-[\w-]{16,}|\bAIza[\w-]{30,}",
    "a Slack token": r"\bxox[baprs]-[\w-]{10,}",
    "a sign-in token": r"(?i:\bbearer)\s+[\w.~+/=-]{20,}|\beyJ[\w-]{8,}\.[\w-]+\.[\w-]+",
    # A quoted value, or a long one with a digit in it. Plain code such as token = get_token() is fine.
    "a password or key": r"(?i:password|passwd|api[_ -]?key|secret|token)['\"]?\s*[:=]\s*(?:['\"][^'\"\s]{8,}['\"]|(?=[\w+/-]*\d)[\w+/-]{20,})",
}
PATTERNS = {name: re.compile(pattern) for name, pattern in SECRETS.items()}
PRIVATE_FOLDERS = {"agents", "thoughts", "handoffs", "credentials", ".claude", ".codex", ".gemini"}
WORKAREA_PRIVATE_FOLDERS = {"credentials", ".claude", ".codex", ".gemini", "thoughts", "handoffs"}
WORKAREA_SKIP_DIRS = WORKAREA_PRIVATE_FOLDERS | {".git", "node_modules", ".venv", "venv", "target", "__pycache__"}


def secrets_in(text):
    """The kinds of secret found. Never the secret itself."""
    return [name for name, pattern in PATTERNS.items() if pattern.search(text)]


def redact(value):
    """The same value with anything secret-looking taken out, however deeply it is nested."""
    if isinstance(value, str):
        for pattern in PATTERNS.values():
            value = pattern.sub("[removed]", value)
        return value
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    return [redact(item) for item in value] if isinstance(value, (list, tuple)) else value


def private_path(path):
    """Whether a file is one that should stay out of Git."""
    parts = PurePosixPath(path.casefold()).parts
    if not parts:
        return False
    *folders, name = parts
    return (bool(PRIVATE_FOLDERS.intersection(folders)) or name in {"agents.md", "claude.md", "gemini.md"}
            or name == ".env" or (name.startswith(".env.") and name != ".env.example")
            or name.startswith("handoff") or name.endswith((".pem", ".pfx", ".p12")))


def workarea_private_path(path):
    """Whether a file should stay out of non-Git work area runs and apply-back."""
    parts = PurePosixPath(path.casefold()).parts
    if not parts:
        return False
    *folders, name = parts
    return (bool(WORKAREA_PRIVATE_FOLDERS.intersection(folders))
            or name == ".env" or (name.startswith(".env.") and name != ".env.example")
            or name.endswith((".pem", ".pfx", ".p12")))
