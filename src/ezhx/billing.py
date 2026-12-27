"""When each plan is next billed. None of the agents' programs say, so you type in one date and it is counted on from there."""

import json
from calendar import monthrange
from datetime import date

from .core.model import HarnessError
from .providers import PROVIDERS

EVERY = {"month": 1, "year": 12}


def _load(store):
    try:
        found = json.loads((store.home / "billing.json").read_text(encoding="utf-8"))
        return {agent: each for agent, each in found.items() if agent in PROVIDERS and each.get("every") in EVERY and date.fromisoformat(each["date"])}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return {}


def upcoming(first, every, today):
    """The next one, today included. One from the 31st falls on the last day of a shorter month, and then goes back."""
    count = 0
    while True:
        month = first.year * 12 + first.month - 1 + count * EVERY[every]
        year, month = divmod(month, 12)
        found = date(year, month + 1, min(first.day, monthrange(year, month + 1)[1]))
        if found >= today:
            return found
        count += 1


def listed(store, today=None):
    today = today or date.today()
    return {agent: {**each, "next": (when := upcoming(date.fromisoformat(each["date"]), each["every"], today)).isoformat(), "days": (when - today).days} for agent, each in _load(store).items()}


def choose(store, agent, day, every="month"):
    """Set one plan's date, or take it away with no date."""
    if agent not in PROVIDERS:
        raise HarnessError("That agent has no plan.")
    found = _load(store)
    found.pop(agent, None)
    if day:
        try:
            when = date.fromisoformat(str(day))
        except ValueError:
            raise HarnessError("That isn't a date.") from None
        if every not in EVERY or not 2000 <= when.year <= 2100:
            raise HarnessError("Pick a date, and whether it is monthly or yearly.")
        found[agent] = {"date": when.isoformat(), "every": every}
    staged = store.home / "billing.tmp"
    staged.write_text(json.dumps(found), encoding="utf-8")
    staged.replace(store.home / "billing.json")
    return listed(store)
