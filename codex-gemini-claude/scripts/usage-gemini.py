"""Print Gemini usage limits.

Runs `agy -p "/usage" --output-format json`, a local command that makes no model call, and
keeps the "Gemini Models" group: its 5-hour and weekly windows.

agy opens a browser sign-in page whenever it runs logged out, so this never runs it while agy's
own logs say it is logged out (see agy_logged_out). Every open Claude session asks for usage, so
one result is shared through a cache file for a while, and a failure is not retried for a while.

Usage: usage-gemini.py [--json]
"""
import datetime
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time

GROUP = "Gemini Models"
WINDOWS = {"5h": "5h", "weekly": "Weekly"}
LOGS = os.path.expanduser("~/.gemini/antigravity-cli/log")
CACHE = os.path.join(tempfile.gettempdir(), "codex-gemini-claude-usage.json")
LOCK = os.path.join(tempfile.gettempdir(), "codex-gemini-claude-usage.lock")
# A shared result is reused this long by every session.
FRESH_S = 110
# After a failure, nobody retries for this long.
BACKOFF_S = 10 * 60


def agy_logged_out(newest=40):
    """True when agy's newest print run that got as far as signing in failed to sign in.

    A logged-out print run logs "silent auth failed", then opens the browser to sign in. A run
    that signs in logs "silent auth succeeded". Runs are read newest first; none decisive means
    not known to be logged out.
    """
    try:
        names = sorted((n for n in os.listdir(LOGS) if n.startswith("cli-")), reverse=True)[:newest]
    except Exception:
        return False
    for name in names:
        try:
            text = open(os.path.join(LOGS, name), errors="replace").read()
        except Exception:
            continue
        ok = max(text.rfind("silent auth succeeded"), text.rfind("authenticated successfully"))
        failed = max(text.rfind("silent auth failed"), text.rfind("triggering interactive OAuth"))
        if ok >= 0 or failed >= 0:
            return failed > ok
    return False


def read_cache():
    try:
        return json.load(open(CACHE))
    except Exception:
        return {}


def write_cache(entry):
    try:
        with open(CACHE, "w") as f:
            json.dump(entry, f)
    except Exception:
        pass


def read_usage(timeout=25):
    run = subprocess.run(
        ["agy", "-p", "/usage", "--output-format", "json"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
    )
    return json.loads(run.stdout)


def epoch_ms(iso):
    return int(datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def windows_of(result):
    groups = ((result.get("command") or {}).get("data") or {}).get("groups") or []
    group = next((g for g in groups if g.get("name") == GROUP), None)
    rows = []
    for bucket in (group or {}).get("buckets") or []:
        name = WINDOWS.get(bucket.get("window"))
        remaining = bucket.get("remaining_fraction")
        if name is None or remaining is None:
            continue
        row = {"name": name, "percent": round((1 - remaining) * 100)}
        if bucket.get("reset_time"):
            row["resetsAt"] = epoch_ms(bucket["reset_time"])
        rows.append(row)

    return rows


def usage():
    """(windows, error): from the shared cache while fresh, else from agy."""
    now = time.time()
    cached = read_cache()
    if cached.get("windows") and now - cached.get("at", 0) < FRESH_S:
        return cached["windows"], None
    if cached.get("failedAt") and now - cached["failedAt"] < BACKOFF_S:
        return cached.get("windows") or [], cached.get("error") or "recent failure"
    if agy_logged_out():
        return cached.get("windows") or [], "agy is logged out: run `agy` to sign in"
    # One agy run at a time across Claude sessions; the others keep the last result.
    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return cached.get("windows") or [], None if cached.get("windows") else "checking"
        return fetch(cached, now)


def fetch(cached, now):
    try:
        windows = windows_of(read_usage())
    except Exception as err:
        write_cache({**cached, "failedAt": now, "error": str(err)})
        return cached.get("windows") or [], str(err)
    if not windows:
        write_cache({**cached, "failedAt": now, "error": "no Gemini usage in agy's answer"})
        return cached.get("windows") or [], "no Gemini usage in agy's answer"
    write_cache({"windows": windows, "at": now})
    return windows, None


windows, error = usage()

if "--json" in sys.argv[1:]:
    print(json.dumps({"windows": windows, **({"error": error} if error else {})}))
    raise SystemExit(0)

if error and not windows:
    raise SystemExit(f"Could not read Gemini usage: {error}")
for w in windows:
    reset = datetime.datetime.fromtimestamp(w["resetsAt"] / 1000).strftime("%a %d %b %H:%M") if "resetsAt" in w else "?"
    print(f"{w['name']:<7} {w['percent']}% used, resets {reset}")
