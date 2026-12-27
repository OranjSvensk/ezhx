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


def show(event):
    data = event.data
    if event.kind == "text":
        print(f"\n{plain(data['text'])}")
    elif event.kind == "tool_started":
        given = data["input"]
        print(f"  > {plain(data['tool'])} {plain(' '.join(part for part in (str(given.get('command') or given.get('pattern') or given.get('query') or given.get('skill') or given.get('description') or (f"{given.get('server')}: {given.get('name')}" if data['tool'] == 'Connected' else '') or ('' if data.get('path') else given.get('what', ''))), data.get('path', '')) if part))}")
    elif event.kind == "tool_finished" and not data["worked"]:
        print(f"  ! {plain(data['result'])[:300]}")
    elif event.kind == "ended":
        print(f"\nRun {data['status']}.{' ' + plain(data['detail']) if data['detail'] else ''}")


def covered(event, careful):
    """Whether a yes to everything in a run covers this. Outside a box that is only edits, which stay in the copy."""
    return not careful or event.data["tool"] in ("Edit", "Write")


class TerminalApprover:
    def __init__(self, careful=False):
        self._all, self._each, self._careful = False, set(), careful

    def ask(self, event):
        tool, given = event.data["tool"], event.data["input"]
        print(f"\n{plain(tool)} {plain(event.data.get('path', ''))}\n{plain(proposed(tool, given))}")
        each = event.data.get("each")
        if each in self._each if each else self._all and covered(event, self._careful):
            print("Allowed, as you chose for this run.")
            return Decision(True)
        try:
            choices = "[y]es, [n]o, [a]ll like this in this run" if each or covered(event, self._careful) else "[y]es, [n]o"
            reply = input(f"Allow this? {choices}, or type what to do instead: ").strip()
        except EOFError:
            return Decision(False, "Nobody was there to answer.")
        if reply.casefold() in ("a", "all"):
            if each:
                self._each.add(each)
            elif covered(event, self._careful):
                self._all = True
        if reply.casefold() in ("y", "yes", "a", "all"):
            return Decision(True)
        return Decision(False, "" if reply.casefold() in ("", "n", "no") else reply)
