import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_google_token_save as s

MAIL_AUTOMATION = Path(__file__).resolve().parents[2] / "215_kamiooya/C1_cursor/mail_automation"

RO = "https://www.googleapis.com/auth/gmail.readonly"
MOD = "https://www.googleapis.com/auth/gmail.modify"
SEND = "https://www.googleapis.com/auth/gmail.send"


class FakeCreds:
    def __init__(self, rt, scopes):
        self.rt, self.scopes = rt, scopes

    def to_json(self):
        return json.dumps({"token": "t", "refresh_token": self.rt, "scopes": self.scopes})


class SaveTests(unittest.TestCase):
    def test_readonly_refresh_does_not_write(self):
        """12/29: readonly の access token を保存すると、記録が 3 つでも送信が 403 になった。"""
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "token_estate.json"
            before = json.dumps({"token": "full", "refresh_token": "R", "scopes": [RO, MOD, SEND]})
            p.write_text(before)
            self.assertFalse(s.save_creds_keep_scopes(p, FakeCreds("R", [RO])))
            self.assertEqual(p.read_text(), before)

    def test_same_scopes_writes(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "token_estate.json"
            p.write_text(json.dumps({"token": "old", "refresh_token": "R", "scopes": [RO, MOD]}))
            self.assertTrue(s.save_creds_keep_scopes(p, FakeCreds("R", [MOD, RO, SEND])))
            self.assertEqual(json.loads(p.read_text())["token"], "t")

    def test_mirror_save_does_not_write_narrow_token(self):
        sys.path.insert(0, str(MAIL_AUTOMATION))
        import gmail_token_sync as g

        with tempfile.TemporaryDirectory() as t, mock.patch.object(g, "sync_token_mirrors") as sync:
            p = Path(t) / "token_estate.json"
            before = json.dumps({"refresh_token": "R", "scopes": [RO, SEND]})
            p.write_text(before)
            g.save_token_json_and_sync(p, FakeCreds("R", [RO]).to_json())
            self.assertEqual(p.read_text(), before)
            sync.assert_not_called()
            g.save_token_json_and_sync(p, FakeCreds("NEW", [RO]).to_json())
            self.assertEqual(json.loads(p.read_text())["refresh_token"], "NEW")

    def test_new_consent_uses_new_scopes(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "token.json"
            p.write_text(json.dumps({"refresh_token": "OLD", "scopes": [RO, MOD, SEND]}))
            s.save_creds_keep_scopes(p, FakeCreds("NEW", [RO]))
            self.assertEqual(json.loads(p.read_text())["scopes"], [RO])

    def test_new_file_and_string_scopes(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.json"
            s.save_creds_keep_scopes(p, FakeCreds("R", [RO]))
            self.assertEqual(json.loads(p.read_text())["scopes"], [RO])
            self.assertTrue(s.narrows_scopes(json.dumps({"refresh_token": "R", "scopes": RO}),
                                             {"refresh_token": "R", "scopes": f"{RO} {SEND}"}))


if __name__ == "__main__":
    unittest.main()
