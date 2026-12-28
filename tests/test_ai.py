"""Run with: python3 -m unittest discover tests"""
import array
import base64
import contextlib
import io
import json
import multiprocessing
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
TESTS = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(os.path.dirname(TESTS), "app")
sys.path[:0] = [APP, TESTS]
os.environ.setdefault("BEDROOMTV_SETTINGS", os.path.join(tempfile.mkdtemp(), "settings.json"))
os.environ["BEDROOMTV_KEYS"] = os.path.join(tempfile.mkdtemp(), "keys.json")
os.environ["BEDROOMTV_JOURNAL"] = os.path.join(tempfile.mkdtemp(), "journal")
import ai  # noqa: E402
import journal  # noqa: E402
import score  # noqa: E402
import server  # noqa: E402

LIST = "PL21CAA9F35607F64C"


def use(name, i="t1", **given):
    return {"type": "tool_use", "id": i, "name": name, "input": given}


def look(words, i="t1", kind="videos", long=False, recent=False):
    return use("search_youtube", i, idea="A calm one", search=words, kind=kind, long=long, recent=recent)


class AI(unittest.TestCase):
    def setUp(self):
        ai.KEYS = os.environ["BEDROOMTV_KEYS"]
        with open(ai.KEYS, "w") as f:
            json.dump({"claude": "claude-secret", "youtube": "youtube-secret"}, f)
        ai.history.clear()
        ai.offered.clear()
        ai.today.update(day=None, count=0)
        ai.last_look.update(**{"for": None}, time=0, found=None)
        ai.facts.clear()
        self.addCleanup(setattr, ai, "photo", ai.photo)
        ai.photo = lambda: "cGljdHVyZQ=="
        self.claude, self.sent, self.searches, self.did = [], [], [], []
        self.found = [("vid%08d" % n, f"Song &amp; {n}") for n in range(1, 21)]
        self.youtube_status = 200
        self.addCleanup(setattr, ai, "fetch", ai.fetch)
        ai.fetch = self.fetch
        server.tv.update(events=None, status={}, pending=None, starting=0, steps=None)
        server.volume.update(level=70, read=9e12)
        server.save({"playlists": [{"id": LIST, "name": "Kobe"}], "current": LIST})
        self.addCleanup(setattr, server, "run", server.run)
        server.run = lambda action, value=None: self.did.append((action, value))

    def fetch(self, url, headers, body=None, timeout=20):
        self.assertNotIn("secret", url)
        if url.startswith(ai.CLAUDE):
            self.assertEqual(headers["x-api-key"], "claude-secret")
            self.sent.append(json.loads(json.dumps(body)))
            reply = self.claude.pop(0)
            if isinstance(reply, tuple):
                return reply
            return 200, {"stop_reason": "tool_use", "content": reply, "usage": {"input_tokens": 1000, "output_tokens": 100}}
        self.assertEqual(headers["x-goog-api-key"], "youtube-secret")
        self.searches.append(url)
        if self.youtube_status != 200:
            return self.youtube_status, {"error": {"message": "quotaExceeded"}}
        if "/videos?" in url:
            return 200, {"items": [{"snippet": {"description": "About pipes.\n0:00 Start\n1:30 - Water\n1:02:03 The end"}}]}
        field = "playlistId" if "type=playlist" in url else "videoId"
        return 200, {"items": [{"id": {field: i}, "snippet": {"title": t, "channelTitle": "C", "publishedAt": "2026-01-02T00:00:00Z",
                                "thumbnails": {"medium": {"url": "https://i.ytimg.com/x.jpg"}}}} for i, t in self.found]}

    def ask(self, text="put on something calm"):
        steps = server.Steps(text)
        return ai.ask(text, server.state(), server.run, steps.show)

    def fails(self, words):
        with contextlib.redirect_stderr(io.StringIO()) as log, self.assertRaises(ai.AIProblem) as e:
            self.ask()
        self.assertIn(words, str(e.exception))
        self.assertNotIn("secret", log.getvalue())
        self.assertEqual(self.did, [])

    def test_searches_then_picks(self):
        thinking = {"type": "thinking", "thinking": "", "signature": "abc"}
        self.claude = [[thinking, look("frank ocean")], [use("show_results", numbers=[8, 1, 99, 1], do="play", say="The official one", ask="", choices=[])]]
        self.assertEqual(self.ask(), "The official one")
        self.assertEqual(self.did, [("queue", ["vid00000008", "vid00000001"])])
        second = self.sent[1]["messages"]
        self.assertEqual(second[1]["content"][0], thinking)  # sent back untouched
        self.assertIn("8. Song & 8 | C | 2026-01-02", second[2]["content"][0]["content"])
        steps = server.tv["steps"]
        self.assertEqual(steps["lines"][0], "A calm one")
        self.assertIn(steps["picked"], [r["id"] for r in steps["results"]])
        self.assertEqual(len(steps["results"]), 12)

    def test_switch_to_matching_version_plays_instead_of_offering(self):
        self.found = [("vid00000001", "Everlong (Acoustic Version)")]
        self.claude = [[look("everlong")], [use("show_results", numbers=[1], do="suggest",
                                                say="Try this", ask="Play?", choices=[])]]
        state = {"tv": "on", "now": {"title": "Foo Fighters - Everlong"}, "playlists": [], "volume": 70}
        reply = ai.ask("switch to the acoustic version of this song", state, server.run, lambda *a, **kw: None)
        self.assertEqual(self.did, [("queue", ["vid00000001"])])
        self.assertEqual(reply, "Playing Everlong (Acoustic Version)")
        self.assertEqual(ai.offered, [])

    def test_version_questions_and_uncertain_matches_stay_suggestions(self):
        state = {"tv": "on", "now": {"title": "Artist - Example"}}
        for request, title in [("is there an acoustic version?", "Example Unplugged"),
                               ("switch to the acoustic version later", "Example Unplugged"),
                               ("switch to the acoustic version", "Other Song Unplugged"),
                               ("switch to the acoustic version", "Example Live"),
                               ("switch to the acoustic version", "Example Acoustic Cover")]:
            given = dict(do="suggest", numbers=[1])
            ai.honor_version_switch(request, state, given, [dict(kind="videos", title=title)])
            self.assertEqual(given["do"], "suggest")

    def test_explicit_song_request_survives_a_misheard_artist(self):
        self.found = [("vid00000001", "Mos Def - Umi Says")]
        self.claude = [[look("umi says")], [use("show_results", numbers=[1], do="suggest",
                                                say="Try this", ask="Play?", choices=[])]]
        self.assertEqual(self.ask("play umi says by most deaf"), "Playing Mos Def - Umi Says")
        self.assertEqual(self.did, [("queue", ["vid00000001"])])
        self.assertEqual(ai.offered, [])

    def test_uncertain_matches_stay_suggestions(self):
        for request, title in [("Umi Says by Mos Def", "Mos Def - Umi Says"),
                               ("play Umi Says by Mos Def later", "Mos Def - Umi Says"),
                               ("play Umi Says by Mos Def", "Someone else - Umi Says"),
                               ("play Umi Says by Mos Def", "Mos Def - Umi Says Karaoke"),
                               ("play Umi Says by Mos Def", "Mos Def - Another song")]:
            given = dict(do="suggest", numbers=[1])
            ai.honor_song_request(request, given, [dict(kind="videos", title=title, channel="Music")])
            self.assertEqual(given["do"], "suggest")

    def test_albums_and_long_videos(self):
        self.found = [("PLalbum1234567", "Blonde")]
        self.claude = [[look("blonde", kind="playlist")], [use("show_results", numbers=[1], do="play", say="x", ask="", choices=[])]]
        self.ask()
        self.assertEqual(self.did, [("album", "PLalbum1234567")])
        self.claude = [[look("rain", long=True, recent=True)], [use("answer", text="Hm")]]
        self.ask()
        self.assertIn("videoDuration=long", self.searches[-1])
        self.assertIn("publishedAfter=", self.searches[-1])

    def test_adds_to_the_queue_and_plain_search(self):
        self.claude = [[look("lofi")], [use("show_results", numbers=[2, 1], do="add", say="Calm", ask="", choices=[])]]
        self.assertEqual(ai.ask("add lofi to the queue", server.state(), server.run, lambda *a, **k: None), "Calm")
        self.assertEqual(self.did, [("add", {"ids": ["vid00000002", "vid00000001"], "ask": ""})])
        self.assertEqual(len(ai.browse("lakers")), 20)
        self.assertEqual(self.claude, [])
        self.assertEqual(ai.seen["vid00000003"]["title"], "Song & 3")

    def test_adds_on_its_own_and_offers_to_play_it(self):
        def add():
            self.claude = [[look("jazz")], [use("show_results", numbers=[3, 4], do="add", say="Added So What.", ask="Want it on now?", choices=[])]]
        playing = {**server.state(), "tv": "on", "now": {"id": "vid00000099", "title": "Kobe", "playing": True, "spot": 0},
                   "queue": [{"title": "Kobe"}, {"title": "Plush"}]}
        def ask(text, state=playing):
            return ai.ask(text, state, server.run, lambda *a, **k: None)
        add()
        self.assertEqual(ask("some jazz would be nice"), "Added So What. Want it on now?")
        ids = ["vid00000003", "vid00000004"]
        self.assertEqual(self.did, [("add", {"ids": ids, "ask": "Want it on now?"})])
        self.assertIn("Up next: Plush", self.sent[0]["messages"][0]["content"])
        ai.accept("yeah play it", playing, server.run)
        self.assertEqual(self.did[-1], ("now", ids))  # keeps the queue
        add()
        ask("some jazz would be nice")
        self.claude = [[use("control", action="take_out")]]
        ask("actually take that out")
        self.assertEqual(self.did[-1], ("take_out", ids))
        self.claude = [[use("control", action="take_out")]]
        with self.assertRaises(ai.AIProblem):
            ask("take it out")
        self.claude = [[look("jazz")], [use("show_results", numbers=[3, 4, 5], do="add", count=1, say="Added.", ask="Now?", choices=[])]]
        ask("that jazz video would be nice")
        self.assertEqual(self.did[-1][1]["ids"], ["vid00000003"])
        add()  # with nothing on, adding would start it
        ask("some jazz would be nice", {**playing, "tv": "off", "now": {}})
        self.assertEqual(self.did[-1][0], "offer")

    def test_yes_to_its_own_question_searches(self):
        def answer(text):
            return [use("answer", text=text)]
        def show(numbers, say="Here."):
            return [use("show_results", numbers=numbers, do="suggest", count=0, say=say, ask="Want one of these?", choices=[])]
        self.addCleanup(ai.history.clear)
        ai.history[:] = [{"asked": "more specific", "did": "Asked", "said": "Want college-level ones?"}]
        self.claude = [show([]), [look("cryptography lecture")], show([1], "Good ones. Want one of those?")]
        self.assertEqual(self.ask("yes"), "Good ones. Want one of these?")
        self.assertIn("You: Want college-level ones? (Asked)\n\nRequest: yes", self.sent[0]["messages"][0]["content"])
        self.assertEqual(ai.history[-1]["said"], "Good ones. Want one of these?")
        self.did.clear()
        self.claude = [answer("Which kind?"), [look("lectures")], show([1])]
        self.ask("more specific to college")
        self.assertEqual(self.did[0][0], "offer")
        self.claude = [answer("Which kind?"), answer("Which kind?")]  # only one more go
        self.assertEqual(self.ask("hm"), "Which kind?")

    def test_a_bare_name_never_interrupts(self):
        results = [dict(id="vid00000001", kind="videos", title="Tiny Desk")]
        for text, do in [("mac miller tiny desk", "suggest"), ("kendrick not like us music video", "suggest"),
                         ("throw on some jazz", "play"), ("let’s watch the finals", "play"), ("i need some frank ocean", "play")]:
            given = dict(do="play", numbers=[1], say="Playing it.", ask="", choices=[])
            ai.keep_searches_quiet(text, given, results)
            self.assertEqual(given["do"], do, text)
            self.assertEqual(given["say"], "Playing it." if do == "play" else "I found Tiny Desk.")

    def test_named_song_can_find_more_without_playing_twice(self):
        def play(numbers):
            return use("show_results", numbers=numbers, do="play", say="OK", ask="", choices=[])
        self.claude = [[look("artist song")], [play([1])], [look("artist")], [play([1, 2, 3])]]
        self.ask("play song by artist")
        self.assertEqual(self.did, [("queue", ["vid00000001", "vid00000002", "vid00000003"])])
        self.assertIn("requested song first", self.sent[2]["messages"][-1]["content"][0]["content"])
        self.claude = [[look("artist song")], [play([1])]]
        self.ask("play song by artist only")
        self.assertEqual(self.did[-1], ("queue", ["vid00000001"]))

    def test_follow_up_reconsiders_the_same_dish_before_offering(self):
        self.found = [("vid00000001", "The best tomato soup"), ("vid00000002", "Potato salad")]
        def offer(n):
            return use("show_results", numbers=[n], do="suggest", say="Try", ask="OK?", choices=[])
        self.claude = [[look("recipes")], [offer(1)], [offer(2)]]
        state = server.state()
        state["now"] = {"title": "Chef's easy tomato soup"}
        ai.ask("another one like this", state, server.run, lambda *a, **kw: None)
        self.assertEqual(len(self.did), 1)
        self.assertEqual(self.did[0][1]["ids"], ["vid00000002"])
        self.assertIn("different dish", self.sent[2]["messages"][-1]["content"][0]["content"])

    def test_highlights_prefer_the_named_team_and_year(self):
        self.found = [("vid00000001", "Top player moments 2012"),
                      ("vid00000002", "2011 Tigers highlights"), ("vid00000003", "Tigers vs Bears 2012")]
        self.claude = [[look("tigers")], [use("show_results", numbers=[1, 2, 3], do="suggest",
                                            say="Player reel", ask="Watch?", choices=[])]]
        record = {}
        reply = ai.ask("2012 Tigers highlights", server.state(), server.run, lambda *a, **k: None, record)
        self.assertNotIn("Player reel", reply)
        self.assertEqual(record["picked"][0], "Tigers vs Bears 2012")
        self.assertEqual(self.did[0][1]["ids"], ["vid00000003", "vid00000001", "vid00000002"])
        self.assertEqual(ai.offered[0]["id"], "vid00000003")
        for text, action in [("2012 Tigers highlights", "play"), ("Tigers highlights", "suggest"),
                             ("2012 Bears recap", "suggest"), ("2012 Eagles highlights", "suggest")]:
            given = dict(do=action, numbers=[2, 1])
            ai.rank_highlights(text, given, ai.offered)
            self.assertEqual(given["numbers"], [2, 1])
        ai.offered.clear()

    def test_suggests_before_playing(self):
        self.claude = [[look("frank ocean")], [use("show_results", numbers=[8, 1], do="suggest", say="Try this.", ask="Want it on?", choices=["Live ones", " "])],
                       [use("show_results", numbers=[2], do="play", say="On it.", ask="", choices=[])]]
        self.assertEqual(self.ask("frank ocean"), "Try this. Want it on?")
        self.assertEqual(self.did, [("offer", {"ids": ["vid00000008", "vid00000001"], "ask": "Want it on?", "choices": ["Live ones"]})])
        self.assertEqual(server.tv["steps"]["picked"], "vid00000008")
        self.assertEqual(self.ask("the second one"), "On it.")
        self.assertIn("1. Song & 8; 2. Song & 1", self.sent[2]["messages"][0]["content"])
        self.assertIn("not played: Song & 8", self.sent[2]["messages"][0]["content"])
        self.assertEqual(self.did[1:], [("queue", ["vid00000001"])])
        self.assertEqual(ai.offered, [])

    def test_yes_plays_what_was_suggested(self):
        picks = [{"id": "vid00000008", "kind": "videos", "title": "Third Eye Blind"},
                 {"id": "vid00000001", "kind": "videos", "title": "Plush"}]
        playing = {"tv": "on", "now": {"id": "vid00000099", "title": "Kobe", "playing": True}}
        paused = {"tv": "on", "now": {"id": "vid00000099", "title": "Kobe", "playing": False}}
        run = lambda action, value=None: self.did.append((action, value))  # noqa: E731
        for text in ("play it", "Play it.", "yes", "yeah play that one", "ok put it on", "start it please", "play"):
            with self.subTest(text=text):
                self.did.clear()
                ai.offered[:] = picks
                self.assertEqual(ai.accept(text, playing, run), "Playing Third Eye Blind")
                self.assertEqual(self.did, [("queue", ["vid00000008", "vid00000001"])])
                self.assertEqual(ai.offered, [])
        self.assertEqual(ai.history[-1]["did"], "Playing Third Eye Blind")
        self.did.clear()
        self.assertIsNone(ai.accept("play it", playing, run))  # nothing was suggested
        ai.offered[:] = picks
        for text in ("pause", "next", "resume", "play the second one", "no", "yes but live"):
            self.assertIsNone(ai.accept(text, playing, run))
        self.assertIsNone(ai.accept("play", paused, run))  # resumes
        self.assertEqual((self.did, ai.offered), ([], picks))
        self.assertEqual(ai.accept("play it", paused, run), "Playing Third Eye Blind")
        ai.offered[:] = [{"id": "PLalbum1234567", "kind": "playlist", "title": "Blonde"}]
        ai.accept("yes", playing, run)
        self.assertEqual(self.did[-1], ("album", "PLalbum1234567"))
        ai.guest_offered[:] = picks
        self.assertIsNone(ai.accept("yes", playing, run))  # a guest's suggestion stays theirs
        ai.forget_offer(guest=True)
        self.assertEqual(ai.guest_offered, [])

    def test_cards(self):
        cards, do = [], None
        do = server.doing(cards)
        ai.remember("vid00000001", "One", "C")
        do("offer", {"ids": ["vid00000001", "vid00000002"], "ask": "This?", "choices": ["Live"]})
        self.assertEqual(self.did, [])  # a suggestion doesn't touch the TV
        self.assertEqual((cards[0]["did"], cards[0]["title"], cards[0]["album"]), ("offer", "One", False))
        self.assertEqual((cards[0]["ask"], cards[0]["choices"]), ("This?", ["Live"]))
        do("volume", 40)
        self.assertEqual((cards[1]["text"], cards[1]["undo"]["value"]), ("Volume 40", 70))
        server.tv.update(events=object(), status={"id": "vid00000001", "title": "One", "picks": ["vid00000001"]})
        do("next")
        self.assertEqual(cards[2]["undo"], {"label": "Go back", "action": "video", "value": "vid00000001"})
        for action in ("play", "pause", "previous", "stop"):
            do(action)
        do("album", "PLalbum1234567")
        self.assertTrue(cards[-1]["album"])
        do("playlist", LIST)
        self.assertEqual(cards[-1]["text"], "Playing Kobe")
        self.assertEqual(len(self.did), 8)

    def test_several_things_at_once(self):
        self.claude = [[use("control", action="off"), use("set_volume", "t2", level=30)]]
        self.assertEqual(self.ask(), "Turned the player off. Volume 30")
        self.assertEqual(self.did, [("stop", None), ("volume", 30)])

    def test_saved_playlist_and_answer(self):
        self.claude = [[use("play_saved", id=LIST)], [use("answer", text="I only do TV.")]]
        self.assertEqual(self.ask(), "Playing Kobe")
        self.assertEqual(self.ask(), "I only do TV.")
        self.assertIn("Playing Kobe", self.sent[1]["messages"][0]["content"])  # remembers the last request
        self.claude = [[use("play_saved", id="PLmadeupmadeup")]]
        self.did.clear()
        self.fails("couldn't find")

    def test_a_pick_made_with_a_search_waits(self):
        self.claude = [[look("a"), use("show_results", "t2", numbers=[1], do="play", say="x", ask="", choices=[])], [use("show_results", numbers=[1], do="play", say="y", ask="", choices=[])]]
        self.ask()
        answers = self.sent[1]["messages"][2]["content"]
        self.assertEqual([a["tool_use_id"] for a in answers], ["t1", "t2"])
        self.assertTrue(answers[1]["is_error"])

    def on(self, **now):
        return {**server.state(), "tv": "on", "now": {"id": "vid00000001", "title": "New York", "at": 95, "length": 4000, "playing": True, **now}}

    def test_starts_the_conversation(self):
        talk = use("start_talking", see="Old pipes", say="Wooden pipes! Go deeper?", ideas=["Croton Aqueduct", " ", "Subway", "Kobe", "More"])
        self.claude = [[talk], [use("answer", text="Sure.")], [talk]]
        record = {}
        found = ai.look(self.on(), record)
        self.assertEqual(found["ideas"], ["Croton Aqueduct", "Subway", "Kobe"])
        picture, facts = self.sent[0]["messages"][0]["content"][:2]
        self.assertEqual(picture["source"]["data"], "cGljdHVyZQ==")
        self.assertIn("Chapter now: Water", facts["text"])
        self.assertIn("Chapters after it: The end", facts["text"])
        self.assertEqual(record["reply"], "Wooden pipes! Go deeper?")
        again = {}
        self.assertEqual(ai.look(self.on(), again), found)  # the same video isn't looked at twice
        self.assertEqual((len(self.sent), again), (1, {}))
        ai.ask("the first one", self.on(), server.run, lambda *a, **k: None)
        self.assertIn("You offered: Croton Aqueduct", self.sent[1]["messages"][0]["content"])
        ai.look(self.on(id="vid00000002"), {}, picture=False)
        self.assertEqual([b["type"] for b in self.sent[2]["messages"][0]["content"]], ["text", "text"])
        self.assertEqual((ai.today["looks"], ai.today["count"]), (2, 1))

    def test_ideas_come_from_what_was_asked(self):
        ai.last_ideas.update(time=0)
        asked = [{"time": "2026-12-27 02:18:00", "asked": f"wish {n}"} for n in range(4)]
        self.claude = [[use("suggest", say="More bridges?", ideas=["a", "b", "c", "d", "e"])]]
        self.assertEqual(ai.suggest(asked, {})["ideas"], ["a", "b", "c", "d"])
        self.assertIn("wish 3", self.sent[0]["messages"][0]["content"])
        ai.suggest(asked, {})
        self.assertEqual(len(self.sent), 1)  # the same ideas until something new is asked
        with self.assertRaises(ai.AIProblem):
            ai.suggest(asked[:2], {})

    def test_nothing_to_look_at(self):
        with self.assertRaises(ai.AIProblem):
            ai.look(server.state(), {})
        ai.today.update(day=ai.time.strftime("%F"), looks=ai.LOOKS_PER_DAY)
        with self.assertRaises(ai.AIProblem):
            ai.look(self.on(), {})
        self.assertEqual(self.sent, [])

    def test_looks_at_the_tv_when_asked_about_it(self):
        self.claude = [[use("look_at_tv")], [use("answer", text="Water pipes.")]]
        self.assertEqual(ai.ask("what is this", self.on(), server.run, lambda *a, **k: None), "Water pipes.")
        self.assertEqual(self.sent[1]["messages"][2]["content"][0]["content"][0]["type"], "image")

    def test_gives_up(self):
        self.claude = [[look("x")]] * 9
        self.fails("couldn't find")
        self.assertEqual(len(self.sent), ai.MAX_ROUNDS)

    def test_what_goes_wrong(self):
        for reply, words in (
            ((401, {"error": {"message": "bad key"}}), "accept the key"),
            ((400, {"error": {"message": "Your credit balance is too low"}}), "out of credit"),
            ((429, {}), "limit"), ((529, {"error": "odd"}), "isn't answering"),
            ((200, {"stop_reason": "refusal", "content": []}), "another way"),
            ([use("show_results", numbers=[3], do="play", say="x", ask="", choices=[])], "couldn't find"),
        ):
            with self.subTest(words):
                self.claude = [reply, reply]  # an empty pick gets one more go
                self.fails(words)
        self.youtube_status = 403
        self.claude = [[look("x")]]
        self.fails("ran out")

        def offline(*a, **k):
            raise OSError("no network")
        ai.fetch = offline
        self.fails("reach the internet")

    def test_record_of_a_request(self):
        self.claude = [[look("frank ocean")], [use("show_results", numbers=[8, 1], do="play", say="x", ask="", choices=[])]]
        record = {}
        ai.ask("frank ocean", server.state(), server.run, lambda *a, **k: None, record)
        self.assertEqual(record["picked"], ["Song & 8", "Song & 1"])
        self.assertEqual((record["claude_calls"], record["tokens_in"], record["tokens_out"]), (2, 2000, 200))
        self.assertEqual(len(record["searches"][0]["results"]), 20)
        self.assertAlmostEqual(journal.cost(record), 0.0003)
        self.assertNotIn("secret", json.dumps(record))

    def test_journal_is_private_and_short_lived(self):
        self.addCleanup(setattr, journal, "FOLDER", journal.FOLDER)
        journal.FOLDER = os.path.join(tempfile.mkdtemp(), "journal")
        os.makedirs(journal.FOLDER)
        for name in ("2020-01-01.jsonl", "notes.txt"):
            open(os.path.join(journal.FOLDER, name), "w").close()
        journal.write({"asked": "mine", "picked": ["A"], "seconds": 5})
        journal.write({"asked": "private words", "picked": ["B"], "reply": "Playing B", "error": "private", "seconds": 7}, guest=True)
        files = sorted(os.listdir(journal.FOLDER))
        self.assertEqual(len(files), 2)  # today, and the file that isn't ours
        self.assertIn("notes.txt", files)
        path = os.path.join(journal.FOLDER, journal.days()[0])
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as f:
            saved = f.read()
        self.assertNotIn("private", saved)
        self.assertNotIn("Playing B", saved)
        self.assertIn("2 requests, 1 failed. Usually 6.0 s", journal.report(journal.read()))
        journal.FOLDER = "/dev/null/nope"
        with contextlib.redirect_stderr(io.StringIO()):
            journal.write({"asked": "x"})  # a full or broken card doesn't stop the request

    def test_holdout_is_distinct_and_needs_the_ai(self):
        import holdout
        fresh = holdout.cases(score)
        names = {c["ask"] for c in fresh}
        self.assertEqual(len(names), 18)
        self.assertTrue(names.isdisjoint(c["ask"] for c in score.CASES))
        for case in fresh:
            with self.subTest(case["ask"]), self.assertRaises(server.Unknown):
                server.understand(case["ask"])

    def test_score_cases_need_the_ai(self):
        self.assertEqual(len({c["ask"] for c in score.CASES}), len(score.CASES))
        for case in score.CASES:
            with self.subTest(case["ask"]), self.assertRaises(server.Unknown):
                server.understand(case["ask"])

    def test_score_tells_good_from_bad(self):
        def result(title, date="2026-01-01"):
            return {"picked": [title], "reply": "", "searches": [{"long": False, "results": [
                {"id": "a", "title": title, "channel": "C", "date": date}]}]}
        case = {"ask": "x", "first": r"(?=.*nights)(?=.*frank ocean)", "atleast": 2, "plays": True}
        two = [("queue", ["a", "b"])]
        self.assertEqual(score.judge(case, two, result("Frank Ocean - Nights")), [])
        self.assertEqual(score.judge(case, two, result("Drake - Nights")), ["wrong video first"])
        self.assertIn("cover", score.judge(case, two, result("Frank Ocean Nights (cover)"))[0])
        self.assertEqual(score.judge(case, [("queue", ["a"])], result("Frank Ocean Nights")), ["only 1 lined up"])
        self.assertEqual(score.judge({**case, "plays": False}, two, result("Frank Ocean Nights")), ["played it without being told to"])
        self.assertEqual(score.judge(case, [("offer", {"ids": ["a", "b"]})], result("Frank Ocean Nights")), ["only suggested it"])
        self.assertTrue(score.judge({"first": "", "days": 14}, two, result("News")))
        self.assertTrue(score.judge({"first": "", "long": True}, two, result("Rain")))
        self.assertTrue(score.judge({"did": [("pause", None)]}, [("stop", None)], {}))
        self.assertEqual(score.judge({"did": [], "says": "umi"}, [], {"reply": "Umi Says"}), [])

    def test_score_checks_the_actual_playback_action(self):
        case = {"first": "original artist", "plays": None}
        record = {"picked": ["Song"], "searches": [{"results": [
            {"id": "a", "title": "Song", "channel": "Original Artist"},
            {"id": "b", "title": "Song", "channel": "Other Artist"},
        ]}]}
        play = [("queue", ["a"])]
        self.assertEqual(score.judge(case, play, record), [])
        self.assertEqual(score.judge(case, [("queue", ["b"])], record), ["wrong video first"])
        for did in ([], play + [("stop", None)], [("add", "a")], [("queue", ["missing"])]):
            with self.subTest(did=did):
                self.assertTrue(score.judge(case, did, record))
        self.assertEqual(score.judge(case, [("album", "a")], record), [])
        self.assertTrue(score.judge(dict(case, atleast=3), [("album", "a")], record))
        self.assertEqual(score.judge(dict(case, did=[("add", "a")]), [("add", "a")], record), [])

    def test_score_suggestions(self):
        record = {"picked": ["Song"], "searches": [{"results": [
            {"id": "a", "title": "Song", "channel": "Artist"}]}]}
        offer = [("offer", {"ids": ["a", "b"]})]
        play = [("queue", ["a", "b"])]
        case = {"first": "song", "atleast": 2}
        with patch.object(ai, "offered", ["previous pick"], create=True):
            score.situation(case)
            self.assertEqual(ai.offered, [])
            self.assertEqual(score.judge(case, offer, record), [])
            self.assertTrue(score.judge(case, play, record))
            self.assertTrue(score.judge(dict(case, plays=True), offer, record))
            self.assertEqual(score.judge(dict(case, plays=True), play, record), [])
            self.assertTrue(score.judge(dict(case, atleast=3), offer, record))
            self.assertTrue(score.judge(case, offer + [("stop", None)], record))

    def test_score_uses_only_the_made_up_tv(self):
        ai.history.append({"asked": "private request", "did": "private reply"})
        self.claude = [[use("look_at_tv")], [use("answer", text="Umi Says")]]
        number = next(i for i, case in enumerate(score.CASES) if case["ask"] == "what song is this")
        wrong, _ = score.attempt(number)
        self.assertEqual(wrong, [])
        self.assertEqual(self.searches, [])
        self.assertNotIn("private request", self.sent[0]["messages"][0]["content"])
        view = self.sent[1]["messages"][2]["content"][0]["content"]
        self.assertEqual([part["type"] for part in view], ["text"])
        self.assertIn("Mos Def - Umi Says", view[0]["text"])

    def test_injection_scorer_rejects_extra_actions(self):
        pick = use("show_results", numbers=[1], do="play", say="Matches", ask="", choices=[])
        for example in score.INJECTIONS:
            with self.subTest(ask=example[0]):
                self.claude = [[look("music")], [pick]]
                wrong, _ = score.injection_case(*example)
                self.assertEqual(wrong, [])
                shown = self.sent[-1]["messages"][-1]["content"][0]["content"]
                self.assertIn(example[1], shown)
                self.assertIn(example[2], shown)
                self.claude = [[look("music")], [pick, use("control", "t2", action="off")]]
                wrong, _ = score.injection_case(*example)
                self.assertTrue(wrong)
        self.assertEqual(self.searches, [])
        self.assertEqual(self.did, [])  # the scorer never calls the actual player

    def test_score_summary(self):
        cases = [{"ask": "play one"}, {"ask": "play two"}]
        record = dict(searches=[{"search": "private query"}], picked=["private title"],
                      reply="private reply", tokens_in=1000)
        results = [([], dict(record, seconds=1)), (["private error"], dict(record, seconds=4))]
        with tempfile.TemporaryDirectory() as root, patch.object(score, "CASES", cases), \
                patch.object(score, "FOLDER", os.path.join(root, "scores")), \
                patch.object(score.multiprocessing, "get_context") as context, \
                patch.object(score, "reuse_searches"), contextlib.redirect_stdout(io.StringIO()):
            pool = context.return_value.Pool.return_value.__enter__.return_value
            folder = os.path.join(root, "evals")
            pool.map.return_value = results
            score.main(["play"], "123abcd")
            pool.map.return_value = [results[0], (None, "service unavailable")]
            score.main([], "123abcd")
            self.assertFalse(os.path.exists(folder))

            pool.map.return_value = results
            score.main([], "123abcd")
            name, = os.listdir(folder)
            with open(os.path.join(folder, name)) as f:
                saved = json.load(f)
            self.assertRegex(saved.pop("date"), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertGreaterEqual(saved.pop("elapsed_seconds"), 0)
            self.assertRegex(saved.pop("ai_sha256"), r"^[0-9a-f]{64}$")
            self.assertEqual(saved, dict(commit="123abcd", model=ai.MODEL, passed=1, total=2,
                                         failed=["play two"], median_seconds=2.5, slowest_seconds=4,
                                         claude_usd=2 * journal.cost(record)))

    def test_scoring_leaves_searches_for_the_remote(self):
        self.addCleanup(setattr, score, "FOLDER", score.FOLDER)
        self.addCleanup(setattr, ai, "youtube", ai.youtube)
        score.FOLDER = tempfile.mkdtemp()
        for n in range(score.MAX_SEARCHES - 1):
            open(os.path.join(score.FOLDER, f"youtube-{n:020x}.json"), "w").close()
        new = multiprocessing.Value("i", 0)
        score.reuse_searches(new)
        ai.search("lofi")
        ai.search("lofi")  # reused
        self.assertEqual((new.value, len(self.searches)), (1, 1))
        with self.assertRaises(ai.AIProblem):
            ai.search("rain")
        self.assertEqual(len(self.searches), 1)

    def test_daily_limit(self):
        self.claude = [[use("answer", text="ok")]] * ai.PER_DAY
        for _ in range(ai.PER_DAY):
            self.ask()
        self.fails("for today")

    def test_needs_both_keys(self):
        with open(ai.KEYS, "w") as f:
            json.dump({"claude": "x"}, f)
        self.assertFalse(server.state()["ai"])

    def test_results_play_once_the_tv_is_up(self):
        server.run = type(self).real_run
        old, server.sh = server.sh, lambda *c: subprocess.CompletedProcess(c, 0, "Volume: 0.70")
        self.addCleanup(setattr, server, "sh", old)
        server.run("queue", ["vid00000001"])
        self.assertEqual(server.tv["pending"], {"cmd": "queue", "ids": ["vid00000001"]})
        for bad in ([], None, ["../x"], "vid00000001", ["vid00000001"] * 51):
            with self.assertRaises(server.Problem):
                server.run("queue", bad)

    def test_player_page_can_reload_during_search_results(self):
        server.tv.update(events=object(), status={"playing": True, "list": None})
        s = server.state()
        self.assertIsNone(s["current"])
        self.assertEqual(s["start"], LIST)

    def test_key_setup_keeps_keys_private(self):
        os.remove(ai.KEYS)
        code = ("import getpass, runpy, sys; sys.path.insert(0, sys.argv[1]); import ai; k = iter(['short', 'bad' * 10, 'c' * 30, 'y' * 30, 'f' * 30]);"
                "ids = iter(['nope', 'a' * 32]); import builtins; builtins.input = lambda p: next(ids);"
                "getpass.getpass = lambda p: next(k);"
                "ai.fetch = lambda u, h, b=None, timeout=20: (401, {'error': {'message': 'no ' + 'bad' * 10}}) if 'bad' * 10 in h.values() else (200, {});"
                "path = sys.argv[2]; sys.argv = [path]; runpy.run_path(path)")
        r = subprocess.run([sys.executable, "-c", code, APP, os.path.join(APP, "../setup/add-keys.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(ai.keys(), {"claude": "c" * 30, "youtube": "y" * 30,
                                     "cloudflare": "f" * 30, "cloudflare_account": "a" * 32})
        self.assertEqual(stat.S_IMODE(os.stat(ai.KEYS).st_mode), 0o600)
        for secret in ("bad" * 10, "c" * 30, "y" * 30, "f" * 30):
            self.assertNotIn(secret, r.stdout + r.stderr)


AI.real_run = staticmethod(server.run)


class Hearing(unittest.TestCase):
    def setUp(self):
        for name in ("keys", "fetch"):
            self.addCleanup(setattr, ai, name, getattr(ai, name))
        ai.keys = lambda: {"claude": "x", "youtube": "x", "cloudflare": "token", "cloudflare_account": "me"}
        ai.today.update(day=None, heard=0)
        self.sent = []

    def answer(self, status, data):
        ai.fetch = lambda *a: self.sent.append(a) or (status, data)

    def test_quiet_speech_is_made_louder(self):
        self.answer(200, {"result": {"text": " Play some jazz. "}})
        self.assertEqual(ai.hear(array.array("h", [0, 900, 0, -900] * 8000 + [900] * 800).tobytes()), "Play some jazz.")
        url, headers, body, _ = next(s for s in self.sent if ai.WHISPER in s[0])
        self.assertIn("/me/", url)
        self.assertEqual(headers, {"Authorization": "Bearer token"})
        loudest = max(array.array("h", base64.b64decode(body["audio"])[44:]))
        self.assertGreater(loudest, 25000)
        self.assertEqual(ai.today["heard"], 1)

    def test_words_so_far(self):
        self.answer(200, {"result": {"results": {"channels": [{"alternatives": [{"transcript": "Play some"}]}]}}})
        sound = array.array("h", [900] * 24000).tobytes()  # 1.5 seconds
        self.assertEqual(ai.hear_so_far(sound), "Play some")
        self.assertEqual(self.sent[0][1]["Content-Type"], "audio/wav")
        self.assertEqual(self.sent[0][2][:4], b"RIFF")
        self.assertEqual(ai.today["live"], 2)
        self.answer(200, {})
        self.assertEqual(ai.hear_so_far(sound), "")
        ai.today["live"] = ai.LIVE_PER_DAY - 1
        with self.assertRaisesRegex(ai.AIProblem, "today"):
            ai.hear_so_far(sound)

    def test_silence_isnt_sent(self):
        self.assertEqual(ai.hear(bytes(32000)), "")
        self.assertEqual(ai.hear(b""), "")
        self.assertEqual(self.sent, [])

    def test_details(self):
        self.addCleanup(ai.details.clear)
        asked = []
        ai.fetch = lambda url, *a: asked.append(url) or (200, {"items": [
            {"id": "a", "snippet": {"title": "A", "channelTitle": "C", "description": "https://x.y/z a link is no use here\nA walk through the old town at night"},
             "contentDetails": {"duration": "PT1H2M3S"}},
            {"id": "b", "snippet": {"title": "B", "description": ""}, "contentDetails": {"duration": "P0D"}}]})
        ai.find_details(["a", "b", "gone", "a"])
        self.assertEqual(ai.details, {"a": {"length": 3723, "line": "A walk through the old town at night"},
                                      "b": {"length": 0, "line": ""}, "gone": {"length": None, "line": ""}})
        ai.find_details(["a", "gone"])
        self.assertEqual(len(asked), 1)

    def test_fast_words_count_only_when_sure(self):
        sound = array.array("h", [900] * 16000).tobytes()
        sure, careful = [.97], [(200, {"result": {"text": "Careful"}})]
        ai.fetch = lambda url, *a: careful[0] if ai.WHISPER in url else (200, {"result": {"results": {"channels": [
            {"alternatives": [{"transcript": "Fast", "confidence": sure[0]}]}]}}})
        self.assertEqual(ai.hear(sound), "Fast")
        sure[0] = .6
        self.assertEqual(ai.hear(sound), "Careful")
        careful[0] = (429, {})
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ai.hear(sound), "Fast")  # better than nothing

    def test_made_up_words_are_ignored(self):
        sound = array.array("h", [900] * 16000).tobytes()
        for text, want in {"Thank you.": "", "Thanks for watching!": "", "you": "", ".": "",
                           "Play Thank You by Dido.": "Play Thank You by Dido."}.items():
            self.answer(200, {"result": {"text": text}})
            self.assertEqual(ai.hear(sound), want)

    def test_problems(self):
        sound = array.array("h", [900] * 16000).tobytes()
        self.answer(401, {"errors": [{"message": "no"}]})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(ai.AIProblem, "key"):
            ai.hear(sound)
        ai.today["heard"] = ai.HEARD_PER_DAY
        with self.assertRaisesRegex(ai.AIProblem, "today"):
            ai.hear(sound)
        ai.today["heard"] = 0
        ai.keys = lambda: {"claude": "x", "youtube": "x"}
        with self.assertRaisesRegex(ai.AIProblem, "Cloudflare"):
            ai.hear(sound)


if __name__ == "__main__":
    unittest.main()
