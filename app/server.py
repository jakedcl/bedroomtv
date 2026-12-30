#!/usr/bin/env python3
"""Bedroom TV: serves the fullscreen player to the TV and the remote to your phone.

Your own remote listens only inside the Pi, and Tailscale passes in requests from
your devices. Guests use a second port on the home Wi-Fi, and need a code that only
shows on the TV.
Everything the remote or the AI can do goes through run(), so that is the full list of what a web request can make this Pi do.
"""
import array
import base64
import ipaddress
import gzip
import json
import math
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ai
import journal
import screen

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.environ.get("BEDROOMTV_SETTINGS", os.path.join(HERE, "settings.json"))
CHAT = os.path.join(os.path.dirname(SETTINGS), "chat.json")
RECENT = os.path.join(os.path.dirname(SETTINGS), "recent.json")  # what you watched, for the home screen
REMOTE_KEY = os.path.join(os.path.dirname(SETTINGS), "remote.key")  # the physical remote's, made by setup/remote.py
PORT = 8090
GUEST_PORT = 8080
GUEST_HOURS = 12
TALKS = 12  # requests kept in the conversation
QUIET = 20  # seconds. A page that's fine reconnects in about 3.
FROZEN = 90  # seconds. A page that's fine reports every 5, or every 60 at worst.
CHOOSE = 25  # seconds the knob scrolls the suggestions, from the last time it moved
IDEAS = 30 * 60  # seconds the AI's ideas stay in the guide before it thinks of new ones
LISTEN = 15  # seconds you can talk for
ANSWER = 12  # seconds the AI's answer stays on the physical remote
UNIT = "bedroomtv-player"
PAGES = {"/": "remote.html", "/tv": "tv.html"}
LIST_ID = re.compile(r"[A-Za-z0-9_-]{10,64}")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")

lock = threading.RLock()
tv = {"events": None, "status": {}, "pending": None, "steps": None, "starting": 0,
      "lost": None,  # when the player page hung up
      "heard": 0,  # when it last said what's playing
      "told": 0,  # when "at" in the status was right
      "kept": None,  # the last video added to the recent ones
      "last": None}  # the last thing asked for, to pick up again after a restart
volume = {"level": None, "read": 0, "busy": False}
guest = {"code": None, "until": 0, "tries": 0, "next": 0}
passes = {}  # guest cookie -> when it runs out
mic = {"recorder": None, "let_go": False, "words": "",  # heard so far
       "says": ("", ""), "until": 0}  # what the remote's screen says about it
choice = {"items": [], "best": 0, "spot": 0, "until": 0, "guest": False}  # suggestions the knob can scroll
home = {"on": False, "left": 0, "opened": 0, "thought": 0, "items": [], "spot": 0, "ideas": [], "busy": False,
        "page": False, "paged": 0, "grid": None}  # the TV's home screen. page: your own page is in front of it, paged: when that
                                                  # or the grid changed, grid: which of its pages stands out
covers = {}  # playlist -> its picture
changed = threading.Condition()  # wakes the open remotes
changes = 0
remote = {"lines": 0}  # open /api/words lines from the physical remote


class Problem(Exception):
    """Something to tell the person holding the remote."""


class Unknown(Problem):
    """Words the simple commands don't cover, so the AI gets a try."""


def nudge():
    """Something may have changed, so have every open remote look."""
    global changes
    with changed:
        changes += 1
        changed.notify_all()


# Settings

def load():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"playlists": [], "current": None}


def save(settings):
    with open(SETTINGS + ".new", "w") as f:
        json.dump(settings, f, indent=2)
    os.replace(SETTINGS + ".new", SETTINGS)


# The conversation

def load_chat():
    """Your last few requests, so they survive a refresh or the Pi being unplugged."""
    try:
        with open(CHAT, encoding="utf-8") as f:
            kept = json.load(f)
    except (FileNotFoundError, ValueError):
        return []
    # YouTube doesn't allow keeping its search results longer than the journal does.
    return [t for t in kept if time.time() - t["time"] < journal.KEEP * 86400]


