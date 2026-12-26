"""2026-12-23: estate の送信用 token が gmail.send だけに縮んだ件の再発防止。

- reauth_estate_gmail_send: refresh で 3 つの許可が残っていればブラウザを出さずに記録を戻す。
  同意の結果が狭い時は既存 token を上書きしない。--token で別の場所の鍵も扱える。
- jarvis_gmail_token_health: mail_automation/token_estate.json も点検する。
"""
import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MANUAL = REPO / "215_kamiooya/C1_cursor/1b_Cursorマニュアル"
sys.path.insert(0, str(MANUAL))
sys.path.insert(0, str(REPO / "scripts"))

import gmail_api_scopes as S  # noqa: E402

FULL = list(S.GMAIL_SCOPES_215)
SEND = ["https://www.googleapis.com/auth/gmail.send"]


class _State:
    refresh_granted = FULL
    refresh_fail = False
    flow_granted = FULL
    flow_calls = 0


def _install_fake_google():
    class Creds:
        def __init__(self, info, scopes):
            self.info, self.scopes, self.granted_scopes = dict(info), list(scopes), None

        @classmethod
        def from_authorized_user_info(cls, info, scopes):
            return cls(info, scopes)

        def refresh(self, req):
            if _State.refresh_fail:
                raise RuntimeError("invalid_grant")
            self.granted_scopes = _State.refresh_granted

        def to_json(self):
            return json.dumps({**self.info, "token": "new", "scopes": self.scopes})

    class Flow:
        def __init__(self, scopes):
            self.scopes = scopes

        @classmethod
        def from_client_secrets_file(cls, path, scopes):
            return cls(scopes)

        def run_local_server(self, **kw):
            _State.flow_calls += 1
            c = Creds({"refresh_token": "fresh", "client_id": "c", "client_secret": "s",
                       "token_uri": "u"}, _State.flow_granted)
            c.granted_scopes = _State.flow_granted
            return c

    mods = {
        "google": types.ModuleType("google"),
        "google.auth": types.ModuleType("google.auth"),
        "google.auth.transport": types.ModuleType("google.auth.transport"),
        "google.auth.transport.requests": types.ModuleType("google.auth.transport.requests"),
        "google.oauth2": types.ModuleType("google.oauth2"),
        "google.oauth2.credentials": types.ModuleType("google.oauth2.credentials"),
        "google_auth_oauthlib": types.ModuleType("google_auth_oauthlib"),
        "google_auth_oauthlib.flow": types.ModuleType("google_auth_oauthlib.flow"),
    }
    mods["google.auth.transport.requests"].Request = lambda: None
    mods["google.oauth2.credentials"].Credentials = Creds
    mods["google_auth_oauthlib.flow"].InstalledAppFlow = Flow
    sys.modules.update(mods)


class _Base(unittest.TestCase):
    def setUp(self):
        self._saved = {k: v for k, v in sys.modules.items()
                       if k.split(".")[0] in ("google", "google_auth_oauthlib", "gmail_to_yoritoori",
                                              "reauth_estate_gmail_send", "gmail_token_sync")}
        _State.refresh_granted, _State.refresh_fail = FULL, False
        _State.flow_granted, _State.flow_calls = FULL, 0
        _install_fake_google()
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        cred = t / "credentials.json"
        cred.write_text("{}")
        g2y = types.ModuleType("gmail_to_yoritoori")
        g2y.credentials_path = cred
        sys.modules["gmail_to_yoritoori"] = g2y
        sync = types.ModuleType("gmail_token_sync")
        self.synced = []

        def _sync(path, payload, **kw):
            self.synced.append(Path(path))
            Path(path).write_text(payload)

        sync.save_token_json_and_sync = _sync
        sys.modules["gmail_token_sync"] = sync
        sys.modules.pop("reauth_estate_gmail_send", None)
        self.R = importlib.import_module("reauth_estate_gmail_send")
        self.token = t / "mail_automation_token_estate.json"
        self.token.write_text(json.dumps({"refresh_token": "r", "client_id": "c", "client_secret": "s",
                                          "token_uri": "u", "scopes": SEND, "account": ""}))

    def tearDown(self):
        for k in [k for k in sys.modules if k.split(".")[0] in
                  ("google", "google_auth_oauthlib", "gmail_to_yoritoori",
                   "reauth_estate_gmail_send", "gmail_token_sync")]:
            del sys.modules[k]
        sys.modules.update(self._saved)
        self.tmp.cleanup()


class ReauthTests(_Base):
    def test_heals_without_browser_when_refresh_token_still_full(self):
        rc = self.R.main(["--token", str(self.token)])
        self.assertEqual(rc, 0)
        self.assertEqual(_State.flow_calls, 0)
        d = json.loads(self.token.read_text())
        self.assertEqual(d["scopes"], FULL)
        self.assertIn("account", d)
        self.assertEqual(self.token.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.synced, [])  # 1b 以外の鍵は Secret / OneDrive へ流さない

    def test_narrow_consent_does_not_overwrite(self):
        _State.refresh_fail = True
        _State.flow_granted = SEND
        before = self.token.read_text()
        rc = self.R.main(["--token", str(self.token)])
        self.assertEqual(rc, 1)
        self.assertEqual(_State.flow_calls, 1)
        self.assertEqual(self.token.read_text(), before)

    def test_full_consent_overwrites(self):
        _State.refresh_fail = True
        rc = self.R.main(["--token", str(self.token), "--force-consent"])
        self.assertEqual(rc, 0)
        self.assertEqual(_State.flow_calls, 1)
        d = json.loads(self.token.read_text())
        self.assertEqual(d["refresh_token"], "fresh")
        self.assertEqual(set(d["scopes"]), set(FULL))


class HealHelperTests(_Base):
    def test_partial_grant_leaves_file(self):
        _State.refresh_granted = SEND
        rec = json.loads(self.token.read_text())
        self.assertFalse(S.heal_token_scopes_via_refresh(self.token, rec))
        self.assertEqual(json.loads(self.token.read_text())["scopes"], SEND)


class HealthCoversMailAutomationTests(unittest.TestCase):
    def test_mail_automation_estate_listed(self):
        import jarvis_gmail_token_health as H

        labels = {label: p for label, p in H._token_entries()}
        self.assertIn("estate_mail_automation", labels)
        self.assertEqual(labels["estate_mail_automation"].name, "token_estate.json")
        self.assertEqual(labels["estate_mail_automation"].parent.name, "mail_automation")


if __name__ == "__main__":
    unittest.main()
