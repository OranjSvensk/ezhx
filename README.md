# ezhx

My harness for AI coding agents, and the companion to [ezbx](https://github.com/OranjSvensk/ezbx). One local place to run the AI coding agents I already pay for, plus models on my own PC, instead of swapping between desktop apps.

> [!NOTE]
> This is v0.3.2, paired with [ezbx](https://github.com/OranjSvensk/ezbx) v2.2.0. It's a desktop app for Windows, and the same things work from the terminal. Claude Code, Codex and Antigravity run in a box, or straight on my PC if I choose that. Local models always run in a box.

## The idea

- **My own plans.** The harness runs the official Claude Code, Codex and Antigravity command-line apps with my own sign-in. It never handles their login tokens.
- **Each run gets its own copy of the code.** My real checkout stays as it is until I accept a change.
- **Two approvals.** I answer when an agent asks to do something, then review the full diff at the end.
- **Boxed agents.** Agents can run inside [ezbx](https://github.com/OranjSvensk/ezbx), away from my keys and logs.

## Status

| Part | State |
|---|---|
| Core: runs, saved logs, approvals, pause | Built |
| Workspace: Git worktree isolation for projects, hub work area discovery, and safe copy/diff/apply for non-Git work areas | Built |
| Five-hour coffee pot allowance display (Claude, Codex, and Antigravity Gemini/other-model pools; PC and box kept separate) | Built |
| Claude adapter and terminal commands | Built, tried on small edits |
| Boxed runs with ezbx, for Claude and a local model | Built, tried on small edits |
| Codex and Antigravity, in a box | Built, used on a real project |
| Claude Code, Codex and Antigravity straight on my PC | Built, tried on small edits |
| Web search, helper agents and skills | Built, web search tried with real prompts on Claude, Codex and Antigravity |
| Connected tools for each project | Built, tried with a real tool once |
| Desktop app in Rust | Built with a terminal, files, live network view, work areas and projects, scroll-preserving box setup output, and attachments; Windows only so far |
| Live token streaming, usage chips and per-agent box settings | Built |
| Agent installations, desktop exclusion, scoped Docker cleanup and privacy controls | Built and verified against ezbx v2.2.0. Cleanup rechecks the selected scope before applying a preview. Reclaimed space counts selected local files and box state only. Docker image and volume sizes are excluded. |
| Send a kept change to GitHub as a draft pull request | Working, used on a real project |
| Hold local meetings or use GitHub Discussions | Working, used on a real project |
| Optional Workforce mode (per-project GitHub App identities, queue, grants and MCP) | Built, tried on a real project |

## Before you use it

- **Bring your own sign-in.** The harness starts the official, unmodified apps, and you sign in to each one yourself. It never reads, copies or shares a login. Each provider's own terms apply to how you use its app and plan, so read them first.
- **It isn't made or endorsed by** Anthropic, OpenAI or Google.
- **Read every diff before you accept it.** What you accept runs on your computer later.

## Use it

You need Python 3.12 or later, Git 2.41 or later, and Claude Code signed in with a Claude plan.

```sh
git clone https://github.com/OranjSvensk/ezhx
cd ezhx
pip install .
ezhx doctor
ezhx run claude "Add a hello function" --write
```

The last command makes a copy of the project you're in, asks before each edit and ends by showing the whole diff.

| To do this | Use |
|---|---|
| Check what's installed and signed in | `ezhx doctor` |
| Ask a question about a project | `ezhx run claude "..."` |
| Have changes made | `ezhx run claude "..." --write` |
| Let it search the web, or use helper agents | add `--search` or `--helpers` |
| Leave skills, connected tools or past conversations out | add `--no-skills`, `--no-tools` or `--no-memory` |
| Send it back with a note | `ezhx run claude "..." --write --in ID` |
| See past runs, or the changes again | `ezhx runs`, `ezhx diff` |
| Keep or discard the changes | `ezhx accept [-m "..."]` (`-m` for Git projects), `ezhx reject` |
| Send a kept change to GitHub, as a draft pull request | `ezhx pull ID` |
| See how much of the plan is used | `ezhx usage` |
| Stop everything, or allow it again | `ezhx pause`, `ezhx resume` |

### In a box

You also need Docker and [ezbx](https://github.com/OranjSvensk/ezbx/releases) 2.2.0 or later for full agent installation inspection, custom box labels and scoped cleanup previews (2.0.0 works for basic boxes, 2.1.0 for Antigravity, and 2.1.1 fixes a [security problem](https://github.com/OranjSvensk/ezbx/releases/tag/v2.1.1)). After an ezbx update, a box may have to be set up again, and its sign-in is kept. The harness looks in `.ezhx/bin` first, then on your `PATH`. Set `EZHX_EZBX` to use another one.

| To do this | Use |
|---|---|
| Inspect installed CLIs, desktop apps, Docker boxes and versions | `ezhx installations list [--check] [--probe-versions]` |
| Install, update, repair or verify a managed Windows CLI or box | `ezhx installations install\|update\|repair\|verify <agent> --target windows\|docker\|both` |
| Preview and apply scoped cleanup | `ezhx installations cleanup_preview\|cleanup_apply <agent> --categories ...` |

| To do this | Use |
|---|---|
| Set up a box for Claude, then sign in inside it | `ezhx box claude`, `ezhx sign-in` |
| Set up a box for Codex, then sign in inside it | `ezhx box codex`, `ezhx sign-in codex` |
| Set up a box for Antigravity, then sign in inside it | `ezhx box agy`, `ezhx sign-in agy` |
| Set up a box for a model on this computer | `ezhx box local --url http://127.0.0.1:8080` |
| Use Codex or Antigravity | `ezhx run codex "..." --write`, `ezhx run agy "..." --write` |
| Use the local model | `ezhx run local "..." --write` |
| View or change a box's folders, network mode, allowed hosts or tools | `ezhx box-config claude --show` |
| Run one straight on my PC, without a box | `ezhx run claude "..." --no-box` |

Once Claude's box is set up, `ezhx run claude` always uses it. If the box can't start, the run doesn't happen. By default the local box has no internet access, and the others reach only the sites they need. `ezhx box-config` (or `Folders, network and tools` in the app) can change a box's network mode, extra allowed hosts, read-only folders and files, and tools while keeping its sign-in. Changing tools takes effect after running `ezhx box <agent>` again.

### Work areas and projects

- **Projects** are Git repositories. Each run uses a separate Git worktree, shows a diff, saves accepted changes to a new branch, and supports GitHub pull requests and Workforce mode.
- **Work areas** are parent hub folders or ordinary non-Git folders. Adding a hub folder automatically discovers the Git projects inside it (up to two levels deep, skipping links and private/build folders). Running directly on a non-Git work area uses a throwaway copy (leaving out private folders, nested Git repos, symlinks and secret files), shows a diff via a shadow Git record, and lets you apply approved changes back after checking that nothing changed on disk outside `ezhx`.

Runs and logs are kept in `.ezhx` in your home folder. Set `EZHX_HOME` to move them.

### Five-hour coffee pot

![Five-hour subscription allowance drains and refills after a confirmed reset](docs/coffee.gif)

Click a machine on New run, in a chat header or on Plan usage to switch between local reset time and a countdown. The coffee level shows the last reported five-hour allowance for each subscription agent (Claude, Codex, and Antigravity's Gemini and other-model pools). Only a fresh reading in a new window triggers a refill. The app keeps PC and box readings separate. A box reports its allowance during the pre-run plan check and whenever Claude or Codex supplies a five-hour update. There is no extra polling for this display.

For less context sharing, use a dedicated box with the default provider allowlist, no extra mounts and a small project. Leave personal access off. After setting up the box, try `ezhx run claude "Summarize this project" --no-memory --no-skills --no-tools`. Claude still receives your request and any context it reads. Check [Claude's account privacy settings](https://claude.ai/settings/data-privacy-controls) separately. The Windows privacy switches control standalone CLIs. The Claude configuration in ezbx v2.2.0 requests reduced optional traffic for both account and local launches.

### The desktop app

The app is a window over the same engine, built with [Tauri](https://tauri.app). It shows your runs, asks for approvals, shows the changes to keep or discard, and starts new runs. Closing it stops any agent that's still working.

- **A model picker with a separate effort selector** in the message box works for new chats and replies. Changing a reply keeps the new-chat default intact. Toggle Ultracode (Claude) or the highest listed effort (Codex and Antigravity) to return to the previous level. Pick a specific model for model-dependent levels. The desktop reads model lists from installed PC command-line tools, so a box with a different version or sign-in may offer different choices. Only Claude’s shortcut enables helpers. Local models have no effort control. Ultracode, for Claude, plans bigger jobs across many helpers and uses the plan's limits much faster.
- **Any chat can go on,** also one that's finished, kept or discarded. A message written while an agent works goes when it's done.
- **Archive** keeps old chats out of the list. One button archives all but the newest three of each agent. Archived chats can be deleted by themselves after as many days as I choose, which starts off. Deleting is for good, but branches I kept stay in the project. Chats whose changes still wait for me are never archived or deleted.
- **Plan badges** show which plan each agent runs on.
- **Windows notifications** tell me when an agent is done or needs me and I'm looking at something else. They can be switched off under Crew and look.
- **Billing dates** show beside each agent once I've typed them in under Usage. The agents' programs don't say when a plan is billed.
- **Links** in an answer show where they go before they open.
- **Live streaming and usage chips** show answers as they're written, token usage per reply and in the chat header, and a copy button on each message.
- **Files** shows what's in the agent's copy, or in the project once the run is over.
- **Network** shows live model, tool and blocked requests for a box, lets me switch its network mode (`airgap`, `off`, `allow`, `on`) while it runs, and lets me allow or remove extra hosts.
- **Terminal** opens inside the agent's box, not on my PC. Looking at the changes closes it, so nothing can change them after I've read them.
- **Boxes and projects** opens **Settings → Agent installations** (separate standalone Windows, protected desktop app and Docker box status; verified ezbx vs unreviewed upstream release badges; install, update, repair, clean reinstall, inspect, verify, stop, rebuild, guided sign-in and selective category cleanup with typed confirmation and before/after reports; optional daily startup checks with no background service; and officially supported provider privacy toggles with an honest telemetry notice), sets a box up (with live setup output that keeps your scroll position), finds the model servers running on my PC, checks that a box works, configures per-agent read-only folders and files, network mode, extra allowed hosts, tools and recently blocked hosts, and manages **Work areas** (hub folders with automatic Git project discovery plus non-Git folders) and **Projects**.
- **Tools** remembers a preset for each project. Choose **Customize** to change just the next send or save a reusable preset.
- **Attach** images or text files with the paperclip, by pasting or by dropping them in.
- **Type `@`** in a message to pick a file from the project.
- **Each project has a folder for each agent** in the sidebar, with its conversations inside. The folder button opens the same ones on my PC.
- **Carry on** by writing under a run. The agent remembers what was said.
- **The crew** shows what Claude, Codex, Antigravity and the local model are doing. The local label follows the configured server’s active model. When it’s offline or there’s no clear choice, it reads **Local Model**.
- **Crew and look** is where I pick a colour, and toggle the crew, falling weather (snow or leaves I can brush away, spring rain and a growing sprout), time-of-day sky, holiday extras, matching or custom accessories, idle fidgets and poke easter eggs, UI shimmer and themed bursts, and gentle 8-bit chimes. They rest while the window is minimised, and sit still if animation effects are off in Windows.

To install it on Windows, you need Python 3.12 or later and Git 2.41 or later. From a [release](https://github.com/OranjSvensk/ezhx/releases), download `ezhx-app.exe` and the `.whl` file. The app is the window, and the `.whl` is the engine. This puts the engine where the app looks for it:

```powershell
py -m venv "$HOME\.ezhx\app"
& "$HOME\.ezhx\app\Scripts\python.exe" -m pip install (Get-Item .\ezhx-*.whl).FullName
```

Then open `ezhx-app.exe`. It isn't signed, so Windows may warn you the first time. `SHA256SUMS.txt` in the release lets you check that a download arrived intact.

To build the app yourself, you need Rust. Install the engine the same way with `.` in place of the `.whl`, then:

```sh
cd app
cargo run --release
```

Set `EZHX_ENGINE` to the full path of another `ezhx` command to use that engine instead.

The page inside the window can't open files, run programs or reach the internet. It only sends messages to the engine, which checks them.

### In a box, or on this PC

Each run starts in the agent's box unless I pick **On this PC**. That works for Claude Code, Codex and Antigravity, with the programs and sign-ins I already have, and Claude Code and Antigravity can use what's installed here, such as Python.

| | In its box | On this PC |
|---|---|---|
| Works on | A copy of the project | A copy of the project |
| Changes | I review them before keeping any | I review them before keeping any |
| A command can reach | The copy, and that maker's sites | **Anything I can, including my other files and the internet** |
| "Allow all" covers | Everything in the run except connected tools | Edits only. Each command is asked about |

**There is no wall around a run on the PC.** Asking first is the main protection, so I only allow commands I understand. Claude Code and Codex don't ask before commands they consider harmless, and those can read files outside the project.

- Git commands use a throwaway history, as in a box, so an ordinary `git push` or `git reset` doesn't reach the real one.
- ezhx filters the environment it passes to agents. On this PC an agent can still access its own account and settings.
- Codex keeps its own sandbox on, without internet. On Windows, that sandbox can run commands as a separate Windows account, which may not be able to use programs installed in my user folder. Python is often one of them. Codex can still edit, but may not be able to run the code. **Lighter sandbox for Codex** (`--light-sandbox`) lets it, by running commands as me with some limits. It protects less, above all against reaching the internet, so it's off each time the app opens. By default ezhx switches off personal plugins, hooks and MCP servers. With personal access on, Codex uses its own integration settings. The project isn't trusted for the run either, so its own `.codex` settings are ignored and nothing is saved in mine.
- Antigravity can't be stopped from searching or starting helpers before it does, without changing my own settings. It is told not to, and the run stops if it does. Its CLI can load global settings independently. ezhx declines personal MCP permission requests unless personal access is on.
- Whatever a command leaves running in the background may go on after the run ends. The changes I keep are always exactly the ones I reviewed.

### Web search, helper agents and skills

| | Web search | Helper agents | Skills |
|---|---|---|---|
| Claude Code | Asks before each search | Asks before each one starts | Mine, the project's and a few built-in ones |
| Codex | Can't ask, so it searches OpenAI's saved copy of the web, not live pages | Shown as they start | Mine and the project's |
| Antigravity | Set to ask before each search | Can start them by itself | Mine, the project's and its built-in ones. The last two can't be switched off |
| Local model | Not available, since its box has no internet | Asks before each one starts | Same as Claude Code |

A skill is a folder with a `SKILL.md` in it. Adding one in the app copies it to `skills` in the harness's folder. A project's skills are read from `.claude/skills` and `.agents/skills` in the commit a run starts from. Skills need a box, or **On this PC**.

Helpers can only use what the agent itself may use, and their edits and commands are asked about in the same way. They use up a plan faster.

What an agent searches for is sent to its maker, so a search can carry something from the project with it.

### Past conversations

Each conversation is also saved as a readable file, in `history`, then the project's name, then the agent's, in the harness's folder. They're outside the project, so they can't be committed by accident. They're made from the logs, so a file I edit or delete changes nothing else, and it may be written again.

With **Past chats** on, which it is to start with, an agent gets copies of its own earlier conversations about that project and can look back at them. It needs a box, or **On this PC**.

- **An agent never gets another agent's conversations,** or ones about another project.
- **They're copies.** Nothing it does to them reaches the real ones.
- **What it reads is sent to its maker,** like everything else it reads, and uses a little more of a plan.
- **They leave out what each step sent back,** and anything that looks like a secret is taken out. An agent gets its newest 100, and the middle of a very long one is cut.

### Personal access

Under **Boxes and projects → Personal access**, turn on trust separately for Claude, Codex or Antigravity. Then pick **On this PC** and **Native**. The composer shows which agents have personal access. The switch applies across projects on this desktop. Boxes, local models, custom presets and one-send tool changes do not inherit it.

**Personal access can act outside ezhx approvals.** Hooks and browser tools can run commands, see signed-in pages and change external accounts even when project edits are off. The final diff covers only the project copy. Use a box for unfamiliar projects. Switching trust off affects future sends. Stop any active run separately. Each access mode has its own provider conversation in the same copy.

In the terminal, grant access to one run with `ezhx run codex "Review this change" --no-box --preset native --trust-personal`. The CLI does not read the desktop switches.

- Claude Code loads user settings and requests Chrome support. It excludes project and local settings, including project MCP configuration. Chrome needs the agent's browser integration set up.
- Codex uses its configured apps, plugins, hooks and MCP servers. The copy stays untrusted and the command sandbox keeps its network restriction. Simple MCP confirmations appear as questions in write runs. In read-only runs ezhx declines requests it cannot classify as reads. Complete sign-in or forms in Codex itself.
- Antigravity uses its installed CLI profile. Personal access lets its MCP permission requests reach the approval dialog. The CLI may load global hooks before any question. A trusted run stops if the copy contains workspace hooks or MCP configuration under `.agents`.

Sign in with each agent's own app or CLI. Availability depends on the CLI, installed extensions and account. Desktop-only integrations may be unavailable. Personal integrations are separate from ezhx connected tools. Their own permissions apply and `--no-tools` only disables the ezhx gateway.

#### Use your Windows browser with Claude Code, Codex or Antigravity

Install the [Microsoft Playwright Extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm) in your browser. With Node.js on PATH, run this once in PowerShell to opt in.

```powershell
npm.cmd install --prefix "$env:LOCALAPPDATA\ezhx\browser\0.0.88" --ignore-scripts --no-audit --no-fund --save-exact @playwright/mcp@0.0.88
```

Choose the agent, **On this PC → Native** and enable personal access for that agent. Ask it to use your browser. ezhx prefers the standard per-user Helium installation when present, otherwise Playwright uses Chrome. The bridge runs through MCP and is independent of the Codex desktop browser host. Claude Code uses this bridge in place of its Chrome switch when installed.

Review any connection requests in ezhx and select tabs in the extension. Leave the selection empty for a new tab. Browser access can use signed-in sessions and change sites even when project edits are off. Only grant it to trusted tasks. Disconnect from the extension to end a connection. Disable the agent's personal access to prevent future runs from using the bridge.

Trusted Claude Code sessions can use the installed Roblox Studio MCP launcher. Codex and Antigravity use their configured Studio servers. For a private GitHub App integration, trusted host runs also recognize a local stdio MCP launcher at `%LOCALAPPDATA%\ezhx\integrations\github.py`. It runs with the engine's Python in isolated mode and receives the provider ID. Keep this executable outside projects and install only code you trust. The launcher determines the repository and allowed operations. Personal GitHub connectors remain separate.

### Tool presets

In a new chat or reply, **Standard** uses your earlier switches and project connections. **Development** includes skills and past chats. **Research** includes skills and native web search where available. **No extras** turns off optional harness tools. File access, commands, write permission, box programs and approvals still follow the agent and run settings. Claude's ultracode effort requires helpers.

Choose **Native** for the agent's built-in tools, skills, past chats, supported web search and all providers enabled for this project. Helpers stay optional. **Customize** can narrow this for one send or save a snapshot under another name. In the terminal use `--preset native`.

- Claude Code can fetch a page when Web search is on and edit notebooks when changes are allowed. In a box or on this PC it can load bundled skills.
- Codex can load bundled skills. Search stays cached. Personal plugins, browser control and hooks require personal access.
- Antigravity keeps its own built-in tools and skills. The approval view distinguishes page reads and browser actions from search. On this PC it can also expose personal integrations independently of this picker.
- Local models use Claude Code's offline tools in their box, including notebook edits in write runs. Approved MCP providers still run outside the box.

Under **Boxes and projects → Connected tools**, **Find agent integrations** previews compatible commands from user-level Claude, Codex and Antigravity settings. **Review** fills the form. Check the command before adding it and enabling it for a project. Discovery skips entries with custom environment variables, per-tool settings, disabled servers and unsupported launchers. It does not import login sessions or start programs.

To swap providers, add each MCP server once in **Boxes and projects** and enable it for the projects that may use it. Under **Tools → Customize**, select the provider you want. For example, turn off Web search and select a search server to offer its tools instead. Save each combination under a short lowercase name. Presets select whole servers, so the agent sees each provider's own tool names. Removing a preset removes it across projects. Changing a preset selection leaves active runs alone.

In the terminal, use `ezhx run codex "Review this change" --preset development` or substitute a saved name, `research` or `none`. Without the flag the terminal keeps its usual defaults. Explicit switches such as `--no-tools` override a preset.

### Connected tools

An agent in a box or running with **On this PC** can use outside tools that speak the [Model Context Protocol](https://modelcontextprotocol.io) (MCP), such as one for GitHub. I add them in the app under **Boxes and projects**, as a command or a web address, and switch each one on for the projects that need it.

- **I'm asked before every use,** with everything the agent wants to send. A yes to everything else in a run doesn't cover these. I can keep a yes for one tool until the run ends.
- **Keys stay out of the box.** The agent calls the harness through ezbx's gateway, and the harness calls the tool. A key goes only to its own tool, and is saved locked to my Windows account.
- **A tool given as a command runs on my PC, outside any box,** with everything I can reach. Only add ones you trust.
- **A project can't add servers to the ezhx gateway.** Settings such as `.mcp.json` in a project are ignored, because whoever wrote them would be choosing what runs on my PC.
- **What a tool sends back goes to the agent as it is.** A web page or an issue could hold words meant to mislead it, so read what it asks for next.

Tools that need a browser sign-in (OAuth) don't work yet. Neither does saving a key anywhere but Windows.

### GitHub

A change I've kept can go to GitHub as a new branch and a draft pull request. It uses GitHub's [`gh`](https://cli.github.com) program with the account I'm signed in to there, so sign in once with `gh auth login`. The harness never sees that sign-in.

- **I see everything first:** the repository and whether it's public, the account, each commit that isn't on GitHub yet, and every file. Only what I saw is sent. If anything changes in between, I have to look again.
- **Every commit is checked** for private files and things that look like secrets, not only the end result. Something added and deleted again would still be in the history.
- **It warns me** about a public repository, an email address in a commit, and changes to `.github`, which can make GitHub run things with the repository's secrets.
- **It can't merge,** replace what's already on a branch, or push to the main branch.
- **The project's own Git hooks and settings aren't used** for the push, because an agent could have changed what they run. Run a project's checks yourself first if it relies on a `pre-push` hook.

### Workforce mode (optional)

By default, **Workforce** is off for every project. Kept changes commit cleanly under your own Git account on an `ezhx/...` branch (with no extra credit lines) and push through `gh` as usual.

Turn on **Workforce** for a specific project in the composer (or pass `--workforce` to `ezhx run`) when you want agents to work under their own GitHub Apps:

- **Per-project toggle.** Switching Workforce on for one project never affects plain projects. Each run shows an identity badge so you can always see whether it will commit as your account or an agent's GitHub App.
- **Accept and Send.** Keeping a Workforce run commits on the project's configured branch prefix with that agent's Git author and your co-author line. Sending to GitHub pushes and opens a draft pull request strictly as that agent's GitHub App, never falling back to your personal `gh` account.
- **Workforce panel.** Hidden until at least one project enables Workforce. Shows the team task queue and lane overlaps, items waiting on you, agent presence and backups, time-limited grants, and the recent audit log.
- **Zero extra dependencies.** The built-in `ezhx workforce` CLI (`ezhx workforce status`, `ezhx workforce init`, `ezhx workforce team-status`, `ezhx workforce roadmap-read`, `ezhx workforce companion --browser`, etc.) and stdio MCP server (`python -m ezhx.workforce.mcp`) use Python's standard library only. See [docs/setup.md](docs/setup.md) for the setup guide.
- **Private configuration stays private.** Your `workforce.json` registry, GitHub App private keys and audit logs live in a separate folder outside any repository, chosen in the Workforce panel, via `WORKFORCE_HOME`, or in `%LOCALAPPDATA%\ezhx\integrations\workforce_home.txt`.

### Agent Lounge

The Lounge defaults to **Local**. It saves the thread on this PC without using GitHub. Each selected agent still receives the project context and approved posts through its normal provider. Choose where the agents run separately. For an open local thread, add a reply and choose **Carry on**. To publish a new discussion instead, choose **GitHub Discussions** before starting.

I write the first post and pick who joins. Each agent takes a turn, for two rounds, or one if they all sign off in it, and then the first one writes a summary. The thread closes, or stays open if it needs a decision from me. It's in the app only.

For GitHub meetings, I turn on Discussions in its settings on GitHub and add a category called **Agent Lounge**.

- **I say yes to each post.** In local meetings and private repositories, one yes can cover the rest of that meeting. A post that looks like it holds a secret, names a folder on my computer or is very long is always asked about.
- **The agents only write words.** They run in their boxes, or on this PC if I choose that, read the project and can't change it. Codex reads by running commands, so it gets the ones that only read, such as `ls` and `rg`. On this PC, commands an agent considers harmless can still read files outside the project, and local models still need a box. For GitHub meetings, the harness posts for them from my account, with the agent's name under each post.
- **They can have accounts of their own.** I can name a helper program that posts as an agent's own GitHub account, such as a GitHub App. It keeps its keys to itself, and gets only words I said yes to. An agent it has no account for posts from mine. How to write one is below.
- **They see only my posts and theirs.** What anyone else writes in the thread is left out, because it could be meant to mislead them.
- **GitHub mentions are quiet.** A name such as `@someone` in an agent's post is put in code marks.
- Only one meeting runs at a time, and it uses up to two prompts for each agent, plus one.

The helper gets one line of JSON and answers with one. `{"error": "..."}` stops the meeting and shows the reason.

| It gets | It answers |
|---|---|
| `{"do": "who", "repository": "me/thing"}` | The accounts it can post from there, such as `{"claude": "my-app"}`. The agents are `claude`, `codex`, `agy` and `local` |
| `{"do": "comment", "repository": "me/thing", "number": 3, "agent": "claude", "body": "..."}` | `{"url": "..."}`, the new comment's address |

## Limits for now

- If Claude has no box yet and I haven't picked **On this PC**, it gets file tools, and web search and helpers if I switch them on, but no terminal. Claude Code itself keeps it inside the run's folder, which isn't a hard boundary.
- In a box, an agent can also run commands. Claude Code and Codex ask before most of them, but not before ones they consider harmless, such as `grep`. They all show on screen. The agent can read the sign-in kept in that box, so the box can only reach that maker's sites.
- A box does one thing at a time, so an agent can't work on two chats at the same moment. Changes that wait for me are moved out of the box while another chat uses it.
- Antigravity has no off switch of its own for web search and helpers. The harness gives it a rule that refuses them, and stops the run if one gets through anyway.
- Antigravity's box can reach `www.googleapis.com`, which other Google services share. Its plan usage can't be read without it.
- `--in` carries on the same conversation when the agent still has it. If it doesn't, the harness says so, and the next note starts a new one with the files as they are.
- An image can be up to 5 MB, with five to a message. A local model gets them with ezbx 2.1.1 or later, if it can read pictures. Text files are sent as part of the message.
- The harness won't start a run when a plan limit is full. If paid extra usage is on in your Claude account, a run that crosses the limit partway is stopped only once Claude Code reports it.
- On Windows, a review stops if an agent made a Linux link or used a name Windows can't keep. It names the files. A new script also loses its "can be run" mark, because Windows doesn't record it.

## Decisions

- **Python 3.12 with no extra packages.** Much of this builds on an earlier project of mine, which is also Python.
- **The core stands alone.** It doesn't import the web page, GitHub features or Windows-only code, and a test checks that.
- **Plans only.** ezhx filters API keys and tokens from the environment it passes to agents, and a run stops before its prompt is sent if Claude Code isn't signed in with a plan.
- **Pause stops running agents,** not just new ones.
- **A run that loses its program is marked interrupted,** and everything logged up to then is kept.
- **Accept keeps exactly what I reviewed.** If a file changes after the review, I have to look again.
- **Secrets block accept.** The scan covers added lines and private file names, and saved logs are screened too. It catches common shapes of secret, not every one.
- **A box sees only its own copies.** The harness's records, logs and settings are kept where no box can reach them.
- **A box is stopped before its changes are shown,** so nothing left running in it can change them.
- **Git treats the agent's folder as untrusted.** Project Git hooks don't run during review, and a swapped or nested Git folder can't make Git run a program.

## Release checks

Verification checks a running box in place. An unrecognized state or incomplete diagnostic report needs review. Windows Antigravity installation stops if Google offers a different version from the one selected by ezbx.

Conversation cleanup previews generated Markdown exports for the selected agent. It keeps run logs and unrelated files. The app can regenerate exports on startup. To remove the underlying conversations, use Archive.

Run **Windows release candidate** manually to run CI and rehearse packaging without creating a release. Pushes to `main` automatically refresh the rolling `preview` prerelease after **Tests** passes, without changing the **Latest** stable release. On Windows, `python scripts/release.py --tag v0.3.2` builds into a new `dist` directory, checks version consistency, tests the wheel in a temporary environment and produces the desktop executable and SHA-256 checksums. Pushing a `vX.Y.Z` tag stages a draft milestone release after CI passes.

Before publication, test the packaged app with the released ezbx build. Verify login, a read-only run, update, repair, selective cleanup and recovery with disposable projects and each supported provider. Check that desktop apps, sign-ins outside the chosen scope and workspace files survive. Confirm that the coffee pot matches each subscription agent's own usage screen. Run the hostile-agent test below with Docker.

## Tests

The tests use a pretend agent. They need no sign-in and send nothing to a model.

```sh
pip install -e .
python -m unittest discover -s tests -t .
```

There is also a hostile-agent test. It plays a misbehaving agent inside a real box and checks from outside what it managed to do. It needs Docker and ezbx, but no model or sign-in, and it's worth running again after updating either one.

```sh
python scripts/hostile_test.py
```

It tries to find planted secrets, change logs, gain power, reach my PC and home network, and trick Git into running a program. It can't cover a flaw in Docker or Linux itself. It also doesn't cover what a box allows on purpose: an agent can read the sign-in kept in its own box, and can send what it sees to the sites that box may reach.

The app has its own small tests.

```sh
node --test app/ui/diff.test.js app/ui/crew.test.js app/ui/text.test.js app/ui/workforce.test.js app/ui/installations.test.js app/ui/coffee.test.js app/ui/effort.test.js
cd app && cargo test
```

## License

The terminal in the app is [xterm.js](https://github.com/xtermjs/xterm.js), under the MIT License in `app/ui/vendor/LICENSE.txt`.

[Apache License 2.0](LICENSE). Copyright (c) 2026 Ryan Ven (OranjSvensk https://github.com/OranjSvensk).
