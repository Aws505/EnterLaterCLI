# enterLater CLI

_Schedule Enter (or text+Enter) into tmux/screen/process stdin at a set time._

Headless, CLI-only counterpart to [EnterLater](../EnterLater/) (the desktop GUI version).
Designed for Linux systems without a display — servers, Raspberry Pi, SSH sessions,
tmux-heavy workflows.

---

## What it does

You specify a **time** and a **target terminal session or process**, and enterLater sends
a keystroke there when the time arrives. The background worker is a minimal bash script
(~3 MB, zero CPU overhead). Python is only invoked to schedule, list, or cancel jobs.

Good for:
- Auto-submitting a prompt to an AI CLI at a set time
- Triggering a `make` or `git pull` in a tmux pane overnight
- Sending Enter to an interactive process waiting on user input
- Any "fire and forget" input injection to a terminal session

---

## Requirements

- Python 3.8+
- `bash`, `base64`, `pgrep` (standard on any Linux)
- `tmux` and/or `screen` depending on which targets you use

No Python packages beyond stdlib. No `pip install` needed.

---

## Installation

```bash
git clone <repo-url> EnterLaterCLI
cd EnterLaterCLI
./install.sh
```

The installer copies `enterLater.py` to `~/.local/bin/enterLater` and installs an
example config to `~/.config/enterLater/config.ini`. No root required.

If `~/.local/bin` is not in your PATH, the installer will tell you how to add it.

### Manual install

```bash
cp enterLater.py ~/.local/bin/enterLater
chmod +x ~/.local/bin/enterLater
```

---

## Quick start

```bash
# Check environment and tool availability
enterLater status

# Send Enter to the current tmux pane in 30 minutes
enterLater set +30m

# Send text+Enter to a named tmux session at 10:30 PM
enterLater set "10:30 PM" --text "git pull" --target tmux:main

# List all scheduled jobs
enterLater list

# Cancel a job by ID (prefix is fine)
enterLater cancel ab12

# Cancel everything
enterLater cancel --all

# Test a target fires correctly right now
enterLater test --target tmux:main
```

---

## Command reference

### `enterLater set <time> [options]`

Schedule a job.

| Flag | Description |
|---|---|
| `--text TEXT`, `-t TEXT` | Text to type before Enter. Omit to send bare Enter. |
| `--target TARGET` | Where to send input (see Target formats). Default: `auto`. |
| `--label LABEL`, `-l LABEL` | Human-readable name shown in `list`. |

### `enterLater list` / `ls`

List all pending jobs with ID, label, fire time, countdown, target, and input.

### `enterLater cancel [ID]` / `rm [ID]`

Cancel a job. ID prefix match is supported (e.g. `cancel ab12` matches `ab12cd34`).

| Flag | Description |
|---|---|
| `--all` | Cancel all pending jobs. |

### `enterLater status`

Show environment info: detected target, TMUX/STY variables, tool availability, active job count.

### `enterLater test`

Fire to a target immediately (no scheduling). Useful for verifying a target before committing to a schedule.

| Flag | Description |
|---|---|
| `--target TARGET` | Target to test. Default: `auto`. |
| `--text TEXT`, `-t TEXT` | Text to send. |

---

## Time formats

| Format | Example | Meaning |
|---|---|---|
| 24-hour | `22:30` | Today at 22:30 (or tomorrow if already past) |
| 12-hour | `10:30 PM` | Today at 10:30 PM (space before AM/PM optional) |
| Relative minutes | `+30m` | In 30 minutes |
| Relative hours | `+2h` | In 2 hours |
| Combined | `+1h30m` | In 1 hour 30 minutes |

---

## Target formats

| Format | Description |
|---|---|
| `auto` | Auto-detect from `$TMUX` or `$STY` environment (default) |
| `tmux:<session>` | Active window/pane of the named tmux session |
| `tmux:<session>:<win>.<pane>` | Specific pane, e.g. `tmux:main:0.0` |
| `screen:<session>` | GNU screen session by name |
| `pid:<n>` | Write directly to `/proc/<n>/fd/0` (process stdin) |
| `proc:<name>` | Find by process name; shows interactive picker if multiple match |

### `proc:<name>` picker

If multiple processes match the name, you get a numbered menu:

```
  Multiple processes match 'python3':
  1)  PID 1842    python3 train.py --epochs 100
  2)  PID 2301    python3 server.py
  3)  PID 4455    python3 -i

  Select [1-3]:
```

Only processes you own are shown. Requires `pgrep`.

---

## Configuration

`~/.config/enterLater/config.ini` — created from `config.example.ini` on install.

```ini
[defaults]
# Default target when --target is not specified
target = auto

# Hard-code a tmux session as default:
# target = tmux:main
```

CLI flags always override config values.

---

## How it works

When you run `enterLater set ...`:

1. Python parses the time and target, resolves any interactive selections
2. A bash worker script is written to `~/.local/state/enterLater/job_<id>.sh`
3. The worker is launched in the background (`start_new_session=True`, detached from your terminal)
4. Python saves job metadata to `~/.local/state/enterLater/job_<id>.json` and exits

The bash worker polls wall-clock time every 30 seconds:

```bash
while [ "$(date +%s)" -lt "<target_epoch>" ]; do
    sleep 30
done
# fire the target command
```

Using `date +%s` (which reads `CLOCK_REALTIME`) means the alarm fires correctly
after system sleep/wake — the same property as the GUI EnterLater. Worst-case
latency is 30 seconds past the scheduled time.

After firing, the worker appends to the log and self-deletes its script and JSON files.

**Worker footprint:** ~3 MB RAM (bash process), ~0% CPU.

### Log file

All worker activity is logged to `~/.local/state/enterLater/enterLater.log`:

```
2026-03-24 22:29:01  job ab12cd34: worker started (target epoch 1742857800)
2026-03-24 22:30:02  job ab12cd34: firing
2026-03-24 22:30:02  job ab12cd34: done (exit 0)
```

---

## Troubleshooting

### `auto` target not detected

You must run enterLater **from within a tmux or screen session**. The `$TMUX` and
`$STY` environment variables are set by tmux/screen and used for detection.
If running over SSH, start a tmux session first.

### tmux: `send-keys` has no effect

Verify the session name: `tmux list-sessions`. Test immediately with:
```bash
enterLater test --target tmux:<your-session>
```

### `proc:name` — permission denied writing to stdin

You can only write to processes you own. Check ownership with `ps aux | grep <name>`.

### Job not firing

Check the log:
```bash
tail -f ~/.local/state/enterLater/enterLater.log
```

Verify the worker is still running:
```bash
enterLater list
ps aux | grep enterLater
```

---

## Project structure

```
EnterLaterCLI/
├── enterLater.py        Main script (install as binary)
├── install.sh           User-local installer
├── config.example.ini   Config template
├── CLAUDE.md            AI agent guide
├── AGENTS.md            Symlink → CLAUDE.md
├── README.md            This file
└── LICENSE              MIT
```

State at runtime:
```
~/.config/enterLater/config.ini
~/.local/state/enterLater/
    job_<id>.json        job metadata
    job_<id>.sh          bash worker (deleted after firing)
    enterLater.log       combined worker log
```

---

## License

MIT — see [LICENSE](LICENSE).

Copyright (c) 2025 Aws505
