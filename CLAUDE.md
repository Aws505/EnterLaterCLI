# CLAUDE.md — enterLater CLI

AI coding agent guide for this project.
This file is symlinked as `AGENTS.md` for compatibility with other agent frameworks.

---

## Project purpose

**enterLater** is the headless, CLI-only counterpart to [EnterLater](../EnterLater/),
which is a desktop GUI tool. This version targets Linux systems without a display
(servers, Raspberry Pi headless setups, SSH sessions, tmux-only workflows).

Core behaviour: schedule an Enter keystroke (or text + Enter) to be sent to a
tmux pane, screen session, or process stdin at a specific time of day or after a
relative delay. This is useful for auto-submitting prompts, triggering workflows,
or sending input to interactive programs at a scheduled time.

---

## Architecture

### Single-file design

Everything lives in `enterLater.py`. There are no modules to import beyond
Python stdlib. This is intentional — the tool must be installable by copying
one file.

### Worker model

When the user schedules a job (`enterLater set ...`), Python:
1. Calculates the target Unix epoch
2. Generates a small bash worker script in `~/.local/state/enterLater/job_<id>.sh`
3. Launches it in the background with `subprocess.Popen(start_new_session=True)`
4. Saves job metadata to `~/.local/state/enterLater/job_<id>.json`
5. Returns immediately

The bash worker:
```bash
while [ "$(date +%s)" -lt "<epoch>" ]; do
    sleep 30
done
<fire command>
rm -f <script_path> <json_path>   # self-cleanup
```

**Why bash, not a sleeping Python process?**
- A sleeping Python process holds ~15 MB of RAM. `bash + sleep` holds ~3 MB.
- Wall-clock polling (`date +%s` reads `CLOCK_REALTIME`) handles system
  sleep/wake correctly — identical behaviour to the GUI EnterLater.
- Python is only invoked to interact (schedule, list, cancel).

**Why 30-second polling?**
- `sleep 30` is effectively zero CPU overhead.
- Worst-case fire delay is 30 seconds, which is acceptable for this use case.
- Users needing sub-minute precision should use `at` or `systemd-run`.

### Target dispatch

Fire commands are pure bash snippets built by `_fire_cmd()`. Each target type
maps to a different command:

| Target prefix | Mechanism |
|---|---|
| `tmux:` | `tmux send-keys -lt TARGET TEXT; tmux send-keys -t TARGET Enter` |
| `screen:` | `screen -S SESSION -X stuff "TEXT"$'\015'` |
| `pid:` | `printf "%s\n" TEXT >> /proc/PID/fd/0` |

Text is always base64-encoded in the worker script to handle arbitrary content
(special characters, quotes, spaces) without shell escaping issues:
```bash
_T=$(printf "%s" "<base64>" | base64 -d)
tmux send-keys -lt session "$_T"
```

### Job state

State files live in `~/.local/state/enterLater/` (XDG_STATE_HOME):

```
job_<id>.json    — metadata (pid, target_time, target, text, label)
job_<id>.sh      — the bash worker script
enterLater.log   — worker stdout/stderr appended here
```

`_list_jobs()` scans `.json` files, checks if the worker PID is alive **and** that
the cmdline contains `job_<id>` (prevents false positives after PID reuse on reboot),
and cleans up stale entries automatically.

### Config

`~/.config/enterLater/config.ini` — INI format, `[defaults]` section.
Currently supports one key: `target` (default: `auto`).
CLI flags always override config.

---

## Key functions

| Function | Purpose |
|---|---|
| `parse_time(s)` | Parse time string to `datetime`. Handles absolute (24h, 12h) and relative (+Xm/+Xh). |
| `detect_target()` | Read `$TMUX` / `$STY` to infer current pane/session. |
| `resolve_target(raw)` | Handle `auto` and `proc:name` (interactive picker). |
| `_pick_process(name)` | `pgrep -a name` + numbered interactive menu. Returns `pid:NNN`. |
| `validate_target(t)` | Check tool availability and format validity before launching. |
| `_fire_cmd(target, text)` | Build bash snippet for the target type. |
| `_build_worker(...)` | Assemble the complete bash worker script. |
| `_worker_alive(pid, job_id)` | Check `/proc/PID/cmdline` for the job ID to survive PID reuse. |
| `_list_jobs()` | Scan state dir, prune dead jobs, return live list. |
| `_do_cancel(job_id)` | Kill process group + delete state files. Supports ID prefix match. |

---

## Adding a new target type

1. Add detection/resolution logic in `resolve_target()` if the type needs special
   handling (like `proc:name` does).
2. Add a validation branch in `validate_target()`.
3. Add a branch in `_fire_cmd()` that returns a bash snippet.
4. Update the epilog in `main()` and the README.

The bash snippet in `_fire_cmd()` must:
- Be a valid bash fragment (not a full script)
- Handle text via `$_T` if `has_text` is True (text is already base64-decoded
  into `_T` before the snippet runs — keep this convention)
- Exit non-zero on failure (so the log captures it)

---

## Adding a new time format

Add a new `re.fullmatch(...)` branch in `parse_time()`. Must return a
`datetime.datetime` object in the local timezone. If the time is in the past,
advance it to the next valid occurrence (see how the 12h/24h branches work).

---

## Coding conventions

- **No external Python deps.** stdlib only. Do not add `pip install` requirements.
- **No type annotations** in function signatures — keeps compatibility with Python 3.8.
  Use docstrings instead.
- **`sys.exit(message)`** for user-facing fatal errors (prints message to stderr,
  exits 1). Do not raise exceptions for expected error conditions.
- **`shlex.quote()`** whenever a Python string is embedded in a bash snippet.
- **Base64 for arbitrary text** in bash — never try to escape user text with
  backslashes or quotes.
- Keep functions short. If a function exceeds ~30 lines, consider splitting.

---

## Testing

There is no automated test suite. Smoke-test with:

```bash
# Verify environment detection
enterLater status

# Immediate fire test (safe — just sends Enter to a pane)
enterLater test --target tmux:mysession

# Schedule a job 1 minute out and watch the log
enterLater set +1m --label smoke-test
tail -f ~/.local/state/enterLater/enterLater.log

# Verify list and cancel
enterLater list
enterLater cancel --all
```

For `pid:` / `proc:` targets, use a disposable `cat` or `read` process:
```bash
read -p "waiting: " VAR &
READ_PID=$!
enterLater set +1m --target pid:$READ_PID --text "hello"
```

---

## File structure

```
EnterLaterCLI/
├── enterLater.py        Main script — install this as the binary
├── install.sh           User-local installer (no root needed)
├── config.example.ini   Template for ~/.config/enterLater/config.ini
├── CLAUDE.md            This file — AI agent guide
├── AGENTS.md            Symlink → CLAUDE.md
├── README.md            User-facing documentation
└── LICENSE              MIT
```

---

## Related project

`../EnterLater/EnterLater.py` — the GUI counterpart. Uses xdotool to send
keystrokes to X11 windows. GUI-only (Tkinter + pystray). Not headless-compatible.
