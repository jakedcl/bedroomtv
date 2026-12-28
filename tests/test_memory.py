"""Follow-up memory and screen suggestions, with no network or disk access."""
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import ai
import server


class Memory(unittest.TestCase):
    def setUp(self):
        self.state = {"tv": "on", "now": {"id": "video", "title": "Film"}, "volume": 40, "playlists": []}
        for guest in (False, True):
            ai.clear_history(guest)
            self.addCleanup(ai.clear_history, guest)
        for name in ("count_request", "ask_claude", "what_is_on"):
            fake = patch.object(ai, name)
            setattr(self, name, fake.start())
            self.addCleanup(fake.stop)
        self.what_is_on.return_value = []

    def ask(self, text, guest=False):
        self.ask_claude.return_value = [{"type": "tool_use", "name": "answer", "input": {"text": text + " reply"}}]
        ai.ask(text, self.state, None, None, guest=guest)
        return self.ask_claude.call_args.args[0][0]["content"]

    def test_separate_follow_ups_in_both_directions(self):
        self.ask("owner wish")
        self.assertNotIn("owner wish", self.ask("guest wish", guest=True))
        mine = self.ask("more")
        self.assertIn("owner wish reply", mine)
        self.assertNotIn("guest wish", mine)
        theirs = self.ask("more", guest=True)
        self.assertIn("guest wish reply", theirs)
        self.assertNotIn("owner wish", theirs)
        for n in range(6):
            self.ask(str(n), guest=True)
        self.assertEqual([t["asked"] for t in ai.guest_history], list("12345"))
        self.assertEqual([t["asked"] for t in ai.history], ["owner wish", "more"])

    def test_yes_plays_only_your_own_suggestion(self):
        def video(name):
            return {"id": name, "title": name, "kind": "videos"}
        ai.offered.append(video("owner pick"))
        ai.guest_offered.append(video("guest pick"))
        self.ask_claude.return_value = [{"type": "tool_use", "name": "show_results",
                                      "input": {"numbers": [1], "do": "play", "say": "OK"}}]
        actions = []
        for guest, own, other in [(True, "guest pick", "owner pick"), (False, "owner pick", "guest pick")]:
            ai.ask("yes", self.state, lambda a, v: actions.append((a, v)), lambda **kw: None, guest=guest)
            prompt = self.ask_claude.call_args.args[0][0]["content"]
            self.assertIn(own, prompt)
            self.assertNotIn(other, prompt)
            self.assertEqual(actions[-1], ("queue", [own]))
        self.assertEqual((ai.offered, ai.guest_offered), ([], []))

    def test_same_video_keeps_separate_suggestions(self):
        self.ask("owner wish")
        self.ask("guest wish", guest=True)
        for guest, idea in [(False, "owner idea"), (True, "guest idea")]:
            self.ask_claude.return_value = [{"type": "tool_use", "input": {"see": "Film", "say": "Try", "ideas": [idea]}}]
            ai.look(self.state, {}, guest=guest)
            prompt = self.ask_claude.call_args.args[0][0]["content"][-1]["text"]
            self.assertEqual("owner wish" in prompt, not guest)
            self.assertNotIn("guest wish", prompt)
        self.ask_claude.reset_mock()
        self.assertEqual(ai.look(self.state, {})["ideas"], ["owner idea"])
        self.assertEqual(ai.look(self.state, {}, guest=True)["ideas"], ["guest idea"])
        self.ask_claude.assert_not_called()
        mine = self.ask("first")
        theirs = self.ask("first", guest=True)
        self.assertIn("owner idea", mine)
        self.assertNotIn("guest idea", mine)
        self.assertIn("guest idea", theirs)
        self.assertNotIn("owner idea", theirs)
        with patch.object(server, "save_chat"):
            server.new_chat()
        self.assertNotIn("owner idea", self.ask("again"))
        self.assertIn("guest idea", self.ask("again", guest=True))

    def test_new_guest_group_starts_fresh(self):
        self.ask("owner wish")
        self.ask("guest wish", guest=True)
        with patch.dict(server.passes, {"expired": 0}, clear=True), patch.object(server, "send"), \
                patch.dict(server.guest, code="1234", until=time.time() + 60, tries=5):
            server.join("1234")
            self.assertNotIn("guest wish", self.ask("new group", guest=True))
            server.join("1234")
            self.assertIn("new group", self.ask("more", guest=True))
        self.assertIn("owner wish", self.ask("more"))

    def test_reset_during_a_request_doesnt_restore_it(self):
        chat = ai.history

        def reset(*args):
            server.new_chat()
            return [{"type": "tool_use", "name": "answer", "input": {"text": "late reply"}}]

        self.ask_claude.side_effect = reset
        with patch.object(server, "save_chat") as save:
            self.ask("old request")
            server.keep_talk({}, "late reply", False, chat)
            save.assert_called_once_with([])
        self.assertEqual(ai.history, [])
