#!/usr/bin/env python3
"""
enterLater — Schedule Enter (or text+Enter) into tmux/screen/process at a set time.

Headless, CLI-only. Zero Python dependencies beyond stdlib.
The background worker is a minimal bash script (~3 MB, no CPU overhead).
Wall-clock polling means the alarm fires correctly after system sleep/wake.
"""

import argparse
import base64
import configparser
import datetime
import json
import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
from pathlib import Path

VERSION  = "1.0.0"
APP_NAME = "enterLater"

_HOME       = Path.home()
CONFIG_DIR  = Path(os.environ.get('XDG_CONFIG_HOME',  str(_HOME / '.config')))          / APP_NAME
STATE_DIR   = Path(os.environ.get('XDG_STATE_HOME',   str(_HOME / '.local' / 'state'))) / APP_NAME
CONFIG_FILE = CONFIG_DIR / 'config.ini'
LOG_FILE    = STATE_DIR  / 'enterLater.log'


# ─── Setup ────────────────────────────────────────────────────────────────────

def _ensure_dirs():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def _load_config():
    cfg = configparser.ConfigParser()
    cfg['defaults'] = {'target': 'auto'}
    if CONFIG_FILE.exists():
        cfg.read(CONFIG_FILE)
    return cfg


# ─── Time parsing ─────────────────────────────────────────────────────────────

def parse_time(s):
    """Parse time string → next datetime occurrence.

    Formats: HH:MM | H:MM AM/PM | +Xm | +Xh | +XhYm | +Xs (combinations OK)
    """
    s = s.strip()
    now = datetime.datetime.now()

    # Relative: +30m, +2h, +1h30m, +90s
    m = re.fullmatch(r'\+(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?', s)
    if m:
        total = int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
        if total == 0:
            raise ValueError("Relative offset must be non-zero (e.g. +30m, +1h, +1h30m).")
        return now + datetime.timedelta(seconds=total)

    # 12-hour: "10:30 PM" or "10:30PM"
    m = re.fullmatch(r'(\d{1,2}):(\d{2})\s*(AM|PM)', s, re.IGNORECASE)
    if m:
        h, mins, ap = int(m.group(1)), int(m.group(2)), m.group(3).upper()
        if not (1 <= h <= 12 and 0 <= mins <= 59):
            raise ValueError(f"Invalid 12-hour time: {s!r}")
        if ap == 'PM' and h != 12:
            h += 12
        elif ap == 'AM' and h == 12:
            h = 0
        t = now.replace(hour=h, minute=mins, second=0, microsecond=0)
        return t if t > now else t + datetime.timedelta(days=1)

    # 24-hour: "22:30"
    m = re.fullmatch(r'(\d{1,2}):(\d{2})', s)
    if m:
        h, mins = int(m.group(1)), int(m.group(2))
        if not (0 <= h <= 23 and 0 <= mins <= 59):
            raise ValueError(f"Invalid 24-hour time: {s!r}")
        t = now.replace(hour=h, minute=mins, second=0, microsecond=0)
        return t if t > now else t + datetime.timedelta(days=1)

    raise ValueError(
        f"Cannot parse {s!r}. Use HH:MM, H:MM AM/PM, or +Xm / +Xh / +XhYm."
    )


# ─── Target resolution ────────────────────────────────────────────────────────

