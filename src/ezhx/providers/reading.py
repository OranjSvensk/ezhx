"""Whether a shell command only reads. Codex has no other way to open a file, so a read-only run needs some.

This is a short list of what is allowed, and anything it doesn't know is refused. It is only used in a box,
where the copy is thrown away after a read-only run.
"""

import re
import shlex

PLAIN = {"cd", "ls", "cat", "head", "tail", "wc", "cut", "tr", "nl", "stat", "pwd", "echo", "printf", "true", "basename", "dirname", "grep", "egrep", "fgrep"}
GIT = {"ls-files", "log", "show", "diff", "status", "grep", "ls-tree", "blame", "rev-parse"}
JOINS, SIGNS = {"|", "||", "&&", ";"}, "();<>|&"


def only_reads(command):
    """Takes a command as Codex sends it, usually /bin/bash -lc '...'."""
    try:
        parts = shlex.split(str(command))
    except ValueError:
        return False
    if len(parts) == 3 and parts[0].rsplit("/", 1)[-1] in ("bash", "sh") and parts[1] in ("-c", "-lc"):
        command = parts[2]
    return _script(str(command))


def _plainly(script):
    """The script with quoted signs hidden, so only the ones the shell acts on are left. None if it does more than plain words."""
    out, quote, at = [], "", 0
    while at < len(script):
        sign, rest = script[at], script[at + 1:at + 2]
        if quote != "'" and (sign == "`" or sign == "$" and re.match(r"[A-Za-z_({]" if quote else r"[A-Za-z_({'\"]", rest)):
            return None  # another command, or a value that can't be known here
        if not quote and (sign in "{}\\" or sign == "#" and (not at or script[at - 1].isspace())):
            return None
        if quote == '"' and sign == "\\":
            out.append(sign + rest)
            at += 2
            continue
        if sign in "'\"" and quote in ("", sign):
            quote = "" if quote else sign
        elif quote and sign in SIGNS:
            sign = chr(0xE000 + ord(sign))
        out.append(sign)
        at += 1
    return None if quote else "".join(out)


def _script(script):
    if re.search(r"[\n\r\0\ue000-\uf8ff]", script) or (script := _plainly(script)) is None:
        return False
    # Throwing errors away is harmless. No other redirection is.
    script = re.sub(r"(?<!\S)(2>\s*/dev/null|2>&1)(?=[\s;|]|$)", " ", script)
    reader = shlex.shlex(script, posix=True, punctuation_chars=SIGNS)
    reader.whitespace_split, reader.commenters = True, ""
    try:
        words = list(reader)
    except ValueError:
        return False
    steps = [[]]
    for word in words:
        if word in JOINS:
            steps.append([])
        elif word and set(word) <= set(SIGNS):
            return False
        else:
            steps[-1].append(word)
    return all(steps) and all(_step(*step) for step in steps)


def _shown(word):
    """A word with the signs that were hidden because they were quoted."""
    return "".join(chr(ord(sign) - 0xE000) if "\ue000" <= sign <= "\ue0ff" else sign for sign in word)


def _step(name, *given):
    if name in PLAIN:
        return True
    if name == "rg":
        return not any(each.startswith(("--pre", "--hostname-bin", "--search-zip")) or re.fullmatch(r"-[a-zA-Z]*z[a-zA-Z]*", each) for each in given)
    if name == "sed":  # only printing lines, such as sed -n '1,80p' file
        return len(given) >= 2 and given[0] == "-n" and bool(re.fullmatch(r"(\d+|\$)(,(\d+|\$))?p(;\s*(\d+|\$)(,(\d+|\$))?p)*", _shown(given[1]))) and not any(each.startswith("-") for each in given[2:])
    if name == "sort":
        return not any(re.match(r"-[a-zA-Z]*[oT]|--(o|c|t)", each) for each in given)
    if name == "uniq":
        return all(each.startswith("-") for each in given)  # a second name would be written to
    if name == "find":
        return not any(re.match(r"-(exec|ok|delete|fprint|fls)", each) for each in given)
    if name == "git":
        given = given[1:] if given[:1] == ("--no-pager",) else given
        return bool(given) and given[0] in GIT and not any(re.match(r"--(ou|op|ext|textc)|-O", each) for each in given[1:])
    return False
