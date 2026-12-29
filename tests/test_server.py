"""Run with: python3 -m unittest discover tests"""
import subprocess
import gzip
import base64
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

tmp = tempfile.mkdtemp()
os.environ["BEDROOMTV_SETTINGS"] = os.path.join(tmp, "settings.json")
os.environ.setdefault("BEDROOMTV_JOURNAL", os.path.join(tmp, "journal"))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import server  # noqa: E402

LAKERS, CHILL = "PL21CAA9F35607F64C", "PLabcdefghijkl"
ran = []


def fake_sh(*cmd):
    ran.append(cmd)
    return SimpleNamespace(returncode=0, stdout="Volume: 0.70")


class Remote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.sh = fake_sh
        server.playlist_name = lambda i: {LAKERS: "Lakers 2008", CHILL: "Chill beats"}.get(i, i)
        ThreadingHTTPServer.daemon_threads = True
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.web.server_port
        cls.guests = ThreadingHTTPServer(("127.0.0.1", 0), server.GuestHandler)
        for web in (cls.web, cls.guests):
            threading.Thread(target=web.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for web in (cls.web, cls.guests):
            web.shutdown()
            web.server_close()

    def setUp(self):
        ran.clear()
        server.tv.update(events=None, status={}, pending=None, starting=0, steps=None, lost=None, last=None)
        server.remote.update(lines=0)
        server.volume.update(level=None, read=0)
        server.guest.update(code=None, until=0, tries=0, next=0)
        server.passes.clear()
        server.save({"playlists": [{"id": LAKERS, "name": "Lakers 2008"}], "current": LAKERS})

    def call(self, path, body=None, host="localhost", mark=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host, **({"X-Bedroomtv": "1"} if mark else {})}
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data) if "json" in r.getheader("Content-Type") else data

    def do(self, action, value=None):
        return self.call("/api/do", {"action": action, "value": value})

    def player(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/events", headers={"Host": "localhost"})
        r = c.getresponse()
        self.addCleanup(c.close)
        self.addCleanup(r.close)  # letting go of it hangs up

        def command():
            while True:
                line = r.readline().decode()
                if line.startswith("data: "):
                    return json.loads(line[6:])
        return command

    def test_pages(self):
        self.assertIn(b"Playlists", self.call("/")[1])
        self.assertIn(b"iframe_api", self.call("/tv")[1])
        self.assertEqual(self.call("/../server.py")[0], 404)

    def test_other_websites_are_refused(self):
        self.assertEqual(self.call("/api/state", host="evil.com")[0], 403)
        self.assertEqual(self.call("/api/do", {"action": "stop"}, host="evil.com")[0], 403)
        self.assertEqual(self.call("/api/do", {"action": "stop"}, mark=False)[0], 403)
        self.assertEqual(ran, [])

    def test_only_the_tv_page_can_be_the_tv(self):
        name = server.socket.gethostname().removesuffix(".local")
        self.assertEqual(self.call("/api/state", host=name)[0], 200)
        self.assertEqual(self.call("/api/state", host=name + ".tail1.ts.net")[0], 200)
        self.assertEqual(self.call("/api/events", host=name)[0], 404)
        self.assertEqual(self.call("/api/report", {}, host=name)[0], 404)

    def test_buttons_reach_the_player(self):
        command = self.player()
        for action in ("pause", "play", "next", "previous"):
            self.assertEqual(self.do(action)[0], 200)
            self.assertEqual(command(), {"cmd": action})
        self.assertEqual(self.do("start")[1]["tv"], "on")
        self.assertNotIn(("systemctl", "--user", "start", server.UNIT), ran)
        self.assertEqual(self.do("stop")[1]["tv"], "off")

    def test_play_starts_the_player_but_pause_does_not(self):
        self.assertEqual(self.do("pause")[0], 400)
        self.assertEqual(self.do("play")[1]["tv"], "starting")
        self.assertIn(("systemctl", "--user", "start", server.UNIT), ran)

    def test_video_waits_for_the_player(self):
        self.assertEqual(self.do("video", "xBWW6DLUUFA")[1]["tv"], "starting")
        self.assertEqual(self.player()(), {"cmd": "video", "id": "xBWW6DLUUFA"})

    def test_playlists(self):
        command = self.player()
        s = self.do("playlist", CHILL)[1]
        self.assertEqual((s["current"], len(s["playlists"])), (CHILL, 2))
        self.assertEqual(command(), {"cmd": "playlist", "id": CHILL})
        self.assertEqual(self.do("forget", CHILL)[0], 400)
        self.assertEqual(len(self.do("forget", LAKERS)[1]["playlists"]), 1)

    def ask(self, path, body=None, cookie=None, host="bedroomtv.local"):
        """A guest's request. Returns (status, body, cookie)."""
        c = http.client.HTTPConnection("127.0.0.1", self.guests.server_port, timeout=5)
        headers = {"Host": host.replace("bedroomtv", server.socket.gethostname().removesuffix(".local")), "X-Bedroomtv": "1"}
        if cookie:
            headers["Cookie"] = cookie
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, (r.getheader("Set-Cookie") or "").split(";")[0]

    def test_guests_need_the_code(self):
        for path in ("/api/state", "/api/events", "/tv"):
            self.assertIn(self.ask(path, host="localhost")[0], (401, 404))
        self.assertEqual(self.ask("/api/do", {"action": "stop"})[0], 401)
        self.assertEqual(self.ask("/api/say", {"text": "off"})[0], 401)
        self.assertEqual(self.ask("/api/report", {}, host="localhost")[0], 401)
        self.assertEqual(self.ask("/api/state", cookie="pass=made-up")[0], 401)
        self.assertEqual(self.ask("/api/join", {"code": None})[0], 400)
        self.assertEqual(ran, [])
        self.assertIn(b"Enter the code", self.ask("/")[1])
        self.assertTrue(self.ask("/icon.png")[1].startswith(b"\x89PNG"))

    def test_guest_joins(self):
        command = self.player()
        status, data, _ = self.ask("/api/code", {})
        self.assertEqual((status, json.loads(data)), (200, {"tv": "on"}))  # the code isn't in the reply
        code = command()["code"]
        status, _, cookie = self.ask("/api/join", {"code": code})
        self.assertEqual(status, 200)
        self.assertEqual(command(), {"cmd": "hidecode"})
        self.assertIn(b"Playlists", self.ask("/", cookie=cookie)[1])
        self.assertEqual(self.ask("/api/do", {"action": "next"}, cookie)[0], 200)
        self.assertEqual(command(), {"cmd": "next"})
        self.assertEqual(self.ask("/api/do", {"action": "forget", "value": CHILL}, cookie)[0], 400)
        for path in ("/api/events", "/api/report", "/tv"):
            self.assertEqual(self.ask(path, {} if "report" in path else None, cookie, "localhost")[0], 404, path)
        server.passes.update({k: 0 for k in server.passes})
        self.assertEqual(self.ask("/api/state", cookie=cookie)[0], 401)

    def press(self, button, key=None, steps=0):
        c = http.client.HTTPConnection("127.0.0.1", self.guests.server_port, timeout=5)
        c.request("POST", "/api/press", json.dumps({"press": button, "steps": steps}),
                  {"Host": "192.168.1.20:8080", "X-Bedroomtv": "1", **({"X-Remote-Key": key} if key is not None else {})})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_physical_remote(self):
        key = "k" * 43
        self.assertEqual(self.press("check", key), 401)  # no key on the Pi, no remote
        self.addCleanup(os.remove, server.REMOTE_KEY)
        with open(server.REMOTE_KEY, "w") as f:
            f.write("")
        self.assertEqual(self.press("check", ""), 401)  # an empty file isn't a key
        with open(server.REMOTE_KEY, "w") as f:
            f.write(key + "\n")
        command = self.player()
        for wrong in (None, "", "x" * 43, "é"):
            self.assertEqual(self.press("next", wrong), 401)
        self.assertEqual(self.press("check", key), 200)
        self.assertEqual(ran, [])
        server.tv["status"] = {"playing": True, "title": "x", "page": False}
        self.addCleanup(server.home.update, on=False, left=0, opened=0, items=[], spot=0, busy=False)
        self.addCleanup(setattr, server, "look_things_up", server.look_things_up)
        server.look_things_up = lambda ideas=False: None
        self.assertEqual(self.press("playpause", key), 200)
        self.assertTrue(command()["open"])  # one press opens the guide
        server.home["on"] = False
        self.assertEqual(self.press("next", key), 200)
        self.assertEqual(command(), {"cmd": "next"})
        self.assertEqual(self.press("turn", key, 3), 200)
        self.assertEqual(command(), {"cmd": "volume", "level": 76})
        self.assertEqual(self.press("turn", key, -100), 200)
        self.assertEqual(command(), {"cmd": "volume", "level": 0})
        for steps in ("3", None, True, 101):
            self.assertEqual(self.press("turn", key, steps), 400)
        for other in ("stop", "forget", None, ["next"]):
            self.assertEqual(self.press(other, key), 400)

    def test_guessing_the_code(self):
        self.ask("/api/code", {})
        code = server.guest["code"]
        for _ in range(5):
            self.assertEqual(self.ask("/api/join", {"code": "x"})[0], 400)
        self.assertEqual(self.ask("/api/join", {"code": code})[0], 400)
        self.assertEqual(self.ask("/api/code", {})[0], 400)  # has to wait for a new one

    def test_code_waits_for_the_player(self):
        self.assertEqual(json.loads(self.ask("/api/code", {})[1]), {"tv": "starting"})
        self.assertEqual(self.player()()["code"], server.guest["code"])

    def test_whats_playing(self):
        command = self.player()
        server.ai.seen["xBWW6DLUUFA"] = {"title": "Kobe", "channel": "NBA"}
        self.call("/api/report", {"playing": True, "id": "xBWW6DLUUFA", "title": "Kobe", "at": 30, "length": 60,
                                  "picks": ["xBWW6DLUUFA", "aaaaaaaaaaa"], "spot": 0})
        s = self.call("/api/state")[1]
        self.assertEqual([q["title"] for q in s["queue"]], ["Kobe", ""])
        self.assertTrue(30 <= s["now"]["at"] < 32)
        self.assertEqual(self.do("seek", 45.5)[0], 200)
        self.assertEqual(command(), {"cmd": "seek", "to": 45})
        for action, playing in (("pause", False), ("play", True)):
            now = self.do(action)[1]["now"]
            self.assertEqual(now["playing"], playing)
            self.assertTrue(45 <= now["at"] < 47)
            command()
        self.assertEqual(self.do("jump", 1)[0], 200)
        self.assertEqual(command(), {"cmd": "jump", "to": 1})
        for bad in ("5", None, True, -1, float("inf")):
            self.assertEqual(self.do("seek", bad)[0], 400)

    def test_queue_changes(self):
        command, a = self.player(), "xBWW6DLUUFA"
        self.assertEqual(self.do("add", a)[0], 200)
        self.assertEqual(command(), {"cmd": "add", "id": a})
        self.do("upnext", a)
        self.assertEqual(command(), {"cmd": "add", "id": a, "next": True})
        for action in ("remove", "raise"):
            self.assertEqual(self.do(action, {"spot": 1, "id": a})[0], 200)
            self.assertEqual(command(), {"cmd": action, "spot": 1, "id": a})
            for bad in (None, 1, {"spot": "1", "id": a}, {"spot": 1, "id": "x"}, {"id": a}):
                self.assertEqual(self.do(action, bad)[0], 400)
        self.assertEqual(self.do("add", "nope")[0], 400)
        self.assertEqual(self.do("add", {"ids": [a, a], "ask": ""})[0], 200)
        self.assertEqual([command(), command()], [{"cmd": "add", "id": a}] * 2)
        self.assertEqual(self.do("now", [a])[0], 200)
        self.assertEqual(command(), {"cmd": "now", "ids": [a]})
        self.assertEqual(self.do("take_out", [a])[0], 200)
        self.assertEqual(command(), {"cmd": "takeout", "ids": [a]})
        self.assertEqual(self.do("now", ["nope"])[0], 400)

    def stand_in(self, name, new):
        self.addCleanup(setattr, server.ai, name, getattr(server.ai, name))
        setattr(server.ai, name, new)

    def test_journal_keeps_your_requests_but_not_a_guests(self):
        def ask(text, state, run, show, record, guest):
            self.assertEqual(guest, text == "a guest wish")
            record.update(asked=text, tokens_in=10)
            if "broken" in text:
                raise server.ai.AIProblem("No luck")
            return "Playing it"
        self.stand_in("keys", lambda: {"claude": "x", "youtube": "y"})
        self.stand_in("ask", ask)
        before = len(server.journal.read())
        self.assertEqual(self.call("/api/say", {"text": "my own wish"})[1]["said"], "Playing it")
        self.assertEqual(self.call("/api/say", {"text": "my broken wish"})[0], 400)
        self.ask("/api/code", {})
        cookie = self.ask("/api/join", {"code": server.guest["code"]})[2]
        self.assertEqual(self.ask("/api/say", {"text": "a guest wish"}, cookie)[0], 200)
        mine, broken, guest = server.journal.read()[before:]
        self.assertEqual(mine["asked"], "my own wish")
        self.assertEqual(broken["error"], "No luck")
        self.assertTrue(guest["guest"])
        self.assertNotIn("wish", json.dumps(guest))

    def test_failed_look_counts_in_status(self):
        def broken(state, record, picture, guest):
            record.update(asked="(looked at the TV)", tokens_in=25)
            raise server.ai.AIProblem("No luck")
        self.stand_in("keys", lambda: True)
        self.stand_in("look", broken)
        self.player()
        self.assertEqual(self.call("/api/look", {})[0], 400)
        entry = server.journal.read()[-1]
        self.assertEqual(entry["error"], "No luck")
        self.assertIn("1 failed", server.journal.status([entry]))

    def test_look_keeps_the_guest_code_out_of_the_picture(self):
        seen = []

        def look(state, record, picture, guest):
            seen.append(picture)
            return {"id": "x", "see": "a", "say": "b", "ideas": []}
        self.stand_in("keys", lambda: {"claude": "x", "youtube": "y"})
        self.stand_in("look", look)
        self.player()
        server.guest["until"] = 0
        self.assertEqual(self.call("/api/look", {})[1]["say"], "b")
        self.call("/api/code", {})
        self.call("/api/look", {})
        self.assertEqual(seen, [True, False])
        self.assertEqual(self.ask("/api/look", {})[0], 401)  # guests need a pass

    def test_chat_survives_a_restart_and_is_yours(self):
        def ask(text, state, run, show, record, guest):
            show("Thinking")
            return "Did " + text
        self.stand_in("keys", lambda: {"claude": "x", "youtube": "y"})
        self.stand_in("ask", ask)
        server.new_chat()
        for n in range(server.TALKS + 2):
            self.call("/api/say", {"text": f"unusual wish {n}"})
        self.ask("/api/code", {})
        cookie = self.ask("/api/join", {"code": server.guest["code"]})[2]
        self.assertIsNone(json.loads(self.ask("/api/state", cookie=cookie)[1])["steps"])
        self.ask("/api/say", {"text": "a guest wish"}, cookie)
        self.assertEqual(json.loads(self.ask("/api/chat", cookie=cookie)[1]), {"chat": []})
        self.assertEqual(self.ask("/api/new", {}, cookie)[0], 404)
        chat = self.call("/api/chat")[1]["chat"]
        self.assertEqual((len(chat), chat[-1]["asked"], chat[-1]["lines"]), (server.TALKS, "unusual wish 13", ["Thinking"]))
        self.assertEqual(os.stat(server.CHAT).st_mode & 0o777, 0o600)
        server.ai.history.clear()
        server.recall()
        self.assertEqual(server.ai.history[-1], {"asked": "unusual wish 13", "did": "Did unusual wish 13"})
        self.assertEqual(self.call("/api/new", {})[0], 200)
        self.assertEqual((self.call("/api/chat")[1], server.ai.history), ({"chat": []}, []))

    def test_live_view_only_shows_the_player(self):
        self.addCleanup(setattr, server.screen, "picture", server.screen.picture)
        server.screen.picture = lambda: b"jpeg"
        self.assertEqual(self.call("/api/screen")[0], 404)
        self.player()
        self.assertEqual(self.call("/api/screen"), (200, b"jpeg"))
        self.assertEqual(self.ask("/api/screen")[0], 401)

    def test_search_needs_a_key_and_words(self):
        self.stand_in("keys", lambda: None)
        self.assertEqual(self.call("/api/search", {"text": "lakers"})[0], 400)
        self.assertEqual(self.ask("/api/search", {"text": "lakers"})[0], 401)

    def test_quiet_player_is_restarted(self):
        restart = ("systemctl", "--user", "restart", server.UNIT)
        self.player()
        self.do("queue", ["xBWW6DLUUFA"])
        server.tv.update(events=None, lost=time.time())
        server.rescue()
        self.assertNotIn(restart, ran)  # it gets a moment to reconnect
        server.tv["lost"] -= server.QUIET + 1
        server.rescue()
        self.assertIn(restart, ran)
        self.assertEqual(self.player()(), {"cmd": "queue", "ids": ["xBWW6DLUUFA"]})
        ran.clear()
        server.rescue()
        self.assertNotIn(restart, ran)
        server.tv["heard"] -= server.FROZEN + 1  # still connected, but silent
        server.rescue()
        self.assertIn(restart, ran)
        ran.clear()
        self.do("stop")
        server.rescue()
        self.assertNotIn(restart, ran)

    def test_volume_stays_in_range(self):
        self.assertEqual(self.do("volume", 400)[1]["volume"], 100)
        self.assertEqual(self.do("volume", -5)[1]["volume"], 0)
        self.assertEqual(self.do("volume", "loud; reboot")[0], 400)

    def test_bad_requests(self):
        for action, value in (("reboot", None), (None, None), ("playlist", "../x"), ("video", "$(id)"), ("video", None)):
            self.assertEqual(self.do(action, value)[0], 400, (action, value))
        self.assertEqual(self.call("/api/do", [1])[0], 400)

    def test_words(self):
        for text, want in {
            "Pause.": ("pause", None), "next one please": ("next", None), "Skip this": ("next", None),
            "set the volume to 40%": ("volume", 40), "turn it up": ("volume", 80), "Quieter": ("volume", 60),
            "mute": ("volume", 0), "turn off the TV": ("stop", None), "turn on the tv": ("play", None),
            "Play": ("play", None), "Put on the Lakers": ("playlist", LAKERS), "play lakers 2008": ("playlist", LAKERS),
            "https://www.youtube.com/watch?v=xBWW6DLUUFA&list=PL21CAA9F35607F64C": ("playlist", LAKERS),
            "https://youtu.be/xBWW6DLUUFA?si=abc": ("video", "xBWW6DLUUFA"),
            "https://www.youtube.com/shorts/xBWW6DLUUFA": ("video", "xBWW6DLUUFA"),
        }.items():
            with self.subTest(text):
                self.assertEqual(server.understand(text)[:2], want)
        for text in ("what's the weather", "", "https://evil.com/watch?v=xBWW6DLUUFA"):
            with self.subTest(text), self.assertRaises(server.Problem):
                server.understand(text)

    def live(self, port=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        c.request("GET", "/api/live", headers={"Host": "localhost", **headers})
        r = c.getresponse()
        self.addCleanup(c.close)

        def news(beats=False):
            while True:
                line = r.readline().decode()
                if not line or beats and line.startswith("event: beat"):
                    return None
                if line.startswith("data: {"):
                    return json.loads(line[6:])
        return r, news

    def test_remote_hears_changes_right_away(self):
        self.player()
        _, news = self.live()
        first = news()
        self.assertEqual(first["tv"], "on")
        report = {"playing": True, "title": "Kobe", "id": "xBWW6DLUUFA", "at": 10, "length": 400}
        began = time.time()
        self.call("/api/report", report)
        heard = news()
        self.assertLess(time.time() - began, .5)
        self.assertEqual(heard["now"]["title"], "Kobe")
        self.assertGreater(heard["order"], first["order"])
        self.do("pause")
        self.assertFalse(news()["now"]["playing"])
        self.do("seek", 200)
        self.assertEqual(news()["now"]["at"], 200)
        server.Steps("something calm")
        self.assertEqual(news()["steps"]["asked"], "something calm")

    def test_a_video_that_keeps_playing_is_only_a_beat(self):
        self.player()
        report = {"playing": True, "title": "Kobe", "id": "xBWW6DLUUFA", "at": 10, "length": 400}
        self.call("/api/report", report)
        _, news = self.live()
        news()
        time.sleep(.3)
        self.call("/api/report", {**report, "at": 10.3})
        self.assertIsNone(news(beats=True))

    def test_live_line_needs_a_pass(self):
        port = self.guests.server_port
        self.assertEqual(self.live(port)[0].status, 401)
        server.passes["friend"] = time.time() + 60
        server.Steps("my own request")
        r, news = self.live(port, Cookie="pass=friend")
        self.assertEqual(r.status, 200)
        self.assertIsNone(news()["steps"])  # what you asked for is yours
        server.passes.clear()
        server.nudge()
        self.assertIsNone(news())  # hung up

    def test_closed_player_is_noticed(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/events", headers={"Host": "localhost"})
        r = c.getresponse()
        self.assertEqual(self.call("/api/state")[1]["tv"], "on")
        r.close()
        c.close()
        for _ in range(40):
            if self.call("/api/state")[1]["tv"] == "off":
                return
            time.sleep(.2)
        self.fail("still on")

    def test_remote_splash_when_the_knob_connects(self):
        self.addCleanup(setattr, server, "REMOTE_KEY", server.REMOTE_KEY)
        server.REMOTE_KEY = os.path.join(tmp, "splash.key")
        with open(server.REMOTE_KEY, "w") as f:
            f.write("s" * 43)
        told = self.player()
        port = self.guests.server_port
        holders = []

        def open_words():
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/api/words", headers={"Host": "localhost", "X-Remote-Key": "s" * 43})
            r = c.getresponse()
            holders.append((c, r))
            return c, r

        open_words()
        self.assertEqual(told()["cmd"], "remotesplash")
        holders.clear()
        server.remote.update(lines=0)
        open_words()
        self.assertEqual(told()["cmd"], "remotesplash")

    def test_splash_by_hand(self):
        told = self.player()
        self.assertEqual(self.call("/api/splash", {})[0], 200)
        self.assertEqual(told()["cmd"], "remotesplash")

    def test_words_for_the_remotes_screen(self):
        self.addCleanup(setattr, server, "REMOTE_KEY", server.REMOTE_KEY)
        server.REMOTE_KEY = os.path.join(tmp, "words.key")
        with open(server.REMOTE_KEY, "w") as f:
            f.write("k" * 43)
        port = self.guests.server_port

        def line(key):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(c.close)
            c.request("GET", "/api/words", headers={"Host": "localhost", "X-Remote-Key": key})
            r = c.getresponse()
            self.addCleanup(r.close)
            return r
        self.assertEqual(line("wrong").status, 401)
        r = line("k" * 43)

        def until(words):
            for _ in range(8):
                got = r.readline().decode().rstrip("\n").split("\t")
                if got[1:] == words:
                    return got[0]
            self.fail(got)
        self.assertEqual(until(["Bedroom TV", "Off"]), "0")
        steps = server.Steps("something calm")
        until(["Thinking...", "something calm"])
        steps.show("Searching YouTube for “Beyoncé – Halo”")
        until(["Searching...", '"Beyonce - Halo"'])
        steps.show("Looking through 20 results")
        until(["Looking through", "20 results"])
        steps.show(picked={"id": "abcdefghijk", "title": "Halo"})
        until(["Found one", "Halo"])
        steps.finish("Try this. Want it on?")
        until(["AI says", "Try this. Want it on?"])
        now = {"tv": "on", "steps": steps.now, "volume": 70, "now": {"title": "Плюш\tPlush", "playing": True}}
        self.assertEqual(server.two_lines(now, False), ("Plush", "Playing   vol 70"))

    def test_talking(self):
        self.addCleanup(server.mic.update, recorder=None, let_go=False, says=("", ""), until=0)
        for name in ("microphone", "record"):
            self.addCleanup(setattr, server, name, getattr(server, name))
        for name in ("keys", "hear", "hear_so_far", "ask"):
            self.addCleanup(setattr, server.ai, name, getattr(server.ai, name))
        self.addCleanup(setattr, server, "keep_talk", server.keep_talk)
        self.addCleanup(setattr, server.journal, "write", server.journal.write)
        server.keep_talk = server.journal.write = lambda *a, **k: None

        class Recorder:
            def __init__(self, sound):
                self.sound, self.ended, self.stdout = sound, threading.Event(), self

            def read(self, size):
                now, self.sound = self.sound[:size], self.sound[size:]
                if not now:
                    self.ended.wait(5)
                return now

            def terminate(self):
                self.ended.set()

            def wait(self):
                pass

        def says(top):
            for _ in range(200):
                if server.mic["says"][0] == top and not server.mic["recorder"]:
                    return server.mic["says"][1]
                time.sleep(.01)
            self.fail(server.mic["says"])

        server.ai.keys = lambda: {"claude": "x", "youtube": "x"}
        with self.assertRaises(server.Problem):
            server.pressed("talk")  # no key
        server.ai.keys = lambda: {"claude": "x", "youtube": "x", "cloudflare": "x"}
        server.microphone = lambda: None
        with self.assertRaises(server.Problem):
            server.pressed("talk")
        says("No microphone")

        def hold(sound, let_go=True):
            ran.clear()
            recorder = Recorder(sound)
            server.record = lambda device: recorder
            server.pressed("talk")
            self.assertEqual(server.mic["says"][0], "Listening...")
            server.pressed("talk")  # a second one changes nothing
            server.pressed("talked") if let_go else recorder.terminate()

        server.microphone = lambda: "plughw:1,0"
        server.ai.hear_so_far = lambda sound: ""
        hold(b"")
        says("Too short")
        hold(b"", let_go=False)
        says("No sound from it")
        server.ai.hear = lambda sound: ""
        hold(bytes(32000))
        says("Didn't hear you")
        mutes = [cmd[-1] for cmd in ran if cmd[1] == "set-mute"]
        self.assertEqual(mutes, ["1", "0"])
        command = self.player()

        def told():
            while True:
                got = command()
                if got["cmd"] != "level":
                    return got
        server.ai.hear = lambda sound: "Next, please."
        server.ai.hear_so_far = lambda sound: "Next"
        recorder = Recorder(bytes(32000))
        server.record = lambda device: recorder
        server.pressed("talk")
        self.assertEqual(told(), {"cmd": "hear", "step": "listening", "label": "Listening", "words": "", "follow": False})
        self.assertEqual(told()["words"], "Next")  # before letting go
        self.assertEqual(server.mic["says"], ("Listening...", "Next"))
        server.pressed("talked")
        self.assertEqual(says("You said"), "Next, please.")
        self.assertEqual([(t["step"], t["words"]) for t in (told(), told())], [("working", "Next"), ("said", "Next, please.")])
        self.assertEqual(told(), {"cmd": "next"})
        self.assertEqual((server.loudness(bytes(3200)), server.loudness(b"\xff\x3f" * 1600)), (0, 1))

        def busy(*a):
            raise server.ai.AIProblem("That's all for today.")
        server.ai.hear = busy
        server.ai.hear_so_far = busy  # no live words, but it still works
        hold(bytes(32000))
        self.assertEqual(says("Didn't work"), "That's all for today.")
        asked = []
        server.ai.hear = lambda sound: "find me something calm"
        server.ai.ask = lambda text, *a, **k: asked.append(text) or "Try this."
        hold(bytes(32000))
        for _ in range(200):
            if (server.tv["steps"] or {}).get("done"):
                break
            time.sleep(.01)
        self.assertEqual((asked, server.tv["steps"]["reply"]), (["find me something calm"], "Try this."))
        self.assertEqual(server.mic["until"], 0)  # the AI's words show instead

    def test_live_view_uses_the_players_picture(self):
        self.addCleanup(server.tv["status"].clear)
        grabbed = []
        real = server.screen.subprocess.run
        self.addCleanup(setattr, server.screen.subprocess, "run", real)
        server.screen.subprocess.run = lambda *a, **k: grabbed.append(a) or (_ for _ in ()).throw(OSError())
        server.screen.last["time"] = 0
        self.addCleanup(server.screen.last.update, time=0, picture=None)
        command = self.player()
        self.do("volume", 40)
        command()
        server.tv["status"] = {"playing": True, "title": "x", "page": False}
        got = []
        t = threading.Thread(target=lambda: got.append(server.screen.picture()))
        t.start()
        self.assertEqual(command(), {"cmd": "frame"})
        big = base64.b64encode(b"\xff\xd8" + b"x" * 30000).decode()
        self.assertEqual(self.call("/api/frame", {"frame": "bm90IG9uZQ=="})[0], 400)
        self.assertEqual(self.call("/api/frame", {"frame": big}, host="bedroomtv")[0], 413)  # only the TV itself
        self.assertEqual(self.call("/api/frame", {"frame": big, "dropped": 1, "all": 9})[0], 200)
        t.join(3)
        self.assertEqual(len(got[0]), 30002)
        self.assertEqual(grabbed, [])  # no screenshot while it plays
        server.tv["status"] = {"playing": False, "title": "x", "page": False}
        server.screen.last["time"] = 0
        try:
            self.assertIsNone(server.screen.picture())
            self.assertEqual(len(grabbed), 1)  # a still picture can't skip
        except ImportError:
            pass

    def test_quick_turns_share_one_volume_change(self):
        self.addCleanup(server.volume.update, level=None, read=0, busy=False)
        self.addCleanup(setattr, server, "sh", server.sh)
        ran, go = [], threading.Event()

        def sh(*cmd):
            ran.append(cmd[-1])
            go.wait(5)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        server.sh = sh
        server.volume.update(level=40, read=time.time())
        for _ in range(5):
            server.turn_volume(1)
        self.assertEqual(server.volume["level"], 50)  # shown before the sound has changed
        go.set()
        for _ in range(100):
            if not server.volume["busy"]:
                break
            time.sleep(.02)
        self.assertFalse(server.volume["busy"])
        self.assertEqual(ran[-1], "50%")
        self.assertLessEqual(len(ran), 2)

    def test_ideas_are_kept_for_a_while(self):
        self.addCleanup(server.home.update, on=False, items=[], ideas=[], busy=False, thought=0)
        for name in ("suggest", "keys", "find_details"):
            self.addCleanup(setattr, server.ai, name, getattr(server.ai, name))
        self.addCleanup(setattr, server, "cover", server.cover)
        asked = []
        server.cover = lambda p: ""
        server.ai.keys = lambda: {"claude": "x", "youtube": "x"}
        server.ai.find_details = lambda ids: None
        server.ai.suggest = lambda *a: asked.append(1) or {"ideas": ["Quiet piano"]}
        server.home["thought"] = 0
        server.fill_home(True)
        server.fill_home(True)
        self.assertEqual((asked, server.home["ideas"]), ([1], ["Quiet piano"]))
        server.home["thought"] -= server.IDEAS
        server.fill_home(True)
        self.assertEqual(len(asked), 2)

    def test_pages_are_sent_small(self):
        c = http.client.HTTPConnection("127.0.0.1", self.guests.server_port, timeout=5)
        c.request("GET", "/", headers={"Host": "192.168.1.20:8080", "Accept-Encoding": "gzip"})
        r = c.getresponse()
        page = gzip.decompress(r.read())
        c.close()
        self.assertEqual((r.status, r.headers["Content-Encoding"]), (200, "gzip"))
        with open(os.path.join(os.path.dirname(server.__file__), "www", "guest.html"), "rb") as f:
            self.assertEqual(page, f.read())

    def test_page(self):
        """Your own page: the knob opens, turns and closes it, and nobody gets a picture of it."""
        self.addCleanup(server.home.update, on=False, left=0, opened=0, items=[], spot=0, page=False, paged=0, grid=None)
        self.addCleanup(setattr, server, "look_things_up", server.look_things_up)
        server.look_things_up = lambda ideas=False: None
        shots = []
        self.addCleanup(setattr, server.screen.subprocess, "run", server.screen.subprocess.run)
        server.screen.subprocess.run = lambda *a, **k: shots.append(a) or (_ for _ in ()).throw(OSError())
        self.addCleanup(server.screen.last.update, time=0, picture=None)
        pillow = mock.patch.dict(sys.modules, {"PIL": mock.MagicMock()})  # no picture is made here
        pillow.start()
        self.addCleanup(pillow.stop)
        with self.assertRaises(server.Problem):
            server.set_page("Mine", "http://example.com", [])
        self.assertNotIn("page", [i["kind"] for i in server.home_items()])
        server.set_page("Mine", "https://example.com/?a=1", ["Front=", "one", "two-three"])
        self.assertEqual(server.load()["playlists"][0]["id"], LAKERS)

        def report(page):
            self.assertEqual(self.call("/api/report", {"playing": False, "home": True, "page": page})[0], 200)

        def lines():
            return server.two_lines(server.state(), False)

        def seen():
            shots.clear()
            server.screen.last.update(time=0, picture=b"old")
            self.assertIsNone(server.screen.picture())
            return bool(shots)
        command = self.player()
        self.assertFalse(seen())  # the TV hasn't said what it shows
        report(False)
        self.assertEqual(command()["items"][-1]["title"], "Mine")
        self.assertTrue(seen())
        server.pressed("turn", 50)
        command()
        server.pressed("playpause")
        grid = {"cmd": "grid", "title": "Mine", "names": ["Front", "One", "Two Three"], "spot": 0}
        self.assertEqual(command(), grid)
        self.assertTrue(seen())  # only names so far
        server.pressed("turn", 9)
        self.assertEqual(command()["spot"], 3)
        self.assertEqual(lines(), ("Back to guide", "Press"))
        server.pressed("playpause")
        self.assertEqual(command(), {"cmd": "grid", "close": True})
        self.assertTrue(server.at_home())
        self.assertEqual(self.call("/api/pick", {"item": 0, "id": "https://example.com/?a=1"}, host="bedroomtv")[0], 403)  # only the TV itself
        self.assertEqual(self.call("/api/pick", {"item": 0, "id": "https://example.com/?a=1"})[0], 200)  # not what's there
        self.assertIsNone(server.home["grid"])
        for move, spot in ((-1, len(server.home["items"]) - 2), (1, len(server.home["items"]) - 1)):  # the wheel
            self.assertEqual(self.call("/api/pick", {"move": move})[0], 200)
            self.assertEqual(command()["spot"], spot)
        last = len(server.home["items"]) - 1
        self.assertEqual(self.call("/api/pick", {"item": last, "id": "https://example.com/?a=1"})[0], 200)
        command()
        self.assertEqual(command(), grid)
        self.assertEqual(lines(), ("Front", "1 of 3 - open?"))
        self.assertEqual(self.call("/api/pick", {"tile": 1})[0], 200)
        command()
        self.assertEqual(command(), {"cmd": "page", "open": "https://example.com/one?a=1"})
        self.assertFalse(seen())
        self.assertEqual(self.call("/api/screen")[0], 404)
        self.assertEqual(lines(), ("One", "Press to go back"))
        self.assertNotIn("example.com", json.dumps(server.state()))
        server.pressed("turn", -2)  # round and round
        self.assertEqual(command(), {"cmd": "page", "open": "https://example.com/two-three?a=1"})
        self.assertEqual(command()["spot"], 2)
        server.pressed("playpause")
        self.assertEqual(command(), {"cmd": "page", "close": True})
        report(True)  # sent before the page was gone
        self.assertFalse(server.home["page"])
        self.assertFalse(seen())
        report(False)
        self.assertTrue(seen())
        self.assertTrue(server.at_home())
        # Playing something from a phone, or a guest code, takes it away
        for away in (lambda: self.do("video", "abcdefghijk"), lambda: self.call("/api/code", {})):
            server.home.update(on=True, grid=None)
            server.open_page("https://example.com/")
            command()
            away()
            self.assertEqual(command(), {"cmd": "page", "close": True})
            command()
        # It was still up when the server restarted
        server.home.update(page=False, paged=0, on=True)
        report(True)
        self.assertTrue(server.home["page"])

        # The TV's page started over, so the grid isn't there
        server.home.update(page=False, paged=0, on=True, grid=1)
        report(False)
        self.assertIsNone(server.home["grid"])

    def test_guide(self):
        self.addCleanup(server.home.update, on=False, left=0, opened=0, items=[], spot=0, ideas=[], busy=False)
        self.addCleanup(server.ai.history.clear)
        self.addCleanup(lambda: os.path.exists(server.RECENT) and os.remove(server.RECENT))
        self.addCleanup(server.tv.update, kept=None, steps=None)
        self.addCleanup(setattr, server, "look_things_up", server.look_things_up)
        self.addCleanup(server.ai.details.clear)
        server.look_things_up = lambda ideas=False: None
        server.home["ideas"] = ["Quiet piano"]
        command = self.player()
        self.do("volume", 40)
        command()
        clip = "video{:06}".format

        def report(**body):
            self.assertEqual(self.call("/api/report", {"channel": "c", **body})[0], 200)

        def lines():
            return server.two_lines(server.state(), False)
        for n, at in ((1, 30), (2, 30), (3, 5)):  # the third was skipped
            report(playing=True, id=clip(n), title=f"Video {n}", at=at)
        self.assertEqual(oct(os.stat(server.RECENT).st_mode)[-3:], "600")
        report(playing=False, home=True)  # nothing on
        shown = command()
        self.assertEqual([(i["kind"], i["title"]) for i in shown["items"]],
                         [("videos", "Video 2"), ("videos", "Video 1"), ("saved", "Lakers 2008"), ("idea", "Quiet piano")])
        self.assertTrue(server.state()["home"])
        report(playing=False, home=True)  # nothing new, so nothing sent
        server.pressed("turn", 1)
        self.assertEqual(command(), {"cmd": "home", "spot": 1, "starting": False})
        self.assertEqual(lines(), ("Video 1", "Recent - play?"))
        server.pressed("turn", 50)
        self.assertEqual(command()["spot"], 3)
        with self.assertRaises(server.Problem):
            server.pressed("turn", "1")
        said = []
        self.addCleanup(setattr, server, "say", server.say)
        server.say = lambda words: (said.append(words), [])
        server.pressed("playpause")
        command()
        time.sleep(.1)
        self.assertEqual(said, ["Quiet piano"])
        # Picking an idea is a yes: what the AI suggests plays without asking again.
        self.addCleanup(server.choice.update, items=[], until=0)
        self.addCleanup(setattr, server, "play_choice", server.play_choice)
        played = []
        server.play_choice = lambda: played.append(1)
        server.choice.update(items=[{"id": clip(9), "title": "x"}], until=time.time() + 9)
        server.say = lambda words: ("Try this", [{"did": "offer"}])
        server.ask_idea("Quiet piano")
        self.assertEqual(played, [1])
        server.choice.update(items=[], until=0)
        server.pressed("turn", -1)
        command()
        server.pressed("playpause")
        self.assertTrue(command()["starting"])
        self.assertEqual(command(), {"cmd": "playlist", "id": LAKERS})
        report(playing=False, home=True)  # sent before the page heard
        self.assertFalse(server.state()["home"])

        # Over a video, with a queue
        server.ai.details[clip(5)] = {"length": 90, "line": "About it"}
        on = {"playing": True, "id": clip(4), "title": "Video 4", "at": 3, "picks": [clip(4), clip(5), clip(1)], "spot": 0}
        report(**on)
        server.pressed("playpause")  # one press opens it
        shown = command()
        self.assertTrue(shown["open"])
        self.assertFalse(server.state()["now"]["playing"])
        self.assertEqual([(i["kind"], i["id"]) for i in shown["items"][:4]],
                         [("now", clip(4)), ("queued", clip(5)), ("queued", clip(1)), ("videos", clip(2))])
        self.assertEqual((shown["items"][1]["length"], shown["items"][1]["place"]), (90, 1))
        report(**on)  # sent before the page heard
        self.assertTrue(server.at_home())
        self.assertEqual(lines(), ("Video 4", "Paused - play?"))
        server.pressed("playpause")
        self.assertEqual(command(), {"cmd": "home", "close": True})
        self.assertFalse(server.at_home())
        report(**on)
        for back in (lambda: server.pressed("previous"), lambda: self.do("play")):  # every way out plays it
            server.pressed("playpause")
            command()
            back()
            self.assertEqual(command(), {"cmd": "home", "close": True})
            self.assertTrue(server.state()["now"]["playing"])
            report(**on)
        report(**on)
        server.pressed("playpause")
        command()
        server.pressed("next")  # skips without closing it
        self.assertEqual(command(), {"cmd": "next"})
        report(**{**on, "id": clip(5), "title": "Video 5", "spot": 1}, home=True)
        moved = command()
        self.assertEqual((moved["spot"], moved["items"][0]["id"], moved["items"][1]["id"]), (0, clip(5), clip(1)))
        server.pressed("turn", 1)
        command()
        server.pressed("playpause")
        command()
        self.assertEqual(command(), {"cmd": "jump", "to": 2})
        self.do("home")
        command()
        server.go_back()
        self.assertEqual(command(), {"cmd": "home", "close": True})
        self.assertEqual([server.understand(w)[0] for w in ("take me home", "go to the home screen", "open the guide")], ["home"] * 3)

    def test_picking_with_the_knob(self):
        self.addCleanup(server.choice.update, items=[], until=0)
        self.addCleanup(server.ai.offered.clear)
        self.addCleanup(server.ai.history.clear)
        found = [{"id": f"video{n:06}", "kind": "videos", "title": f"Video {n}", "channel": "c", "picture": "p"} for n in range(9)]

        def suggest():
            server.ai.offered[:] = [found[3], found[0], found[5]]
            server.start_choosing(found)

        def lines():
            return server.two_lines(server.state(), False)
        suggest()  # the TV is off
        self.assertFalse(server.choosing())
        command = self.player()
        self.assertEqual(self.do("volume", 40)[0], 200)
        self.assertEqual(command()["cmd"], "volume")
        suggest()
        shown = command()
        self.assertEqual((shown["cmd"], shown["spot"], shown["items"][0]["title"]), ("choose", 0, "Video 3"))
        self.assertEqual([i["id"][-1] for i in shown["items"]], list("305124678"))  # suggestions, then the rest
        server.pressed("turn", 2)
        self.assertEqual(command()["spot"], 2)
        self.assertEqual(lines(), ("Video 5", "3 of 9 - play?"))
        for wrong in ("2", None, 101):
            with self.assertRaises(server.Problem):
                server.pressed("turn", wrong)
        server.pressed("turn", 50)
        self.assertEqual(command()["spot"], 8)
        server.pressed("turn", -7)
        self.assertEqual(command()["spot"], 1)
        server.pressed("playpause")
        self.assertTrue(command()["starting"])
        self.assertEqual(command(), {"cmd": "queue", "ids": ["video000000", "video000003", "video000005"]})
        self.assertEqual((server.ai.offered, server.ai.history[-1]["did"]), ([], "Playing Video 0"))
        server.pressed("turn", 1)  # the volume again
        self.assertEqual(command()["cmd"], "volume")
        suggest()
        command()
        server.pressed("next")  # twice puts the card away without skipping
        self.assertEqual(command(), {"cmd": "dismiss"})
        server.pressed("next")
        self.assertEqual(command(), {"cmd": "next"})
        suggest()
        command()
        server.choice["until"] = 0  # left alone
        server.pressed("turn", 1)
        self.assertEqual(command()["cmd"], "volume")
        suggest()
        command()
        server.pressed("turn", 1)
        command()
        self.assertEqual(server.say("Yes, play this one.")[0], "Playing Video 0")  # the one scrolled to
        self.assertTrue(command()["starting"])
        self.assertEqual(command()["ids"], ["video000000", "video000003", "video000005"])
        suggest()
        command()
        server.mic_says("Listening...", "", 5, "listening", "")
        self.assertTrue(command()["follow"])  # on the same card
        self.assertEqual(server.say("No, thanks."), ("Okay", []))
        self.assertEqual(command(), {"cmd": "dismiss"})
        self.assertEqual((server.choosing(), server.ai.offered), (False, []))
        self.assertFalse(server.ai.declined("no"))  # nothing to say no to
        server.ai.offered[:] = [found[0]]
        self.assertFalse(server.ai.declined("no, something calmer"))
        suggest()
        command()
        self.do("playlist", LAKERS)  # something else from the phone
        self.assertEqual([command()["cmd"], command()["cmd"]], ["dismiss", "playlist"])
        self.assertFalse(server.choosing())

    def test_closing_the_card(self):
        command = self.player()
        for text in ("Close the prompt.", "never mind", "Hide that card, please"):
            self.assertEqual(self.call("/api/say", {"text": text})[1]["said"], "Closed")
            self.assertEqual(command(), {"cmd": "dismiss"})
        self.assertEqual(self.call("/api/say", {"text": "close"})[1]["said"], server.ai.DID["stop"])

    def test_play_it_means_the_suggestion(self):
        command = self.player()
        self.addCleanup(server.ai.offered.clear)
        pick = {"id": "abcdefghijk", "kind": "videos", "title": "Third Eye Blind"}
        server.ai.offered[:] = [pick]
        code, data = self.call("/api/say", {"text": "play it"})
        self.assertEqual((code, data["said"], data["cards"][0]["did"]), (200, "Playing Third Eye Blind", "queue"))
        sent = command()
        self.assertEqual((sent["cmd"], sent["ids"]), ("queue", ["abcdefghijk"]))
        server.ai.offered[:] = [pick]
        self.do("playlist", LAKERS)  # they put something else on
        self.assertEqual(server.ai.offered, [])
        self.assertEqual(self.call("/api/say", {"text": "play it"})[1]["said"], "Playing")


if __name__ == "__main__":
    unittest.main()
