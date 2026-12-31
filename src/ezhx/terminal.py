"""Show a run in the terminal and ask about each change."""

import difflib
import unicodedata

from .core.model import Decision


def plain(text):
    """Text that can't control the terminal or hide what it says."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else "\N{REPLACEMENT CHARACTER}"
                   for c in str(text).replace("\r\n", "\n"))


def changed(old, new):
    return "\n".join(list(difflib.unified_diff(str(old).splitlines(), str(new).splitlines(), lineterm="", n=2))[2:])


def added(text):
    return "\n".join(f"+{line}" for line in str(text).splitlines())


def proposed(tool, given):
    """What an edit would do, as lines to read."""
    if "edits" in given:
        return "\n".join(f"{each['path']}\n{changed(each['old'], each['new'])}" for each in given["edits"])
    if "changes" in given:
        return "\n".join(f"{each['kind']} {each['path']}\n{added(each['diff']) if each['kind'] == 'add' else each['diff']}" for each in given["changes"])
    if tool == "Edit":
        return changed(given.get("old_string", ""), given.get("new_string", "")) + ("\n(everywhere it appears)" if given.get("replace_all") else "")
    if tool == "Write":
        return added(given.get("content", ""))
    return "\n".join(f"{name}: {value}" for name, value in given.items())


def _tool_subject(data):
    given = data["input"]
    connected = f"{given.get('server')}: {given.get('name')}" if data["tool"] == "Connected" else ""
    first = str(given.get("command") or given.get("pattern") or given.get("query") or given.get("url") or given.get("skill")
                or given.get("description") or connected or ("" if data.get("path") else given.get("what", "")))
    return " ".join(part for part in (first, data.get("path", "")) if part)


def show(event):
    data = event.data
    if event.kind == "text":
        print(f"\n{plain(data['text'])}")
    elif event.kind == "tool_started":
        print(f"  > {plain(data['tool'])} {plain(_tool_subject(data))}")
    elif event.kind == "tool_finished" and not data["worked"]:
        print(f"  ! {plain(data['result'])[:300]}")
    elif event.kind == "ended":
        print(f"\nRun {data['status']}.{' ' + plain(data['detail']) if data['detail'] else ''}")


def covered(event, careful):
    """Whether a yes to everything in a run covers this. Outside a box that is only edits, which stay in the copy."""
    return not careful or event.data["tool"] in ("Edit", "Write")


class Remembered:
    """Tracks "allow all" and per-tool approvals within a single run."""

    def __init__(self, careful=False):
        self.careful, self._all, self._each = careful, False, set()

    def allows(self, event):
        each = event.data.get("each")
        return each in self._each if each else self._all and covered(event, self.careful)

    def remember(self, each, covers, allow, rest):
        if rest and allow and each:
            self._each.add(each)
        elif rest and allow and covers:
            self._all = True


class TerminalApprover:
    def __init__(self, careful=False):
        self._memory = Remembered(careful)

    def ask(self, event):
        tool, given = event.data["tool"], event.data["input"]
        print(f"\n{plain(tool)} {plain(event.data.get('path', ''))}\n{plain(proposed(tool, given))}")
        each = event.data.get("each")
        if self._memory.allows(event):
            print("Allowed, as you chose for this run.")
            return Decision(True)
        try:
            covers = covered(event, self._memory.careful)
            choices = "[y]es, [n]o, [a]ll like this in this run" if each or covers else "[y]es, [n]o"
            reply = input(f"Allow this? {choices}, or type what to do instead: ").strip()
        except EOFError:
            return Decision(False, "Nobody was there to answer.")
        allow = reply.casefold() in ("y", "yes", "a", "all")
        self._memory.remember(each, covers, allow, reply.casefold() in ("a", "all"))
        if allow:
            return Decision(True)
        return Decision(False, "" if reply.casefold() in ("", "n", "no") else reply)
