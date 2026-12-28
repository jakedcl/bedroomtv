#!/usr/bin/env python3
"""Keeps a private record of AI requests on the Pi, to see how well the picks go.

Show the last few days with: python3 bedroomtv/journal.py [how many days]
Each day is one file in the journal folder, deleted after KEEP days. YouTube doesn't
allow keeping its search results longer than that. Nothing a guest says is saved.
"""
import json
import os
import re
import statistics
import sys
import threading
import time

FOLDER = os.environ.get("BEDROOMTV_JOURNAL", os.path.join(os.path.dirname(os.path.abspath(__file__)), "journal"))
KEEP = 30  # days
PRICE = 0.10, 0.50  # dollars per million tokens in and out, for Claude Haiku 5.5
FOR_GUESTS = ("seconds", "claude_seconds", "youtube_seconds", "claude_calls", "tokens_in", "tokens_out")

lock = threading.Lock()


def cost(entry):
    """In dollars."""
    return (entry.get("tokens_in", 0) * PRICE[0] + entry.get("tokens_out", 0) * PRICE[1]) / 1e6


def usage():
    """Read the remote's daily counters, independent of journal retention."""
    day = time.strftime("%F")
    empty = {"day": day, "count": 0, "looks": 0, "heard": 0, "live": 0}
    try:
        with open(os.path.join(FOLDER, "usage.json"), encoding="utf-8") as f:
            saved = json.load(f)
    except FileNotFoundError:
        return empty
    if isinstance(saved, dict):
        saved = {"heard": 0, "live": 0, **saved}  # files from before it could listen
    if (not isinstance(saved, dict) or not isinstance(saved.get("day"), str)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", saved["day"])
            or any(type(saved.get(k)) is not int or saved[k] < 0 for k in ("count", "looks", "heard", "live"))):
        raise ValueError("Invalid daily counters")
    return saved if saved["day"] == day else empty


def save_usage(counts):
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    path = os.path.join(FOLDER, "usage.json")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    with open(os.open(path + ".new", flags, 0o600), "w", encoding="utf-8") as f:
        json.dump(counts, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def days():
    """The files there are, oldest first."""
    try:
        return sorted(f for f in os.listdir(FOLDER) if re.fullmatch(r"\d{4}-\d\d-\d\d\.jsonl", f))
    except FileNotFoundError:
        return []


def write(entry, guest=False):
    """Save one request. Never gets in the way of the request itself."""
    if guest:
        entry = {**{k: entry[k] for k in FOR_GUESTS if k in entry}, "guest": True, "failed": "error" in entry}
    line = json.dumps({"time": time.strftime("%F %T"), **entry}, ensure_ascii=False) + "\n"
    try:
        with lock:
            os.makedirs(FOLDER, mode=0o700, exist_ok=True)
            path = os.path.join(FOLDER, time.strftime("%F") + ".jsonl")
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
                f.write(line)
            oldest = time.strftime("%F", time.localtime(time.time() - KEEP * 86400))
            for name in days():
                if name < oldest:
                    os.remove(os.path.join(FOLDER, name))
    except OSError as e:
        print("Couldn't save to the journal:", repr(e), file=sys.stderr, flush=True)


def read(last=7):
    since = time.strftime("%F", time.localtime(time.time() - (last - 1) * 86400))
    entries = []
    for name in days():
        if name >= since:
            with open(os.path.join(FOLDER, name), encoding="utf-8") as f:
                entries += [json.loads(line) for line in f if line.endswith("}\n")]  # skips a line cut off by a power loss
    return entries


def requests(last=KEEP, most=40):
    """What you asked for lately, oldest first. Leaves out guests and what didn't work."""
    return [{"time": e["time"], "asked": e["asked"]} for e in read(last)
            if e.get("asked") and not e["asked"].startswith("(") and "error" not in e][-most:]


def report(entries):
    lines = []
    for e in entries:
        lines.append(f"{e['time']}  {'(a guest)' if e.get('guest') else e.get('asked', '')}")
        for s in e.get("searches", []):
            lines.append(f"    searched  {s['search']}  ({len(s['results'])} results)")
        for title in e.get("picked", [])[:3]:
            lines.append(f"    picked    {title}")
        if e.get("reply") and not e.get("picked"):
            lines.append(f"    did       {e['reply']}")
        if e.get("error") or e.get("failed"):
            lines.append(f"    failed    {e.get('error', '')}")
        lines.append(f"    took      {e.get('seconds', 0):.1f} s, Claude {e.get('claude_seconds', 0):.1f}, "
                     f"YouTube {e.get('youtube_seconds', 0):.1f}")
    if not entries:
        return "No AI requests saved yet."
    failed = sum("error" in e or bool(e.get("failed")) for e in entries)
    middle = statistics.median(e.get("seconds", 0) for e in entries)
    total = sum(map(cost, entries))
    lines += ["", f"{len(entries)} requests, {failed} failed. Usually {middle:.1f} s. Claude cost about ${total:.4f} in all."]
    return "\n".join(lines)


def status(entries):
    """Totals only. Never include prompts, responses or error messages."""
    failed = sum("error" in e or bool(e.get("failed")) for e in entries)
    times = [e["seconds"] for e in entries if "seconds" in e]
    middle = f"{statistics.median(times):.1f} s" if times else "unavailable"
    try:
        used = usage()
        daily = f"AI requests and searches: {used['count']}. Looks and suggestions: {used['looks']}"
    except (OSError, ValueError):
        daily = "daily counters unavailable"
    return (f"Last 7 days: {len(entries)} journal entries, {failed} failed. "
            f"Median {middle}. Estimated Claude cost ${sum(map(cost, entries)):.4f}.\n"
            f"Today — {daily}.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--status"]:
        print(status(read()))
    else:
        print(report(read(int(sys.argv[1]) if len(sys.argv) > 1 else 7)))
