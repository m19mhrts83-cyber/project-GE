"""神大家AIナビ: 登録・承認メールの GAS の初回設定（kamiooya_notify_claim）。偽の GAS で、外へは出ない。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import kamiooya_notify_claim as nc  # noqa: E402

URL = "https://script.google.com/macros/s/" + "A" * 40 + "/exec"


class FakeGas:
    def __init__(self, claimed=False):
        self.props = {"SHARED_SECRET": "old"} if claimed else {}
        self.posts = []

    def __call__(self, req, timeout=60):
        if req.data is None:
            body = {"service": "kamiooya-qa-registration-notify", "claimed": bool(self.props.get("SHARED_SECRET"))}
        else:
            d = json.loads(req.data)
            self.posts.append(d)
            if self.props.get("SHARED_SECRET"):
                body = {"ok": False, "error": "ALREADY_CLAIMED"}
            else:
                self.props.update({"SHARED_SECRET": d["new_secret"], **d["settings"]})
                body = {"ok": True, "set": sorted(["SHARED_SECRET", *d["settings"]])}
        return io.BytesIO(json.dumps(body).encode())


class ClaimTest(unittest.TestCase):
    def test_claim_sets_secret_once_and_returns_next_values(self):
        gas = FakeGas()
        got, values = nc.claim(URL, {"NOTIFY_APP_URL": "https://app.example.test", "NOTIFY_ADMIN_TO": "a@example.test"}, gas)
        self.assertTrue(got["ok"])
        self.assertEqual(values["NOTIFY_WEBHOOK_URL_NEXT"], URL)
        self.assertGreaterEqual(len(values["NOTIFY_SHARED_SECRET_NEXT"]), 32)
        self.assertEqual(gas.props["SHARED_SECRET"], values["NOTIFY_SHARED_SECRET_NEXT"])
        self.assertEqual(gas.props["REPLY_TO"], "")
        with self.assertRaises(SystemExit):  # 2回目は入れない
            nc.claim(URL, {"NOTIFY_APP_URL": "https://app.example.test"}, gas)

    def test_refuses_wrong_url_or_already_claimed(self):
        with self.assertRaises(SystemExit):
            nc.check("https://example.test/exec", FakeGas())
        with self.assertRaises(SystemExit):
            nc.claim(URL, {"NOTIFY_APP_URL": "x"}, FakeGas(claimed=True))

    def test_env_write_keeps_other_lines_and_promote_keeps_prev(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("# c\nA=1\nNOTIFY_WEBHOOK_URL=old-url\nNOTIFY_SHARED_SECRET=old-secret\n", encoding="utf-8")
            nc.set_env(p, {"NOTIFY_WEBHOOK_URL_NEXT": URL, "NOTIFY_SHARED_SECRET_NEXT": "n" * 40})
            env = nc.read_env(p)
            self.assertEqual((env["A"], env["NOTIFY_WEBHOOK_URL"]), ("1", "old-url"))  # まだ切り替えない
            nc.set_env(p, nc.promote(env))
            env = nc.read_env(p)
            self.assertEqual(env["NOTIFY_WEBHOOK_URL"], URL)
            self.assertEqual(env["NOTIFY_WEBHOOK_URL_PREV"], "old-url")
            self.assertEqual(env["NOTIFY_SHARED_SECRET_PREV"], "old-secret")
            self.assertTrue(p.read_text().startswith("# c\nA=1\n"))


if __name__ == "__main__":
    unittest.main()
