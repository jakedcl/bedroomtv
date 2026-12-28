"""The remote shares one daily budget, even across service restarts."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import ai
import journal


class Usage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "journal"
        for obj, name, value in [(journal, "FOLDER", str(self.folder)), (ai, "persist_usage", False),
                                 (ai, "today", {"day": None, "count": 0, "looks": 0})]:
            change = patch.object(obj, name, value)
            change.start()
            self.addCleanup(change.stop)

    def test_restart_and_limit(self):
        ai.start_usage()
        ai.count_request(most=1)
        ai.count_request("looks", 1)
        ai.today.clear()
        ai.start_usage()
        self.assertEqual(ai.today["count"], 1)
        self.assertEqual(ai.today["looks"], 1)
        for kind in ("count", "looks"):
            with self.assertRaisesRegex(ai.AIProblem, "for today"):
                ai.count_request(kind, 1)
        self.assertEqual(ai.today, journal.usage())
        self.assertEqual((self.folder / "usage.json").stat().st_mode & 0o777, 0o600)

    def test_midnight(self):
        with patch.object(ai.time, "strftime", return_value="2026-01-01"):
            ai.start_usage()
            ai.count_request(most=1)
            ai.count_request("looks", 1)
        with patch.object(ai.time, "strftime", return_value="2026-01-02"):
            self.assertEqual(journal.usage()["count"], 0)
            ai.count_request(most=1)
            self.assertEqual(journal.usage(), {"day": "2026-01-02", "count": 1, "looks": 0, "heard": 0, "live": 0})

    def test_counters_from_before_it_could_listen(self):
        self.folder.mkdir()
        day = ai.time.strftime("%F")
        (self.folder / "usage.json").write_text(json.dumps({"day": day, "count": 7, "looks": 2}))
        self.assertEqual(journal.usage(), {"day": day, "count": 7, "looks": 2, "heard": 0, "live": 0})

    def test_eval_process_leaves_remote_counts_alone(self):
        journal.save_usage(dict(journal.usage(), count=ai.PER_DAY))
        ai.count_request()
        self.assertEqual(journal.usage()["count"], ai.PER_DAY)

    def test_unreadable_or_unwritable_counter_blocks_paid_calls(self):
        self.folder.mkdir()
        (self.folder / "usage.json").write_text("broken")
        with contextlib.redirect_stderr(io.StringIO()):
            ai.start_usage()
        with self.assertRaisesRegex(ai.AIProblem, "track"):
            ai.count_request()
        self.assertIn("unavailable", journal.status([]).splitlines()[-1])
        journal.save_usage(dict(day="2026-01-01", count=0, looks=0))
        with patch.object(journal, "save_usage", side_effect=OSError), self.assertRaises(ai.AIProblem):
            ai.count_request()
        self.assertEqual(ai.today["count"], 0)

    def test_status_cli(self):
        ai.start_usage()
        ai.count_request()
        ai.count_request()
        ai.count_request("looks", 1)
        journal.write(dict(asked="owner words", seconds=2, tokens_in=1000))
        journal.write(dict(asked="guest words", seconds=4, error="sensitive", tokens_out=1000), guest=True)
        result = subprocess.check_output([sys.executable, journal.__file__, "--status"], text=True,
                                         env=dict(os.environ, BEDROOMTV_JOURNAL=str(self.folder)))
        self.assertEqual(result, "Last 7 days: 2 journal entries, 1 failed. Median 3.0 s. "
                         "Estimated Claude cost $0.0006.\nToday — AI requests and searches: 2. Looks and suggestions: 1.\n")
        self.assertIn("Median unavailable", journal.status([]))
