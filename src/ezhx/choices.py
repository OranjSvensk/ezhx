"""What you can pick for an agent: its models, and how hard each one thinks. The same shape for all of them."""

import re

LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "ultracode")
LEVEL = re.compile(r"[a-z]{2,12}")


def choice(id, name=None, about="", efforts=(), usual=None):
    return {"id": id, "name": name or titled(id), "about": about, "efforts": [each for each in LEVELS if each in efforts], "usual": usual}


def titled(id):
    """gpt-6.2-sol as GPT 6.2 Sol, and claude-opus-5-5 as Claude Opus 5.5."""
    id = re.sub(r"(?<=\d)-(?=\d{1,2}(?:-|$))", ".", id)
    return " ".join("GPT" if part == "gpt" else part[:1].upper() + part[1:] for part in id.split("-"))


def by_family(ids):
    """Some programs have a model for each level, such as gemini-4-neon-low. These make one choice out of them."""
    families = {}
    for id in ids:
        family, _, level = id.rpartition("-")
        families.setdefault(family if family and level in LEVELS else id, []).append(level if family and level in LEVELS else None)
    return [choice(family, efforts=[each for each in levels if each], usual=next((each for each in ("medium", "high", "low") if each in levels), None)) for family, levels in families.items()]
