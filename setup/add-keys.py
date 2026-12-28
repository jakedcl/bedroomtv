#!/usr/bin/env python3
"""Asks for the AI keys, checks that they work, and saves them on the Pi only.

What you paste doesn't show on screen. Press Enter to keep a key that's already saved.
To be asked for only one, name it: claude, youtube or cloudflare.
"""
import base64
import getpass
import io
import json
import os
import re
import sys
import wave

sys.path.insert(0, os.path.expanduser("~/bedroomtv"))
import ai  # noqa: E402


def check_claude(key):
    return ai.claude(f"/models/{ai.MODEL}", key)  # free


def check_youtube(key):
    return ai.youtube("videos", key, part="id", id="jNQXAC9IVRw")


def check_cloudflare(key):
    """Has it listen to half a second of silence, which is free or close to it."""
    sound = io.BytesIO()
    with wave.open(sound, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(16000))
    return ai.fetch(ai.CLOUDFLARE.format(saved["cloudflare_account"]) + ai.WHISPER,
                    {"Authorization": f"Bearer {key}"}, {"audio": base64.b64encode(sound.getvalue()).decode()})


try:
    with open(ai.KEYS) as f:
        saved = json.load(f)
except (FileNotFoundError, ValueError):
    saved = {}

for name, label, check in (("claude", "Claude API key", check_claude),
                           ("youtube", "YouTube key", check_youtube),
                           ("cloudflare", "Cloudflare token", check_cloudflare)):
    if sys.argv[1:] and name not in sys.argv[1:]:
        continue
    while name == "cloudflare" and not saved.get("cloudflare_account"):  # for talking to the AI
        account = input("Cloudflare account ID, or Enter to skip talking to the AI: ").strip()
        if not account:
            sys.exit("Done, without talking to the AI.")
        if re.fullmatch("[0-9a-f]{32}", account):
            saved["cloudflare_account"] = account
        else:
            print("  That should be 32 letters and numbers. Try again.")
    while True:
        key = getpass.getpass(f"{label}{' (Enter to keep the saved one)' if saved.get(name) else ''}: ").strip()
        if not key and saved.get(name):
            break
        if not key.isascii() or not key.isprintable() or " " in key or len(key) < 20:
            print("  That doesn't look like a key. Try pasting it again.")
            continue
        try:
            status, data = check(key)
        except OSError:
            sys.exit("  The Pi can't reach the internet. Nothing was saved for this key.")
        if status == 200:
            saved[name] = key
            with open(os.open(ai.KEYS + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(saved, f)
            os.replace(ai.KEYS + ".new", ai.KEYS)
            print("  Works. Saved.")
            break
        why = ai.reason(data) or " ".join(str(e.get("message", "")) for e in data.get("errors") or [])  # Cloudflare's way
        print(f"  That key didn't work ({status}). {why[:200].replace(key, '[key]')}")

print("Done.")
