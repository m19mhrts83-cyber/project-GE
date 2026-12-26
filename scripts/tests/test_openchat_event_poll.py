from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "line_unofficial_poc"))
from openchat_event_poll import load_token, poll_once, save_token


class FakeClient:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.calls = []

    def fetchMyEvents(self, subscription_id, token, continuationToken=None, limit=100):
        self.calls.append((token, continuationToken))
        return self.pages.pop(0)

    def checkAndGetValue(self, obj, key, fid):
        return obj.get(key)


class PollOnceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "token"
        self.seen = []

    def handle(self, event, event_type):
        self.seen.append(event_type)

    def test_first_run_records_position_without_backfill(self):
        cl = FakeClient({"events": [{"type": 29}], "syncToken": "10", "continuationToken": "x"})
        self.assertEqual(poll_once(cl, self.path, 1, self.handle), 0)
        self.assertEqual((self.seen, load_token(self.path), len(cl.calls)), ([], "10", 1))

    def test_resumes_from_saved_token_across_pages(self):
        save_token(self.path, "10")
        cl = FakeClient(
            {"events": [{"type": 13}, {"type": 29}], "syncToken": "12", "continuationToken": "c"},
            {"events": [{"type": 54}], "syncToken": "13"},
        )
        self.assertEqual(poll_once(cl, self.path, 1, self.handle), 2)
        self.assertEqual(self.seen, [29, 54])
        self.assertEqual(cl.calls, [("10", None), ("10", "c")])
        self.assertEqual(load_token(self.path), "13")

    def test_handler_failure_keeps_position(self):
        save_token(self.path, "10")
        cl = FakeClient({"events": [{"type": 29}], "syncToken": "12"})

        def boom(event, event_type):
            raise OSError

        with self.assertRaises(OSError):
            poll_once(cl, self.path, 1, boom)
        self.assertEqual(load_token(self.path), "10")


if __name__ == "__main__":
    unittest.main()