def save_chat(talks):
    with open(os.open(CHAT + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(talks, f, ensure_ascii=False)
    os.replace(CHAT + ".new", CHAT)


def keep_talk(steps, reply, bad, chat):
    try:
        with lock:
            if chat is not ai.history:
                return  # New chat was tapped while the AI was working.
            save_chat([*load_chat(), {**{k: steps[k] for k in ("id", "asked", "lines", "results", "picked", "cards")},
                                      "reply": reply, "bad": bad, "time": time.time()}][-TALKS:])
    except OSError as e:
        print("Couldn't save the conversation:", repr(e), file=sys.stderr, flush=True)


def recall():
    """Remind the AI of the conversation after a restart."""
    ai.history[:] = [{"asked": t["asked"][:200], "did": t["reply"][:200]} for t in load_chat() if not t["bad"]][-5:]


def new_chat():
    with lock:
        save_chat([])
        ai.clear_history()


def playlist_name(list_id):
    page = "https://www.youtube.com/playlist?list=" + list_id
    url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(page, safe="")
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            return str(json.load(r)["title"])[:80]
    except Exception:
        return "Playlist " + list_id[-6:]


def add_playlist(list_id):
    """Save a playlist if it's new, and make it the current one."""
    known = any(p["id"] == list_id for p in load()["playlists"])
    name = None if known else playlist_name(list_id)
    with lock:
        settings = load()
        if not any(p["id"] == list_id for p in settings["playlists"]):
            settings["playlists"].append({"id": list_id, "name": name or list_id})
        settings["current"] = list_id
        save(settings)


def set_page(name, url, pages):
    """Put a website of yours in the guide, with a grid of its pages, each "path" or "Name=path". Kept in settings.json, on the Pi only."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise Problem("The page needs an https:// address.")
    with lock:
        save({**load(), "page": {"name": name, "url": url, "pages": [
            {"name": title or path.strip("/").replace("-", " ").title() or name, "url": parts._replace(path="/" + path.strip("/")).geturl()}
            for title, _, path in (p.rpartition("=") for p in pages)]}})


# The Pi

def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10)


def read_volume():
    if time.time() - volume["read"] > 5:
        began = volume["read"]
        m = re.search(r"[\d.]+", sh("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@").stdout)
        with lock:
            if volume["read"] == began and not volume["busy"]:  # the knob may have turned meanwhile
                volume.update(level=round(float(m[0]) * 100) if m else None, read=time.time())
    return volume["level"]


def turn_volume(steps):
    """The knob. The number shows right away and the sound follows, since wpctl takes a moment on a Pi 3."""
    level = volume["level"] if volume["level"] is not None else read_volume()
    if level is None:
        raise Problem("Couldn't read the volume.")
    with lock:
        level = max(0, min(100, volume["level"] + 2 * steps))
        volume.update(level=level, read=time.time())
        send("volume", level=level)
        if volume["busy"]:
            return  # the last turn's thread picks this up too
        volume["busy"] = True
    threading.Thread(target=follow_volume, daemon=True).start()


def follow_volume():
    done = None
    while True:
        with lock:
            level = volume["level"]
            if level == done:
                volume["busy"] = False
                return
        if sh("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{level}%").returncode:
            print("Couldn't change the volume.", file=sys.stderr, flush=True)
            with lock:
                volume.update(read=0, busy=False)  # look again at what it really is
            return
        done = level


def send(cmd, **extra):
    """Pass a command to the player page. Returns False if it isn't open."""
    with lock:
        if not tv["events"]:
            return False
        tv["events"].put({"cmd": cmd, **extra})
        return True


def remote_arrived():
    """The physical remote opened /api/words. Splash the TV when it wasn't already there."""
    with lock:
        remote["lines"] += 1
        fresh = remote["lines"] == 1
    if fresh:
        send("remotesplash")


def remote_left():
    with lock:
        remote["lines"] = max(0, remote["lines"] - 1)


frame = {"ready": threading.Event(), "picture": None, "smooth": None}


def player_picture():
    """Returns whether a video is playing, and a small picture of it if the player sent one in time."""
    if not (tv["events"] and (tv["status"] or {}).get("playing")):
        return False, None
    frame["ready"].clear()
    frame["picture"] = None
    if send("frame"):
        frame["ready"].wait(1.5)
    return True, frame["picture"]


screen.player = player_picture


def page_may_show():
    """Your own page is up, or the TV hasn't said yet that it's gone."""
    return home["page"] or (tv["status"] or {}).get("page") is not False


screen.private = page_may_show


def take_frame(body):
    picture = base64.b64decode(str(body.get("frame")), validate=True)
    if not picture.startswith(b"\xff\xd8"):
        raise ValueError
    frame.update(picture=picture, smooth=[body.get("dropped"), body.get("all")])
    frame["ready"].set()


def start():
    if tv["events"]:
        return
    if sh("systemctl", "--user", "start", UNIT).returncode:
        raise Problem("The TV player wouldn't start.")
    tv["starting"] = time.time()


def expect(playing=None, at=None):
    """Show a change on the remote right away, before the player page confirms it."""
    with lock:
        now = tv["status"]
        if isinstance(now.get("at"), (int, float)):
            now["at"] = at if at is not None else now["at"] + (time.time() - tv["told"] if now.get("playing") else 0)
            tv["told"] = time.time()
        if playing is not None and now:
            now["playing"] = playing


def play(cmd, **extra):
    """Play this now, or as soon as the player is up."""
    tv["last"] = {"cmd": cmd, **extra}
    if not send(cmd, **extra):
        tv["pending"] = {"cmd": cmd, **extra}
        start()


def rescue():
    """Restart the player if it's running but its page went quiet. Starting it again wouldn't help."""
    with lock:
        since, limit = (tv["heard"], FROZEN) if tv["events"] else (tv["lost"], QUIET)
        if not since or time.time() - since < limit:
            return
        tv.update(events=None, status={}, lost=None)
    if sh("systemctl", "--user", "is-active", UNIT).returncode:
        return  # closed on purpose
    print("The player page went quiet. Restarting the player.", file=sys.stderr, flush=True)
    with lock:
        if tv["events"]:
            return
        tv.update(pending=tv["pending"] or tv["last"], starting=time.time())
    sh("systemctl", "--user", "restart", UNIT)


def keep_watch():
    while True:
        time.sleep(5)
        try:
            rescue()
        except Exception as e:
            print("error:", repr(e), file=sys.stderr, flush=True)


class Steps:
    """What the AI is doing, for the TV and the phone to show."""

    def __init__(self, asked, guest=False):
        self.now = {"id": time.time(), "asked": asked, "guest": guest, "lines": [], "results": [], "picked": None, "cards": [], "reply": "", "done": False}
        self.publish()

    def publish(self):
        with lock:
            tv["steps"] = {**self.now, "lines": list(self.now["lines"]), "cards": list(self.now["cards"])}
        send("steps", steps=tv["steps"])
        nudge()

    def show(self, words=None, results=None, picked=None):
        if words:
            self.now["lines"].append(words)
        row = results or self.now["results"]
        if picked:
            self.now["picked"] = picked["id"]
            if picked["id"] not in [r["id"] for r in row[:6]]:  # the TV shows six
                row = [picked, *[r for r in row if r["id"] != picked["id"]]]
        self.now["results"] = [{k: r.get(k, "") for k in ("id", "title", "channel", "picture")} for r in row[:12]]
        self.publish()

    def finish(self, reply=""):
        self.now.update(done=True, reply=reply)
        self.publish()


def state():
    with lock:
        on = tv["events"] is not None
        starting = not on and time.time() - tv["starting"] < 90
        settings = load()
        now = dict(tv["status"]) if on else {}
        now.pop("page", None)
        picks = now.pop("picks", None) or []
        if now.get("playing") and isinstance(now.get("at"), (int, float)):
            now["at"] = round(now["at"] + time.time() - tv["told"], 1)
        return {
            "tv": "on" if on else "starting" if starting else "off",
            "now": now,
            "queue": [{"id": i, **ai.seen.get(i, {"title": "", "channel": ""})} for i in picks],
            "volume": read_volume(),
            "playlists": settings["playlists"],
            # Nothing is current while search results play.
            "current": tv["status"].get("list") if on and tv["status"] else settings["current"],
            "start": settings["current"],  # what the player page opens with
            "ai": ai.keys() is not None,
            "steps": tv["steps"],
            "home": home["on"],
            "smooth": frame["smooth"],  # frames dropped and shown, to check the live view isn't slowing the video
        }


# Guests

def wifi_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("1.1.1.1", 53))  # sends nothing, just picks the network
        return s.getsockname()[0]


def code_card():
    """What the TV shows to let a guest in."""
    url = f"http://{wifi_address()}:{GUEST_PORT}"
    try:
        svg = sh("qrencode", "-t", "SVG", "-m", "2", "-o", "-", f"{url}/#{guest['code']}").stdout
        qr = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    except OSError:
        qr = None
    return {"cmd": "code", "code": guest["code"], "url": url.removeprefix("http://"), "qr": qr}


def show_code():
    now = time.time()
    with lock:
        if now > guest["until"] or guest["tries"] <= 0:
            if now < guest["next"]:
                raise Problem("Wait a moment, then ask for a new code.")
            # A new code at most every 30 seconds, so nobody can guess their way in.
            guest.update(code=f"{secrets.randbelow(10000):04}", tries=5, next=now + 30)
        guest["until"] = now + 300
        close_page()  # it would cover the code
        if tv["events"]:
            tv["events"].put(code_card())
    start()  # if the player is off, the code shows once it's up


def join(code):
    """Trade the code for a pass. Returns the pass."""
    with lock:
        if time.time() > guest["until"] or guest["tries"] <= 0:
            raise Problem("That code ran out. Show a new one on the TV.")
        if not secrets.compare_digest(str(code).encode(), guest["code"].encode()):
            guest["tries"] -= 1
            raise Problem("That's not the code on the TV.")
        for old in [p for p, until in passes.items() if until < time.time()]:
            del passes[old]
        if not passes:
            ai.clear_history(guest=True)
        new = secrets.token_urlsafe(24)
        passes[new] = time.time() + GUEST_HOURS * 3600
        send("hidecode")
        return new


# Picking a suggestion with the knob

def choosing():
    return bool(choice["items"]) and time.time() < choice["until"] and tv["events"] is not None


def show_choice(starting=False):
    send("choose", items=choice["items"], spot=choice["spot"], seconds=CHOOSE, starting=starting)
    nudge()


def start_choosing(results, guest=False):
    """Let the knob scroll what the AI suggested, best first, and then the rest it found."""
    with lock:
        best = list(ai.guest_offered if guest else ai.offered)
        ids = [b["id"] for b in best]
        items = [{"kind": "videos" if VIDEO_ID.fullmatch(r["id"]) else "playlist",
                  **{k: r.get(k, "") for k in ("id", "title", "channel", "picture")}, **({"added": True} if r.get("added") else {})}
                 for r in [*best, *[r for r in results if r["id"] not in ids]]][:12]
        choice.update(items=items, best=len(best), spot=0, until=time.time() + CHOOSE, guest=guest)
        if best and choosing():
            show_choice()
        else:
            choice["items"] = []


def stop_choosing(close=False):
    with lock:
        if close and choosing():
            send("dismiss")
        choice["items"] = []


def move_choice(steps):
    with lock:
        choice.update(spot=max(0, min(len(choice["items"]) - 1, choice["spot"] + steps)), until=time.time() + CHOOSE)
        show_choice()


def scrolled_to():
    """The one that stands out, and the other suggestions to play after it."""
    items, spot = choice["items"], choice["spot"]
    return [items[spot], *(i for n, i in enumerate(items[:choice["best"]]) if n != spot)]


def play_choice():
    with lock:
        picks, guest = scrolled_to(), choice["guest"]
        show_choice(starting=True)
        stop_choosing()
    ai.play_picks(picks, "play " + picks[0]["title"], run, guest)
    ai.forget_offer(guest)


# The guide: what's on, the queue, recent videos, playlists and ideas in one list for the knob

def load_recent():
    try:
        with open(RECENT, encoding="utf-8") as f:
            kept = json.load(f)
    except (FileNotFoundError, ValueError):
        return []
    return [v for v in kept if time.time() - v["time"] < journal.KEEP * 86400]


def keep_recent(video, title, channel):
    with lock:
        kept = [{"id": video, "title": title, "channel": channel, "time": time.time()},
                *[v for v in load_recent() if v["id"] != video]][:12]
        with open(os.open(RECENT + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(kept, f, ensure_ascii=False)
        os.replace(RECENT + ".new", RECENT)
        tv["kept"] = video


def cover(list_id):
    page = "https://www.youtube.com/playlist?list=" + list_id
    try:
        with urllib.request.urlopen("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(page, safe=""), timeout=6) as r:
            return str(json.load(r)["thumbnail_url"])
    except Exception:
        return ""


def home_items():
    now, items = tv["status"], []
    picks, at = now.get("picks") or [], now.get("spot") or 0

    def video(kind, row, i, title="", channel="", **more):
        known = ai.seen.get(i, {})
        items.append({"kind": kind, "row": row, "id": i, "title": title or known.get("title") or "Another video",
                      "about": channel or known.get("channel", ""), "picture": f"https://i.ytimg.com/vi/{i}/mqdefault.jpg",
                      **{"length": None, "line": "", **ai.details.get(i, {})}, **more})
    if now.get("id") and now.get("title"):
        video("now", "Now", now["id"], now["title"], now.get("channel") or "")
        for place in range(at + 1, min(len(picks), at + 9)):
            video("queued", "Up next", picks[place], place=place)
    here = [i["id"] for i in items]
    for v in [v for v in load_recent() if v["id"] not in here][:8]:
        video("videos", "Recent", v["id"], v["title"], v["channel"])
    items += [{"kind": "saved", "row": "Playlists", "id": p["id"], "title": p["name"], "about": "Playlist", "picture": covers.get(p["id"], "")}
              for p in load()["playlists"]]
    items += [{"kind": "idea", "row": "Ideas", "id": i, "title": i, "about": "Press and the AI finds it", "picture": ""} for i in home["ideas"]]
    mine = load().get("page")
    if mine:
        items.append({"kind": "page", "row": "Yours", "id": mine["url"], "title": mine["name"], "about": "Press to open", "picture": ""})
    return items


def at_home():
    return home["on"] and tv["events"] is not None


def show_home(everything=False, starting=False):
    send("home", spot=home["spot"], starting=starting, **({"items": home["items"]} if everything else {}))
    nudge()


def my_pages():
    return (load().get("page") or {}).get("pages", [])


def open_page(url):
    home.update(page=True, paged=time.time())
    send("page", open=url)
    nudge()


def show_grid():
    send("grid", title=load()["page"]["name"], names=[p["name"] for p in my_pages()], spot=home["grid"])
    nudge()


def close_grid():
    with lock:
        if home["grid"] is not None:
            home.update(grid=None, paged=time.time())
            send("grid", close=True)
            nudge()


def move_grid(steps):
    if type(steps) is not int or not -100 <= steps <= 100:
        raise Problem("That's not a turn.")
    with lock:
        if home["page"]:  # the next page, round and round
            if my_pages():
                home["grid"] = ((home["grid"] or 0) + steps) % len(my_pages())
                open_page(my_pages()[home["grid"]]["url"])
        else:  # the last tile goes back to the guide
            home["grid"] = max(0, min(len(my_pages()), home["grid"] + steps))
        if home["grid"] is not None:
            show_grid()


def open_tile():
    with lock:
        if home["grid"] >= len(my_pages()):
            return close_grid()
        open_page(my_pages()[home["grid"]]["url"])


def picked(body):
    """A mouse on the TV does what the knob would: a click opens, the wheel moves."""
    spot, tile, move = body.get("item"), body.get("tile"), body.get("move")
    with lock:
        if home["page"]:
            return
        if move in (1, -1):
            if at_home():
                (move_home if home["grid"] is None else move_grid)(move)
            return
        if type(tile) is int and home["grid"] is not None and 0 <= tile <= len(my_pages()):
            home["grid"] = tile
            show_grid()
            open_tile()
        elif type(spot) is int and at_home() and home["grid"] is None and 0 <= spot < len(home["items"]) and home["items"][spot]["id"] == body.get("id"):
            home["spot"] = spot
            show_home()
            open_item()
        elif not at_home():
            run("home")


def close_page():
    with lock:
        if home["page"]:
            home.update(page=False, paged=time.time())
            send("page", close=True)
            nudge()


def open_home():
    close_page()
    close_grid()
    with lock:
        home.update(on=True, items=home_items(), spot=0, opened=time.time())
        send("home", open=True, spot=0, items=home["items"])
        expect(playing=False)  # the guide pauses it, and leaving plays it
        nudge()
    look_things_up(ideas=True)


def look_things_up(ideas=False):
    with lock:
        if home["busy"]:
            return
        home["busy"] = True
    threading.Thread(target=fill_home, args=(ideas,), daemon=True).start()


def fill_home(ideas):
    """The parts that take a moment: lengths, playlist pictures and the AI's ideas."""
    try:
        ai.find_details([i["id"] for i in home["items"] if "length" in i])
        refresh_home()
        for p in load()["playlists"]:
            if p["id"] not in covers:
                covers[p["id"]] = cover(p["id"])
        refresh_home()
        if ideas and ai.keys() and time.time() - home["thought"] > IDEAS:
            home["thought"] = time.time()
            record, began = {}, time.time()
            try:
                home["ideas"] = ai.suggest(journal.requests(), record)["ideas"]
            except ai.AIProblem as e:  # nothing to go on yet, or the day's limit
                home["thought"] = 0
                if record:
                    record["error"] = str(e)
            finally:
                if record:
                    journal.write({**record, "seconds": time.time() - began})
            refresh_home()
    except Exception as e:
        print("error:", repr(e), file=sys.stderr, flush=True)
    finally:
        home["busy"] = False


def refresh_home():
    """Put in what's new without moving the highlight off what it was on."""
    with lock:
        items = home_items()
        if not at_home() or items == home["items"]:
            return
        old, spot = home["items"], home["spot"]
        # The top row stays the top row when the next video starts.
        here = old[spot]["id"] if old and spot else None
        home.update(items=items, spot=next((n for n, i in enumerate(items) if i["id"] == here), 0))
        show_home(everything=True)


def watch_home():
    """Called with every report while the guide is up."""
    refresh_home()
    if any("length" in i and i["id"] not in ai.details for i in home["items"]):
        look_things_up()


def leave_home():
    close_page()
    close_grid()
    with lock:
        if home["on"]:
            home.update(on=False, left=time.time())


def go_back():
    """From the guide back to the video."""
    if at_home() and tv["status"].get("id"):
        leave_home()
        send("home", close=True)
        expect(playing=True)


def move_home(steps):
    with lock:
        home.update(spot=max(0, min(len(home["items"]) - 1, home["spot"] + steps)))
        show_home()


def open_item():
    with lock:
        if not home["items"]:
            return
        item = home["items"][home["spot"]]
        if item["kind"] == "idea" and tv["steps"] and not tv["steps"]["done"]:
            return  # still on the last one
        if item["kind"] == "now":
            return go_back()
        if item["kind"] == "page":
            if not my_pages():
                return open_page(item["id"])
            home.update(grid=0, paged=time.time())
            return show_grid()
        show_home(starting=item["kind"] != "idea")
    if item["kind"] == "idea":
        threading.Thread(target=ask_idea, args=(item["title"],), daemon=True).start()
        return
    ai.forget_offer()
    if item["kind"] == "queued":
        run("jump", item["place"])
    elif item["kind"] == "saved":
        run("playlist", item["id"])
    else:
        ai.play_picks([item], "play " + item["title"], run)


def ask_idea(words):
    try:
        _, cards = say(words)
        # Picking the idea was already a yes, so what the AI suggests plays without asking again.
        if at_home() and choosing() and any(map(asks, cards)):
            play_choice()
    except (Problem, ai.AIProblem):
        pass  # the TV shows why
    except Exception as e:
        print("error:", repr(e), file=sys.stderr, flush=True)
    finally:
        nudge()


# Everything a request can do

STARTS = ("video", "queue", "now", "album", "playlist")  # these put something else on


def videos(ids):
    if not isinstance(ids, list) or not 0 < len(ids) <= 50 or not all(VIDEO_ID.fullmatch(str(i)) for i in ids):
        raise Problem("Those aren't YouTube videos.")
    return ids


def run(action, value=None):
    if action in (*STARTS, "stop", "next", "previous", "jump", "home"):
        stop_choosing(close=True)
    if action in (*STARTS, "stop", "jump"):
        leave_home()
    if action == "start":
        start()
    elif action == "home":
        if tv["events"]:
            open_home()
        else:
            start()  # it opens on the guide
    elif action == "back":
        go_back()
    elif action == "stop":
        with lock:
            tv.update(events=None, status={}, starting=0, pending=None, lost=None, last=None)
            home.update(page=False, grid=None)
        sh("systemctl", "--user", "stop", UNIT)
    elif action == "play" and at_home() and tv["status"].get("id"):
        go_back()
    elif action in ("play", "pause", "next", "previous"):
        if not send(action):
            if action != "play":
                raise Problem("The TV player is off.")
            start()
        elif action in ("play", "pause"):
            expect(playing=action == "play")
    elif action in ("seek", "jump"):  # seconds into the video, or a place in the queue
        if type(value) not in (int, float) or not 0 <= value < 200000:
            raise Problem("That spot doesn't exist.")
        if not send(action, to=int(value)):
            raise Problem("The TV player is off.")
        if action == "seek":
            expect(at=int(value))
    elif action == "volume":
        try:
            level = max(0, min(100, int(value)))
        except (TypeError, ValueError):
            raise Problem("Volume goes from 0 to 100.")
        if sh("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{level}%").returncode:
            raise Problem("Couldn't change the volume.")
        volume.update(level=level, read=time.time())
        send("volume", level=level)
    elif action == "playlist":
        if not LIST_ID.fullmatch(str(value)):
            raise Problem("That isn't a YouTube playlist.")
        add_playlist(value)
        tv["pending"] = None
        play("playlist", id=value)
    elif action == "video":
        if not VIDEO_ID.fullmatch(str(value)):
            raise Problem("That isn't a YouTube video.")
        play("video", id=value)
    elif action == "queue":
        play("queue", ids=videos(value))
    elif action == "now":  # play these right away and keep the rest of the queue
        ids = videos(value)
        if not send("now", ids=ids):
            play("queue", ids=ids)
    elif action == "take_out":  # what the AI just added
        if not send("takeout", ids=videos(value)):
            raise Problem("The TV player is off.")
    elif action == "add" and isinstance(value, dict):  # the AI, one or more
        ids = videos(value.get("ids"))
        if not all([send("add", id=i) for i in ids]):
            play("queue", ids=ids)
    elif action in ("add", "upnext"):  # to the end of the queue, or right after this one
        if not VIDEO_ID.fullmatch(str(value)):
            raise Problem("That isn't a YouTube video.")
        if not send("add", id=value, **({"next": True} if action == "upnext" else {})):
            play("queue", ids=[value])
    elif action in ("remove", "raise"):  # take a video out of the queue, or move it up one
        if not isinstance(value, dict) or type(value.get("spot")) is not int or not VIDEO_ID.fullmatch(str(value.get("id"))):
            raise Problem("That isn't in the queue.")
        if not send(action, spot=value["spot"], id=value["id"]):
            raise Problem("The TV player is off.")
    elif action == "album":  # a playlist to play once, without saving it
        if not LIST_ID.fullmatch(str(value)):
            raise Problem("That isn't a YouTube playlist.")
        play("playlist", id=value)
    elif action == "forget":
        with lock:
            settings = load()
            if value == settings["current"]:
                raise Problem("Play TV starts with that one. Pick another first.")
            settings["playlists"] = [p for p in settings["playlists"] if p["id"] != value]
            save(settings)
    else:
        raise Problem("The TV can't do that.")


def is_remote(key):
    """The physical remote has its own key instead of a guest code. No key file, no remote."""
    try:
        with open(REMOTE_KEY, encoding="utf-8") as f:
            real = f.read().strip()
    except OSError:
        return False
    return len(real) >= 32 and secrets.compare_digest(real.encode(), str(key).encode())


def pressed(button, steps=0):
    """A press on the physical remote. This is all its key can do."""
    if home["page"] and button in ("turn", "playpause", "previous", "next"):
        if button == "turn":
            move_grid(steps)
        else:
            close_page()
    elif choosing() and button in ("turn", "playpause", "next"):
        if button == "playpause":
            play_choice()
        elif button == "next":  # pressed twice
            stop_choosing(close=True)
        elif type(steps) is int and -100 <= steps <= 100:
            move_choice(steps)
        else:
            raise Problem("That's not a turn.")
    elif at_home() and home["grid"] is not None and button in ("turn", "playpause", "previous", "next"):
        if button == "turn":
            move_grid(steps)
        elif button == "playpause":
            open_tile()
        else:
            close_grid()
    elif at_home() and button in ("turn", "playpause", "previous"):
        if button == "playpause":
            open_item()
        elif button == "previous":  # three presses go back to the video
            go_back()
        elif type(steps) is int and -100 <= steps <= 100:
            move_home(steps)
        else:
            raise Problem("That's not a turn.")
    elif button in ("playpause", "previous"):
        run("home")
    elif button == "next":
        run(button)
    elif button == "turn":  # the knob, below 0 for quieter
        if type(steps) is not int or not -100 <= steps <= 100:
            raise Problem("That's not a turn.")
        turn_volume(steps)
    elif button == "talk":  # held down
        talk()
    elif button == "talked":  # let go
        let_go()
    elif button != "check":
        raise Problem("The remote doesn't have that button.")


def plain(text):
    """The remote's little screen only has plain letters."""
    text = str(text or "").translate(str.maketrans("“”‘’–—…•", "\"\"''--.-"))
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^ -~]", " ", text).split())[:120]


def two_lines(now, fresh):
    """What the remote's screen says: the AI's step while it works and its answer, otherwise what's on."""
    steps = now["steps"]
    if steps and not steps["done"]:
        last = steps["lines"][-1] if steps["lines"] else ""
        if steps["picked"]:
            pick = next((r["title"] for r in steps["results"] if r["id"] == steps["picked"]), "")
            return "Found one", plain(pick)
        if last.startswith("Searching YouTube for "):
            return "Searching...", plain(last[len("Searching YouTube for "):])
        if last.startswith("Looking through "):
            return "Looking through", plain(last[len("Looking through "):])
        return "Thinking...", plain(last or steps["asked"])
    if home["page"] and at_home():
        with lock:
            pages, spot = my_pages(), home["grid"]
        if spot is not None and spot < len(pages):
            return plain(pages[spot]["name"]), "Press to go back"
        return plain((load().get("page") or {}).get("name")), "Press for guide"
    if choosing():
        with lock:
            items, spot = choice["items"], choice["spot"]
        if items:
            return plain(items[spot]["title"]), f"{spot + 1} of {len(items)} - play?"
    if at_home() and home["grid"] is not None:
        with lock:
            names, spot = [p["name"] for p in my_pages()], home["grid"] or 0
        return (plain(names[spot]), f"{spot + 1} of {len(names)} - open?") if spot < len(names) else ("Back to guide", "Press")
    if at_home():
        with lock:
            items, spot = home["items"], home["spot"]
        if not items:
            return "Home", "Hold to ask"
        item = items[spot]
        return plain(item["title"]), {"now": "Paused - play?", "idea": "Idea - ask?",
                                      "saved": "Playlist - play?", "page": "Press to open"}.get(item["kind"], f"{item['row']} - play?")
    if steps and fresh and steps["reply"]:
        return "AI says", plain(steps["reply"])
    if now["tv"] != "on" or not now["now"].get("title"):
        return "Bedroom TV", {"on": "On", "starting": "Starting..."}.get(now["tv"], "Off")
    level = "" if now["volume"] is None else f"vol {now['volume']}"
    return plain(now["now"]["title"]), f"{'Playing' if now['now'].get('playing') else 'Paused':<8}{level:>8}"


def card(action, value, before):
    """What the remote shows for something that was suggested or done."""
    if action in ("offer", "queue", "now", "video", "add", "album"):
        offer = value if isinstance(value, dict) else {}
        ids = offer.get("ids") or (value if isinstance(value, list) else [value])
        known = ai.seen.get(ids[0], {"title": "", "channel": ""})
        return {"kind": "video", "did": action, "ids": ids, "album": not VIDEO_ID.fullmatch(ids[0]), **known,
                "ask": offer.get("ask", ""), "choices": offer.get("choices", [])}
    now, undo = before["now"], None
    if action == "volume":
        words = f"Volume {value}"
        undo = before["volume"] is not None and before["volume"] != value and {
            "label": "Undo", "action": "volume", "value": before["volume"]}
    elif action == "playlist":
        words = "Playing " + next((p["name"] for p in load()["playlists"] if p["id"] == value), "your playlist")
    else:
        words = ai.DID[action]
        undo = {"play": {"label": "Pause", "action": "pause"}, "pause": {"label": "Resume", "action": "play"},
                "stop": {"label": "Turn on", "action": "start"},
                "home": now.get("id") and {"label": "Resume", "action": "play"}, "take_out": None,
                "previous": {"label": "Skip again", "action": "next"},
                # A single video isn't in the playlist that comes after it.
                "next": {"label": "Go back", "action": "video", "value": now["id"]}
                if len(before["queue"]) == 1 and now.get("id") else {"label": "Go back", "action": "previous"}}[action]
    return {"kind": "did", "did": action, "text": words, "level": value if action == "volume" else None,
            "about": now.get("title") if action in ("next", "previous", "pause", "play") else None, "undo": undo or None}


def asks(card):
    """Whether this card waits for a yes: a suggestion, or something added that could play now."""
    return card["did"] == "offer" or card["did"] == "add" and bool(card["ask"])


def doing(cards):
    """run(), with a card for each thing it did. A suggestion only gets a card."""
    def do(action, value=None):
        before = state()
        if action != "offer":
            run(action, value)
        cards.append(card(action, value, before))
    return do


def understand(text):
    """Turn typed or spoken words into (action, value, reply)."""
    link = re.search(r"https?://\S+", text)
    if link:
        url = urllib.parse.urlparse(link[0])
        query = urllib.parse.parse_qs(url.query)
        host = (url.hostname or "").removeprefix("www.").removeprefix("m.").removeprefix("music.")
        if host in ("youtube.com", "youtu.be"):
            if "list" in query and LIST_ID.fullmatch(query["list"][0]):
                return "playlist", query["list"][0], "Playing that playlist"
            last = url.path.rstrip("/").split("/")[-1]
            video = query.get("v", [last])[0]
            if VIDEO_ID.fullmatch(video):
                return "video", video, "Playing that video"
        raise Problem("That link isn't a YouTube video or playlist.")

    words = re.sub(r"[^\w\s%]", "", text.lower()).strip()
    words = re.sub(r"\b(please|the|tv|video|videos|this|it|a|song)\b", " ", words)
    words = " ".join(words.split())
    level = re.search(r"\bvolume\b.*?(\d+)", words)
    if level:
        n = min(100, int(level[1]))
        return "volume", n, f"Volume {n}"
    now = read_volume() or 0
    if re.fullmatch(r"(turn )?(volume )?up|louder|turn (up )?volume up|turn up( volume)?", words):
        return "volume", min(100, now + 10), f"Volume {min(100, now + 10)}"
    if re.fullmatch(r"(turn )?(volume )?down|quieter|turn volume down|turn down( volume)?", words):
        return "volume", max(0, now - 10), f"Volume {max(0, now - 10)}"
    for pattern, action, reply in (
        (r"mute|silence", "volume", "Volume 0"),
        (r"pause|hold on|wait", "pause", ai.DID["pause"]),
        (r"(turn |switch )?off|stop( playing)?|close|turn off", "stop", ai.DID["stop"]),
        (r"next( one)?|skip( one)?", "next", ai.DID["next"]),
        (r"(go |take me )?(back )?(to )?home( ?screen| page)?|(main )?menu|(open |show )?(tv )?guide", "home", ai.DID["home"]),
        (r"previous( one)?|back|go back|last one", "previous", ai.DID["previous"]),
        (r"play|resume|continue|unpause|(turn |switch )?on|start", "play", ai.DID["play"]),
    ):
        if re.fullmatch(pattern, words):
            return action, 0 if action == "volume" else None, reply
    wanted = set(re.sub(r"^(play|put on|switch to|change to)\s+|\bplaylist\b", "", words).split())
    if wanted:
        for p in load()["playlists"]:
            if wanted <= set(re.sub(r"[^\w\s]", "", p["name"].lower()).split()):
                return "playlist", p["id"], "Playing " + p["name"]
    raise Unknown("I don't know that one yet. Try “pause”, “next”, “volume 40”, "
                  "a playlist's name, or paste a YouTube link.")


DISMISS = re.compile(r"(please )?((close|hide|dismiss|clear|remove|get rid of) (the |that |this )?"
                     r"(prompt|card|pop ?up|box|window|message|suggestions?)|never ?mind|cancel|go away)( please)?")


def say(text, guest=False):
    """Do what someone typed or said. Returns the reply and its cards."""
    if DISMISS.fullmatch(" ".join(re.sub(r"[^\w\s]", "", text.lower()).split())):
        stop_choosing()
        send("dismiss")
        return "Closed", []
    if ai.declined(text, guest):
        kept = any(p.get("added") for p in (ai.guest_offered if guest else ai.offered))
        if not kept:  # so "take it out" still knows what was added
            ai.forget_offer(guest)
        stop_choosing()
        send("dismiss")
        return "Okay, it's in the queue for later" if kept else "Okay", []
    cards = []
    with lock:
        picks = scrolled_to() if choosing() and choice["guest"] == guest else None

    def yes(action, value):
        if picks:
            show_choice(starting=True)  # the same card says it's coming
            stop_choosing()
        doing(cards)(action, value)
    try:
        said = ai.accept(text, state(), yes, guest=guest, picks=picks)
        if not said:
            action, value, said = understand(text)
            doing(cards)(action, value)
            if action in STARTS:
                ai.forget_offer(guest)
        return said, cards
    except Unknown:
        if not text or not ai.keys():
            raise
    if not mic["recorder"]:
        mic["until"] = 0  # the AI's steps take over the remote's screen
    stop_choosing()
    steps, record, began = Steps(text, guest), {}, time.time()
    chat, said = ai.history, None
    cards = steps.now["cards"]
    try:
        said = ai.ask(text, {**state(), "looking": picks and picks[0]["title"]}, doing(cards), steps.show, record, guest=guest)
    except Exception as e:
        record["error"] = str(e) or repr(e)
        raise
    finally:
        steps.finish(record.get("error") or said or "")
        if not guest:
            keep_talk(steps.now, record.get("error") or said or "", "error" in record, chat)
        journal.write({**record, "seconds": time.time() - began}, guest=guest)
    if any(map(asks, cards)):
        start_choosing(steps.now["results"], guest)
    return said, cards


# Talking to it, with a microphone plugged into the Pi

def microphone():
    """The first microphone, as arecord wants it, or None."""
    try:
        with open("/proc/asound/pcm", encoding="utf-8") as f:
            found = re.search(r"^(\d+)-(\d+):.*\bcapture\b", f.read(), re.M)
    except OSError:
        return None
    return found and f"plughw:{int(found[1])},{int(found[2])}"


def record(device):
    return subprocess.Popen(["arecord", "-q", "-D", device, "-t", "raw", "-f", "S16_LE", "-r", "16000", "-c", "1",
                             "-d", str(LISTEN)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def mute(on):
    sh("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if on else "0")


def loudness(sound):
    """From 0 for a quiet room to 1 for a clear voice."""
    peak = max(map(abs, array.array("h", sound[:len(sound) // 2 * 2])[::4]), default=0)
    return round(max(0, min(1, (20 * math.log10(peak + 1) - 40) / 28)), 2)


def mic_says(top, bottom, seconds, step="over", words=None):
    """Tell the remote's screen and the TV how the listening goes. The TV gets all the words, the remote the end of them."""
    # What you say about a suggestion goes on the same card.
    send("hear", step=step, label=top.rstrip("."), words=bottom if words is None else words, follow=choosing())
    mic.update(says=(top, plain(bottom)), until=time.time() + seconds)
    nudge()


def talk():
    """Start listening. It stops when the knob is let go, or after LISTEN seconds if that never gets here."""
    if not (ai.keys() or {}).get("cloudflare"):
        mic_says("Can't listen yet", "Add the Cloudflare key", 6)
        raise Problem("Add the Cloudflare key first.")
    device = microphone()
    if not device:
        mic_says("No microphone", "Plug it into the Pi", 6)
        raise Problem("There's no microphone on the Pi.")
    close_page()  # so you see your words
    with lock:
        if mic["recorder"]:
            return
        recorder = record(device)
        mic.update(recorder=recorder, let_go=False, words="")
        if choosing():
            choice["until"] = time.time() + LISTEN + 60  # they stay up while you talk
        mic_says("Listening...", "Let go when done", LISTEN + 5, "listening", "")
    threading.Thread(target=listen, args=(recorder,), daemon=True).start()
    mute(True)
    if mic["recorder"] is not recorder:
        mute(False)  # it ended while the TV was being muted


def let_go():
    with lock:
        recorder = mic["recorder"]
        mic["let_go"] = True
    if recorder:
        threading.Timer(.15, recorder.terminate).start()  # the last word is still on its way


def show_words(recorder, sound):
    """While someone talks, show what it has heard so far."""
    sent = 0
    while mic["recorder"] is recorder:
        if len(sound) - sent < max(22400, sent // 5):  # 0.7 seconds more, or longer as it gets longer
            time.sleep(.05)
            continue
        sent = len(sound)
        try:
            words = ai.hear_so_far(bytes(sound))
        except (ai.AIProblem, OSError):
            return  # the real answer comes at the end anyway
        with lock:
            if words and mic["recorder"] is recorder:
                mic["words"] = words
                mic_says("Listening...", words[-16:], LISTEN + 5, "listening", words)


def listen(recorder):
    """Record until the knob is let go, then do what it says."""
    sound = bytearray()
    threading.Thread(target=show_words, args=(recorder, sound), daemon=True).start()
    try:
        try:
            while True:
                more = recorder.stdout.read(3200)  # a tenth of a second
                if not more:
                    break
                sound += more
                send("level", level=loudness(more))
            recorder.wait()
        finally:
            with lock:
                mic["recorder"] = None
            mute(False)
        if not sound and not mic["let_go"]:
            return mic_says("No sound from it", "Replug the microphone", 8)
        if len(sound) < 16000:  # half a second
            return mic_says("Too short", "Hold while talking", 5)
        mic_says("One moment...", mic["words"][-16:], 30, "working", mic["words"])
        try:
            text = ai.hear(bytes(sound))
        except (ai.AIProblem, OSError):
            text = mic["words"]
            if not text:
                raise
        if not text:
            return mic_says("Didn't hear you", "Hold and try again", 6)
        mic_says("You said", text, 5, "said", text)
        say(text)
    except (Problem, ai.AIProblem) as e:
        mic_says("Didn't work", str(e), 8)
    except Exception as e:
        print("error:", repr(e), file=sys.stderr, flush=True)
        mic_says("Didn't work", "Try again", 6)
    finally:
        with lock:
            if choosing() and not mic["recorder"]:
                choice["until"] = time.time() + CHOOSE
        nudge()


# Web

def allowed_host(host):
    """Only answer to our own names, so other websites can't reach us through your browser."""
    name = host.rsplit(":", 1)[0].lower()
    try:
        ipaddress.ip_address(name)
        return True  # websites can't pose as a bare address
    except ValueError:
        pass
    me = socket.gethostname().lower().removesuffix(".local")
    return name in ("localhost", me, me + ".local") or re.fullmatch(
        re.escape(me) + r"\.[a-z0-9-]+\.ts\.net", name) is not None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    guest = False
    timeout = 60
    disable_nagle_algorithm = True  # send small answers right away

    def log_message(self, *args):
        pass

    def reply(self, code, body, kind="application/json", cookie=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        small = len(data) > 2000 and not kind.startswith("image/") and "gzip" in self.headers.get("Accept-Encoding", "")
        if small:
            data = gzip.compress(data, 4)
        self.send_response(code)
        self.send_header("Content-Type", kind)
        if small:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie:
            self.send_header("Set-Cookie", f"pass={cookie}; Max-Age={GUEST_HOURS * 3600}; Path=/; HttpOnly; SameSite=Strict")
        self.end_headers()
        self.wfile.write(data)

    def from_tv(self):
        return not self.guest and self.headers.get("Host", "").split(":")[0] == "localhost"

    def let_in(self):
        """Your own devices are always in. Guests need a pass."""
        if not self.guest:
            return True
        m = re.search(r"(?:^|; )pass=([\w-]+)", self.headers.get("Cookie", ""))
        with lock:
            return bool(m) and passes.get(m[1], 0) > time.time()

    def state(self):
        order = time.monotonic()  # so a remote can tell which of two answers is newer
        now = state()
        if self.guest and now["steps"] and not now["steps"]["guest"]:
            now["steps"] = None  # what you asked for is yours
        return {**now, "guest": self.guest, "order": order}

    def do_GET(self):
        if not allowed_host(self.headers.get("Host", "")):
            return self.reply(403, {"error": "Unknown address"})
        path = self.path.split("?")[0]
        page = PAGES.get(path)
        if self.guest:
            page = None if path != "/" else page if self.let_in() else "guest.html"
        if path == "/icon.png":
            with open(os.path.join(HERE, "www", "icon.png"), "rb") as f:
                return self.reply(200, f.read(), "image/png")
        if path in ("/by-dcldev.png", "/by-dcldev-white.png"):
            name = path.lstrip("/")
            with open(os.path.join(HERE, "www", name), "rb") as f:
                return self.reply(200, f.read(), "image/png")
        if page:
            with open(os.path.join(HERE, "www", page), "rb") as f:
                return self.reply(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/words":
            if not is_remote(self.headers.get("X-Remote-Key", "")):
                return self.reply(401, {"error": "Not the remote"})
            return self.words()
        if not self.let_in():
            return self.reply(401, {"error": "Ask for a new code"})
        if path == "/api/state":
            return self.reply(200, self.state())
        if path == "/api/live":
            return self.live()
        if path == "/api/chat":
            return self.reply(200, {"chat": [] if self.guest else load_chat()})
        if path == "/api/screen":
            # Only the player, never the desktop behind it.
            shot = screen.picture() if tv["events"] else None
            return self.reply(200, shot, "image/jpeg") if shot else self.reply(404, {"error": "Nothing to see"})
        if path == "/api/events" and self.from_tv():
            return self.events()
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = -1
        if not 0 <= size <= (150000 if self.path == "/api/frame" and self.from_tv() else 10000):
            self.close_connection = True
            return self.reply(413, {"error": "Too big"})
        raw = self.rfile.read(size)
        # Browsers won't let another website send this header here.
        if not allowed_host(self.headers.get("Host", "")) or self.headers.get("X-Bedroomtv") != "1":
            return self.reply(403, {"error": "Not allowed"})
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "Bad request"})
        try:
            said, cards = None, []
            if self.path == "/api/code":
                show_code()
                return self.reply(200, {"tv": state()["tv"]})
            if self.path == "/api/frame" and self.from_tv():
                try:
                    take_frame(body)
                except ValueError:
                    raise Problem("That's not a picture.")
                return self.reply(200, {})
            if self.path == "/api/join" and self.guest:
                return self.reply(200, {}, cookie=join(body.get("code")))
            if self.path == "/api/press":
                if not is_remote(self.headers.get("X-Remote-Key", "")):
                    return self.reply(401, {"error": "Not the remote"})
                pressed(body.get("press"), body.get("steps", 0))
                return self.reply(200, {})
            if not self.let_in():
                return self.reply(401, {"error": "Ask for a new code"})
            if self.guest and body.get("action") == "forget":
                raise Problem("Guests can't remove playlists.")
            if self.path == "/api/do":
                run(body.get("action"), body.get("value"))
                if body.get("action") in STARTS:
                    ai.forget_offer(self.guest)
            elif self.path == "/api/say":
                said, cards = say(str(body.get("text", ""))[:500].strip(), self.guest)
            elif self.path == "/api/new" and not self.guest:
                new_chat()
                return self.reply(200, {})
            elif self.path == "/api/look":
                if not ai.keys():
                    raise Problem("The AI needs its keys first.")
                with lock:
                    code_showing = guest["until"] - time.time() > 180
                record, began = {}, time.time()
                try:
                    if tv["events"]:
                        found = ai.look(state(), record, picture=not code_showing, guest=self.guest)
                    elif self.guest:
                        raise Problem("The TV is off.")
                    else:
                        found = ai.suggest(journal.requests(), record)
                except Exception as e:
                    if record:
                        record["error"] = str(e) or type(e).__name__
                    raise
                finally:
                    if record:
                        journal.write({**record, "seconds": time.time() - began}, guest=self.guest)
                return self.reply(200, found)
            elif self.path == "/api/search":
                words = str(body.get("text", ""))[:200].strip()
                if not words or not ai.keys():
                    raise Problem("Search needs its key first." if words else "Type something to search for.")
                return self.reply(200, {"results": ai.browse(words)})
            elif self.path == "/api/splash" and self.from_tv():
                send("remotesplash")
                return self.reply(200, {})
            elif self.path == "/api/pick" and self.from_tv():
                picked(body)
                return self.reply(200, {})
            elif self.path == "/api/report" and self.from_tv():
                with lock:
                    tv["heard"] = tv["told"] = time.time()
                    tv["status"] = {k: body.get(k) for k in (
                        "playing", "title", "error", "list", "id", "channel", "at", "length", "picks", "spot", "page")}
                    if type(body.get("page")) is bool and time.time() - home["paged"] > (1 if home["page"] else 3):
                        home["page"] = body["page"]
                        if bool(body.get("grid")) != (home["grid"] is not None):  # one of the two started over
                            home["grid"] = None
                            send("grid", close=True)
                    # Where to pick up after a restart
                    if body.get("picks"):
                        tv["last"] = {"cmd": "queue", "ids": body["picks"], "at": body.get("spot")}
                    elif tv["last"] and "at" in tv["last"]:
                        tv["last"] = None
                    if body.get("id") and body.get("title"):
                        ai.remember(body["id"], body["title"], body.get("channel") or "")
                        # Only what you stayed on for a bit
                        if body.get("playing") and tv["kept"] != body["id"] and (body.get("at") or 0) > 20:
                            keep_recent(body["id"], body["title"], body.get("channel") or "")
                    # Just after a press, the page may not have heard yet.
                    if not body.get("home"):
                        if time.time() - home["opened"] > 3:
                            home["on"] = False
                    else:
                        if not body.get("id"):
                            tv["last"] = None
                        if home["on"]:
                            watch_home()
                        elif time.time() - home["left"] > 3:
                            open_home()
                return self.reply(200, {})
            else:
                return self.reply(404, {"error": "Not found"})
            self.reply(200, {**self.state(), "said": said, "cards": cards})
        except (Problem, ai.AIProblem) as e:
            self.reply(400, {"error": str(e)})
        except Exception as e:
            print("error:", repr(e), file=sys.stderr, flush=True)
            self.reply(500, {"error": "Something went wrong on the Pi."})
        finally:
            nudge()

    def stream(self):
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def live(self):
        """Keep a line open to a remote: what's on whenever it changes, and a beat every 2 seconds so it can tell the line is up."""
        self.stream()
        last = began = None
        try:
            while self.let_in():
                seen = changes
                now = self.state()
                at, playing = now["now"].get("at"), now["now"].get("playing")
                # A video that just keeps playing isn't news. A jump in it is.
                start = (at or 0) - (now["order"] if playing else 0)
                what = {**now, "order": None, "now": {**now["now"], "at": None}}
                if what != last or abs(start - began) > 1.5:
                    last, began = what, start
                    self.wfile.write(f"data: {json.dumps(now)}\n\n".encode())
                else:
                    self.wfile.write(b"event: beat\ndata: 1\n\n")
                self.wfile.flush()
                with changed:
                    changed.wait_for(lambda: changes != seen, timeout=2)
        except OSError:
            pass  # the remote was closed

    def words(self):
        """Keep a line open to the physical remote's screen: is the TV on, and two lines of text."""
        remote_arrived()
        nudge()
        self.stream()
        busy, ended = False, 0
        try:
            while True:
                seen, now = changes, state()
                done = not now["steps"] or now["steps"]["done"]
                if busy and done:
                    ended = time.time()
                busy = not done
                top, bottom = mic["says"] if time.time() < mic["until"] else two_lines(now, time.time() - ended < ANSWER)
                self.wfile.write(f"{int(now['tv'] == 'on')}\t{top}\t{bottom}\n".encode())
                self.wfile.flush()
                with changed:
                    changed.wait_for(lambda: changes != seen, timeout=2)
        except OSError:
            pass  # the remote went to sleep
        finally:
            remote_left()
            nudge()

    def events(self):
        """Keep a line open to the player page and send it commands."""
        mine = queue.Queue()
        with lock:
            tv.update(events=mine, status={}, starting=0, lost=None, heard=time.time())
            home.update(on=False, opened=0)  # the page says if it's there
            if tv["pending"]:
                mine.put(tv["pending"])
                tv["pending"] = None
            if guest["until"] - time.time() > 180:  # asked for in the last two minutes
                mine.put(code_card())
        print("The player page connected.", file=sys.stderr, flush=True)
        nudge()
        self.stream()
        try:
            self.wfile.write(b"retry: 500\n\n")  # come back quickly after a restart
            while tv["events"] is mine:
                try:
                    line = "data: " + json.dumps(mine.get(timeout=2))
                except queue.Empty:
                    line = ": still here"  # fails once the player is closed
                self.wfile.write((line + "\n\n").encode())
                self.wfile.flush()
        except OSError as e:
            print("Lost the player page:", repr(e), file=sys.stderr, flush=True)
        finally:
            with lock:
                if tv["events"] is mine:
                    tv.update(events=None, status={}, lost=time.time())
                    home["page"] = False
            nudge()


class GuestHandler(Handler):
    guest = True


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--playlist":
        add_playlist(sys.argv[2])
    elif len(sys.argv) >= 4 and sys.argv[1] == "--page":
        set_page(sys.argv[2], sys.argv[3], sys.argv[4:])
    else:
        ai.start_usage()
        ThreadingHTTPServer.daemon_threads = True
        for_guests = ThreadingHTTPServer(("0.0.0.0", GUEST_PORT), GuestHandler)
        threading.Thread(target=for_guests.serve_forever, daemon=True).start()
        recall()
        mute(False)  # in case it stopped while listening
        tv["lost"] = time.time()  # in case a player is already running
        threading.Thread(target=keep_watch, daemon=True).start()
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
