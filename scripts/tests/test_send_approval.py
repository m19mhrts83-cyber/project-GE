"""送信の承認（scripts/send_approval.py・アイテム709）。架空の値だけ。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import send_approval as sa  # noqa: E402

NOW = 1795910400
AID = "sa-0123456789abcdef"
ENV = {"SEND_APPROVAL_ACTION_TOKEN": "sa-key"}
# apps/jarvis-dashboard/tests/sendApproval.test.mjs と同じ値
VECTOR_URL = "https://jarvis-dashboard-amber.vercel.app/send-approval/sa-0123456789abcdef?s=adf0959159.1796169600"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class FakeStore:
    def __init__(self, *rows):
        self.rows = {r["id"]: dict(r) for r in rows}

    def insert(self, row):
        self.rows[row["id"]] = {"state": "waiting", **row}

    def get(self, aid, cols="*"):
        return dict(self.rows[aid])

    def list(self, states, cols=""):
        return [dict(r) for r in self.rows.values() if r["state"] in states]

    def move(self, aid, frm, fields, cols=""):
        r = self.rows[aid]
        if r["state"] not in frm:
            return None
        r.update(fields)
        return dict(r)

    def expire_waiting(self, now_iso):
        return 0

    def stop_stuck(self, before_iso):
        return 0

    def recent_stuck(self, after_iso):
        return []

    def open_direct(self, after_iso=""):
        return []


def run(argv, store):
    o, e = io.StringIO(), io.StringIO()
    with patch.object(sa, "load_private_env"), patch.dict(sa.os.environ, ENV), redirect_stdout(o), redirect_stderr(e):
        rc = sa.main(argv, store=store)
    return rc, o.getvalue(), e.getvalue()


class LinkTest(unittest.TestCase):
    def test_vector_matches_ts_and_expiry_is_request_expiry(self):
        exp = datetime.fromtimestamp(NOW, timezone.utc) + timedelta(hours=72)
        self.assertEqual(sa.page_url(AID, exp, now=NOW, env=ENV), VECTOR_URL)
        self.assertEqual(sa.page_url(AID, exp, now=NOW, env={}), "")
        # 本番は予備の鍵を受けないので、物件ゲートの鍵だけでは URL を出さない
        self.assertEqual(sa.page_url(AID, exp, now=NOW, env={"PROPERTY_GATE_ACTION_TOKEN": "g"}), "")


class CreateTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.body = self.dir / "b.txt"
        self.body.write_text("本文です\n  字下げも\n", encoding="utf-8")
        self.args = ["create", "--by", "001", "--item", "709", "--channel", "form", "--title", "試し", "--destination", "試しのフォーム", "--body-file", str(self.body)]

    def test_create_keeps_body_as_is_and_prints_url(self):
        png = self.dir / "a.png"
        png.write_bytes(PNG)
        st = FakeStore()
        rc, o, _ = run([*self.args, "--image", f"{png}::確認画面"], st)
        self.assertEqual(rc, 0)
        got = json.loads(o)
        self.assertRegex(got["url"], r"/send-approval/sa-[0-9a-f]{16}\?s=[0-9a-f]{10}\.\d+$")
        row = st.rows[got["id"]]
        self.assertEqual(row["body"], "本文です\n  字下げも\n")
        self.assertEqual((row["images"][0]["mime"], row["images"][0]["caption"]), ("image/png", "確認画面"))

    def test_refuses_empty_body_bad_image_and_long_expiry(self):
        self.body.write_text(" \n", encoding="utf-8")
        st = FakeStore()
        self.assertEqual(run(self.args, st)[0], 2)
        self.body.write_text("x", encoding="utf-8")
        self.assertEqual(run([*self.args, "--image", str(self.body)], st)[0], 2)
        self.assertEqual(run([*self.args, "--image", str(self.dir / "none.png")], st)[0], 2)
        self.assertEqual(run([*self.args, "--hours", "400"], st)[0], 2)
        self.assertEqual(st.rows, {})

    def test_refuses_too_large_images(self):
        with self.assertRaises(sa.SendApprovalError):
            sa.build_row(by="a", channel="mail", title="t", destination="d", body="b", images=[{"b64": "A" * (sa.MAX_IMAGES_B64 + 1)}])


class FlowTest(unittest.TestCase):
    def row(self, state):
        return {"id": AID, "state": state, "title": "t", "body": "b", "images": [{"mime": "image/png", "b64": "AAAA"}]}

    def test_check_exit_codes(self):
        self.assertEqual(run(["check"], FakeStore(self.row("pressed")))[0], 0)
        self.assertEqual(run(["check"], FakeStore(self.row("waiting")))[0], 1)

    def test_unreadable_store_is_not_nothing_pending(self):
        class Broken(FakeStore):
            def list(self, *a, **k):
                raise sa.SendApprovalError("届かない")

        self.assertEqual(run(["check"], Broken())[0], 2)

    def test_claim_only_once_and_only_after_press(self):
        st = FakeStore(self.row("waiting"))
        self.assertEqual(run(["claim", AID, "--by", "x"], st)[0], 2)
        st.rows[AID]["state"] = "pressed"
        rc, o, _ = run(["claim", AID, "--by", "x"], st)
        self.assertEqual((rc, json.loads(o)["body"]), (0, "b"))
        self.assertEqual(run(["claim", AID, "--by", "y"], st)[0], 2)

    def test_finish_and_cancel(self):
        st = FakeStore(self.row("pressed"))
        self.assertEqual(run(["finish", AID, "--result", "sent"], st)[0], 2)  # claim の前
        run(["claim", AID, "--by", "x"], st)
        self.assertEqual(run(["cancel", AID, "--reason", "やめ"], st)[0], 2)  # 送り始めた後
        self.assertEqual(run(["finish", AID, "--result", "unknown", "--note", "画面が落ちた"], st)[0], 0)
        self.assertEqual(run(["finish", AID, "--result", "sent", "--note", "控えで確認"], st)[0], 0)
        self.assertEqual((st.rows[AID]["state"], st.rows[AID]["images"]), ("sent", []))
        st2 = FakeStore(self.row("pressed"))
        self.assertEqual(run(["cancel", AID, "--reason", "やめ"], st2)[0], 0)

    def test_bad_id(self):
        with self.assertRaises(sa.SendApprovalError):
            sa.check_id("sa-x&state=eq.waiting")


if __name__ == "__main__":
    unittest.main()
