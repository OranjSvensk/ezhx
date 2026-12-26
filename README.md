# oranj-harness

One local place to run the AI coding agents I already pay for, plus models on my own PC, instead of swapping between desktop apps.

> [!NOTE]
> This is early work. There is nothing to run yet.

## The idea

- **My own plans.** The harness runs the official Claude Code, Codex and Antigravity command-line apps with my own sign-in. It never handles their login tokens.
- **Each run gets its own copy of the code.** My real checkout stays as it is until I accept a change.
- **Two approvals.** I answer when an agent asks to do something, then review the full diff at the end.
- **Boxed agents.** Agents will run inside [ezbx](https://github.com/OranjSvensk/ezbx), away from my keys and logs.

## Status

| Part | State |
|---|---|
| Core: runs, saved logs, approvals, pause | Next |
| Workspace: a separate copy per run, diff, accept and reject | Planned for v0.1 |
| Claude adapter and terminal commands | Planned for v0.1 |
| ezbx, Codex, Antigravity and local models | Planned |
| Local web page and GitHub features | Planned |

## Decisions

- **Python 3.12 with no extra packages.** Much of this builds on my [Workforce](https://github.com/OranjSvensk/workforce) project, which is also Python.
- **The core stands alone.** It doesn't import the web page, GitHub features or Windows-only code, and a test checks that.
- **Pause stops running agents,** not just new ones.
- **A run that loses its program is marked interrupted,** and everything logged up to then is kept.

## Tests

The tests use a pretend agent. They need no sign-in and send nothing to a model.

```sh
pip install -e .
python -m unittest discover -s tests -t .
```

## License

[Apache License 2.0](LICENSE). Copyright (c) 2026 Ryan Ven (OranjSvensk https://github.com/OranjSvensk).