def detect_target():
    """Auto-detect target from current shell environment. Returns string or None."""
    if os.environ.get('TMUX'):
        r = subprocess.run(
            ['tmux', 'display-message', '-p',
             '#{session_name}:#{window_index}.#{pane_index}'],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            return 'tmux:' + r.stdout.strip()
    if os.environ.get('STY'):
        return 'screen:' + os.environ['STY']
    return None


def _pick_process(name):
    """Interactive picker for processes matching name. Returns 'pid:NNN' or exits."""
    r = subprocess.run(['pgrep', '-a', name], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        sys.exit(f"No running processes found matching '{name}'.")

    entries = []
    for line in r.stdout.strip().splitlines():
        parts = line.split(None, 1)
        pid = parts[0]
        cmd = parts[1] if len(parts) > 1 else '(no cmdline)'
        entries.append((pid, cmd))

    if len(entries) == 1:
        pid, cmd = entries[0]
        print(f"  Matched: PID {pid}  {cmd}")
        return f'pid:{pid}'

    print(f"\n  Multiple processes match '{name}':")
    for i, (pid, cmd) in enumerate(entries, 1):
        display = cmd if len(cmd) <= 64 else cmd[:61] + '...'
        print(f"  {i})  PID {pid:<7} {display}")

    while True:
        try:
            raw = input(f"\n  Select [1-{len(entries)}]: ").strip()
            idx = int(raw) - 1
            if 0 <= idx < len(entries):
                return f'pid:{entries[idx][0]}'
            print(f"  Enter a number between 1 and {len(entries)}.")
        except ValueError:
            print("  Please enter a number.")
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nCancelled.")


def resolve_target(raw):
    """Resolve 'auto' and 'proc:name' to a concrete target string."""
    if raw in ('auto', None):
        t = detect_target()
        if not t:
            sys.exit(
                "Could not auto-detect target — not inside tmux or screen.\n"
                "Specify --target explicitly (e.g. --target tmux:mysession)."
            )
        return t
    if raw.startswith('proc:'):
        return _pick_process(raw[5:])
    return raw


def _tool_ok(name):
    return subprocess.run(['which', name], capture_output=True).returncode == 0


def validate_target(target):
    """Return (ok, error_message)."""
    if target.startswith('tmux:'):
        if not _tool_ok('tmux'):
            return False, "tmux not found in PATH."
    elif target.startswith('screen:'):
        if not _tool_ok('screen'):
            return False, "screen not found in PATH."
    elif target.startswith('pid:'):
        try:
            int(target[4:])
        except ValueError:
            return False, f"Invalid PID in '{target}'."
    else:
        return False, (
            f"Unknown target type '{target}'. "
            "Use tmux:<s>, screen:<s>, pid:<n>, or proc:<name>."
        )
    return True, ''


# ─── Worker script generation ─────────────────────────────────────────────────

def _fire_cmd(target, text):
    """Return bash snippet that sends input to the target."""
    has_text = bool(text)

    if target.startswith('tmux:'):
        t = shlex.quote(target[5:])
        if has_text:
            b64 = base64.b64encode(text.encode()).decode()
            # -l flag treats input as literal (not key names)
            return (
                f'_T=$(printf "%s" "{b64}" | base64 -d)\n'
                f'tmux send-keys -lt {t} "$_T"\n'
                f'tmux send-keys -t {t} Enter'
            )
        return f'tmux send-keys -t {t} Enter'

    if target.startswith('screen:'):
        sess = shlex.quote(target[7:])
        if has_text:
            b64 = base64.b64encode(text.encode()).decode()
            return (
                f'_T=$(printf "%s" "{b64}" | base64 -d)\n'
                f'screen -S {sess} -X stuff "${{_T}}"$\'\\015\''
            )
        return f"screen -S {sess} -X stuff $'\\015'"

    if target.startswith('pid:'):
        pid = target[4:]
        if has_text:
            b64 = base64.b64encode(text.encode()).decode()
            return (
                f'_T=$(printf "%s" "{b64}" | base64 -d)\n'
                f'printf "%s\\n" "$_T" >> /proc/{pid}/fd/0'
            )
        return f'printf "\\n" >> /proc/{pid}/fd/0'

    raise ValueError(f"Cannot build fire command for target '{target}'")


def _build_worker(job_id, target_epoch, fire_cmd, script_path, json_path):
    sp = shlex.quote(str(script_path))
    jp = shlex.quote(str(json_path))
    lp = shlex.quote(str(LOG_FILE))
    return f"""#!/bin/bash
# enterLater worker — job {job_id}  (auto-generated)
exec >> {lp} 2>&1
echo "[$(date '+%Y-%m-%d %H:%M:%S')] job {job_id}: worker started (target epoch {target_epoch})"
while [ "$(date +%s)" -lt "{target_epoch}" ]; do
    sleep 30
done
echo "[$(date '+%Y-%m-%d %H:%M:%S')] job {job_id}: firing"
{fire_cmd}
_exit=$?
echo "[$(date '+%Y-%m-%d %H:%M:%S')] job {job_id}: done (exit $_exit)"
rm -f {sp} {jp}
"""


# ─── Job registry ─────────────────────────────────────────────────────────────

def _job_json(job_id):   return STATE_DIR / f"job_{job_id}.json"
def _job_script(job_id): return STATE_DIR / f"job_{job_id}.sh"


def _write_job(job_id, pid, target_time, target, text, label):
    _job_json(job_id).write_text(json.dumps({
        'id':          job_id,
        'pid':         pid,
        'target_time': target_time.isoformat(),
        'target':      target,
        'text':        text,
        'label':       label,
        'created':     datetime.datetime.now().isoformat(),
        'script':      str(_job_script(job_id)),
    }, indent=2))


def _worker_alive(pid, job_id):
    """True if pid is alive and cmdline contains this job's script name."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True   # exists but we can't check further
    try:
        cmdline = Path(f'/proc/{pid}/cmdline').read_bytes().decode(errors='replace')
        return f'job_{job_id}' in cmdline
    except Exception:
        return True


def _list_jobs():
    jobs = []
    for f in sorted(STATE_DIR.glob('job_*.json')):
        try:
            job = json.loads(f.read_text())
        except Exception:
            f.unlink(missing_ok=True)
            continue
        pid = job.get('pid')
        if pid and _worker_alive(pid, job['id']):
            jobs.append(job)
        else:
            f.unlink(missing_ok=True)
            Path(job.get('script', '')).unlink(missing_ok=True)
    return jobs


def _do_cancel(job_id):
    candidates = list(STATE_DIR.glob(f'job_{job_id}*.json'))
    if not candidates:
        print(f"Job '{job_id}' not found.")
        return
    if len(candidates) > 1:
        sys.exit(f"Ambiguous ID '{job_id}' matches {len(candidates)} jobs. Be more specific.")

    try:
        job = json.loads(candidates[0].read_text())
    except Exception:
        candidates[0].unlink(missing_ok=True)
        return

    pid = job.get('pid')
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
            print(f"Cancelled job {job['id']}  (killed PID {pid})")
        except ProcessLookupError:
            print(f"Job {job['id']}: process already gone.")
        except Exception as e:
            print(f"Warning: could not kill PID {pid}: {e}")

    candidates[0].unlink(missing_ok=True)
    Path(job.get('script', '')).unlink(missing_ok=True)


# ─── Formatting helpers ───────────────────────────────────────────────────────

def _fmt_dur(secs):
    s = max(0, int(secs))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


# ─── Commands ─────────────────────────────────────────────────────────────────

def cmd_set(args, cfg):
    try:
        fire_at = parse_time(args.time)
    except ValueError as e:
        sys.exit(f"Error: {e}")

    raw = args.target or cfg.get('defaults', 'target', fallback='auto')
    target = resolve_target(raw)

    ok, err = validate_target(target)
    if not ok:
        sys.exit(f"Error: {err}")

    text    = args.text or None
    label   = args.label or 'job'
    job_id  = secrets.token_hex(4)

    script_path = _job_script(job_id)
    json_path   = _job_json(job_id)
    epoch       = int(fire_at.timestamp())

    fire_cmd = _fire_cmd(target, text)
    script_path.write_text(_build_worker(job_id, epoch, fire_cmd, script_path, json_path))
    script_path.chmod(0o700)

    proc = subprocess.Popen(
        ['bash', str(script_path)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, close_fds=True,
    )

    _write_job(job_id, proc.pid, fire_at, target, text, label)

    remaining = (fire_at - datetime.datetime.now()).total_seconds()
    print(f"Scheduled  {job_id}  [{label}]")
    print(f"  Fire at : {fire_at.strftime('%Y-%m-%d %H:%M')}  (in {_fmt_dur(remaining)})")
    print(f"  Target  : {target}")
    print(f"  Input   : {repr(text) + ' + ' if text else ''}Enter")
    print(f"  Worker  : PID {proc.pid}  |  log: {LOG_FILE}")


def cmd_list(args, cfg):
    jobs = _list_jobs()
    if not jobs:
        print("No scheduled jobs.")
        return
    now = datetime.datetime.now()
    hdr = f"{'ID':<10}  {'Label':<16}  {'Fire at':<17}  {'In':<9}  {'Target':<28}  Input"
    print(hdr)
    print('─' * len(hdr))
    for j in sorted(jobs, key=lambda x: x['target_time']):
        t   = datetime.datetime.fromisoformat(j['target_time'])
        rem = max(0, (t - now).total_seconds())
        inp = f"{j['text']!r} + Enter" if j.get('text') else 'Enter'
        print(
            f"{j['id']:<10}  {j.get('label', ''):<16}  "
            f"{t.strftime('%Y-%m-%d %H:%M'):<17}  "
            f"{_fmt_dur(rem):<9}  "
            f"{j.get('target', ''):<28}  {inp}"
        )


def cmd_cancel(args, cfg):
    if args.all:
        jobs = _list_jobs()
        if not jobs:
            print("No jobs to cancel.")
            return
        for j in jobs:
            _do_cancel(j['id'])
        return
    if not args.job_id:
        sys.exit("Provide a job ID or use --all.")
    _do_cancel(args.job_id)


def cmd_status(args, cfg):
    jobs = _list_jobs()
    print(f"{APP_NAME} v{VERSION}")
    print(f"  Config    : {CONFIG_FILE}" + ('' if CONFIG_FILE.exists() else '  (not found — using defaults)'))
    print(f"  State dir : {STATE_DIR}")
    print(f"  Log file  : {LOG_FILE}")
    print(f"  Active    : {len(jobs)} job(s)")
    t = detect_target()
    print(f"\nEnvironment:")
    print(f"  TMUX      : {os.environ.get('TMUX', '(not set)')}")
    print(f"  STY       : {os.environ.get('STY', '(not set)')}")
    print(f"  Auto-target: {t or '(none — not inside tmux/screen)'}")
    print(f"\nTools:")
    for tool in ('tmux', 'screen', 'pgrep', 'bash', 'base64'):
        mark = 'ok' if _tool_ok(tool) else 'NOT FOUND'
        print(f"  {tool:<10} {mark}")


def cmd_test(args, cfg):
    raw = args.target or cfg.get('defaults', 'target', fallback='auto')
    target = resolve_target(raw)
    ok, err = validate_target(target)
    if not ok:
        sys.exit(f"Error: {err}")

    text = args.text or None
    print(f"Firing immediately → {target}")
    print(f"  Input: {repr(text) + ' + ' if text else ''}Enter")

    r = subprocess.run(['bash', '-c', _fire_cmd(target, text)], capture_output=True, text=True)
    if r.returncode == 0:
        print("OK")
    else:
        print(f"FAILED (exit {r.returncode})")
        if r.stderr:
            print(r.stderr.strip())
        sys.exit(1)


# ─── CLI entry point ──────────────────────────────────────────────────────────

def main():
    _ensure_dirs()
    cfg = _load_config()

    p = argparse.ArgumentParser(
        prog=APP_NAME,
        description='Schedule Enter (or text+Enter) into tmux/screen/process at a set time.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
TIME FORMATS
  22:30            24-hour absolute
  10:30 PM         12-hour absolute (space before AM/PM optional)
  +30m             in 30 minutes
  +2h              in 2 hours
  +1h30m           in 1 hour 30 minutes

TARGET FORMATS
  auto                   auto-detect from $TMUX / $STY  (default)
  tmux:<session>         active pane of named session
  tmux:<s>:<win>.<pane>  specific tmux pane
  screen:<session>       GNU screen session by name
  pid:<n>                write directly to /proc/<n>/fd/0
  proc:<name>            find by process name; interactive picker if multiple

EXAMPLES
  enterLater set "10:30 PM"
  enterLater set 22:30 --text "git pull" --label nightly
  enterLater set +30m --target tmux:main
  enterLater set +1h  --target screen:work --text "make build"
  enterLater set +2h  --target proc:python3
  enterLater list
  enterLater cancel ab12cd34
  enterLater cancel --all
  enterLater test --target tmux:main
  enterLater status
""",
    )
    p.add_argument('--version', action='version', version=f'%(prog)s {VERSION}')
    sub = p.add_subparsers(dest='command', metavar='COMMAND')
    sub.required = True

    # set
    ps = sub.add_parser('set', help='Schedule a new job')
    ps.add_argument('time',            help='When to fire (see TIME FORMATS above)')
    ps.add_argument('--text',  '-t',   metavar='TEXT',   help='Text to type before Enter (omit for bare Enter)')
    ps.add_argument('--target',        metavar='TARGET', help='Where to send input (default: auto)')
    ps.add_argument('--label', '-l',   metavar='LABEL',  help='Human-readable label for this job')
    ps.set_defaults(func=cmd_set)

    # list / ls
    pl = sub.add_parser('list', aliases=['ls'], help='List scheduled jobs')
    pl.set_defaults(func=cmd_list)

    # cancel / rm
    pc = sub.add_parser('cancel', aliases=['rm'], help='Cancel one or all jobs')
    pc.add_argument('job_id', nargs='?', help='Job ID to cancel (prefix match OK)')
    pc.add_argument('--all', action='store_true', help='Cancel all scheduled jobs')
    pc.set_defaults(func=cmd_cancel)

    # status
    pst = sub.add_parser('status', help='Show environment info and tool availability')
    pst.set_defaults(func=cmd_status)

    # test
    pt = sub.add_parser('test', help='Fire to a target immediately (no scheduling)')
    pt.add_argument('--target', metavar='TARGET', help='Target to test (default: auto)')
    pt.add_argument('--text', '-t', metavar='TEXT', help='Text to send')
    pt.set_defaults(func=cmd_test)

    args = p.parse_args()
    args.func(args, cfg)


if __name__ == '__main__':
    main()
