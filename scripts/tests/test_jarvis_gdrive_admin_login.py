"""scripts/jarvis_gdrive_admin_login.py のテスト（ネット・ブラウザ・Google を起こさない）。

Google ライブラリは読み込まない（本体は使う時だけ import する）。.env・credentials はテスト用のダミーだけ。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_gdrive_admin_login as mod  # noqa: E402

KEYS = (
    "JARVIS_GDRIVE_ADMIN_CREDENTIALS",
    "JARVIS_GDRIVE_ADMIN_TOKEN",
    "JARVIS_GDRIVE_ADMIN_LOGIN_HINT",
    "JARVIS_GDRIVE_NOTEBOOKLM_FOLDER_NAME",
    "JARVIS_PRIVATE_ENV_FILE",
    "NOTEBOOKLM_EMAIL",
    "GDRIVE_REFRESH_TOKEN",
)
DUMMY_SECRET = "dummy-secret-for-test-0123456789"


class _EnvCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        clean = {k: v for k, v in os.environ.items() if k not in KEYS}
        # 存在しない .env を指して、Mac の本物の .env を読ませない
        clean["JARVIS_PRIVATE_ENV_FILE"] = str(self.dir / "none.env")
        self.env = mock.patch.dict(os.environ, clean, clear=True)
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()


class TestPaths(_EnvCase):
    def test_defaults_are_repo_relative(self) -> None:
        self.assertEqual(mod.credentials_path(), mod.MANUAL / "credentials.json")
        self.assertEqual(mod.token_path(), mod.MANUAL / "token_drive_admin.json")
        self.assertTrue(str(mod.MANUAL).startswith(str(mod.REPO)))
        self.assertEqual(mod.folder_name(), "200_NoteBookLM")

    def test_env_overrides_and_tilde(self) -> None:
        os.environ["JARVIS_GDRIVE_ADMIN_CREDENTIALS"] = "~/x/cred.json"
        os.environ["JARVIS_GDRIVE_ADMIN_TOKEN"] = str(self.dir / "tok.json")
        os.environ["JARVIS_GDRIVE_NOTEBOOKLM_FOLDER_NAME"] = "other"
        self.assertEqual(mod.credentials_path(), Path.home() / "x" / "cred.json")
        self.assertEqual(mod.token_path(), self.dir / "tok.json")
        self.assertEqual(mod.folder_name(), "other")

    def test_private_env_explicit_only(self) -> None:
        self.assertEqual(mod.private_env_candidates(), [self.dir / "none.env"])
        self.assertEqual(mod.private_env_path(), self.dir / "none.env")

    def test_private_env_fallback_order(self) -> None:
        del os.environ["JARVIS_PRIVATE_ENV_FILE"]
        home = self.dir / "home"
        (home / "git-repos").mkdir(parents=True)
        fake_repo = self.dir / "repo"
        fake_repo.mkdir()
        with mock.patch.object(mod, "REPO", fake_repo), mock.patch.object(
            Path, "home", return_value=home
        ):
            self.assertEqual(mod.private_env_path(), fake_repo / ".env.jarvis_private")
            (home / "git-repos" / ".env.jarvis_private").write_text("", encoding="utf-8")
            self.assertEqual(mod.private_env_path(), home / "git-repos" / ".env.jarvis_private")
            (fake_repo / ".env.jarvis_private").write_text("", encoding="utf-8")
            self.assertEqual(mod.private_env_path(), fake_repo / ".env.jarvis_private")


class TestEnvLoading(_EnvCase):
    def test_parse_env_text(self) -> None:
        text = "# c\nexport A=1\nB='two words'\nC=\"q\"\nbad line\n1X=no\nD=a=b\n"
        self.assertEqual(
            mod.parse_env_text(text), {"A": "1", "B": "two words", "C": "q", "D": "a=b"}
        )

    def test_load_does_not_override(self) -> None:
        envf = self.dir / "p.env"
        envf.write_text("NOTEBOOKLM_EMAIL=from-file@example.com\nGDRIVE_REFRESH_TOKEN=x\n", encoding="utf-8")
        os.environ["GDRIVE_REFRESH_TOKEN"] = "already"
        self.assertTrue(mod.load_private_env(envf))
        self.assertEqual(os.environ["NOTEBOOKLM_EMAIL"], "from-file@example.com")
        self.assertEqual(os.environ["GDRIVE_REFRESH_TOKEN"], "already")

    def test_load_missing_file(self) -> None:
        self.assertFalse(mod.load_private_env(self.dir / "missing.env"))

    def test_login_hint_order(self) -> None:
        self.assertIsNone(mod.default_login_hint())
        os.environ["NOTEBOOKLM_EMAIL"] = "nb@example.com"
        self.assertEqual(mod.default_login_hint(), "nb@example.com")
        os.environ["JARVIS_GDRIVE_ADMIN_LOGIN_HINT"] = "hint@example.com"
        self.assertEqual(mod.default_login_hint(), "hint@example.com")


class TestHelpers(_EnvCase):
    def test_mask_email(self) -> None:
        self.assertEqual(mod.mask_email("someone@example.co.jp"), "s***@***.jp")
        self.assertEqual(mod.mask_email(None), "(指定なし・アカウント選択)")
        self.assertNotIn("example", mod.mask_email("someone@example.com"))

    def test_oauth_kwargs(self) -> None:
        self.assertEqual(
            mod._oauth_url_kwargs(None), {"access_type": "offline", "prompt": "consent"}
        )
        self.assertEqual(mod._oauth_url_kwargs("a@b.c")["login_hint"], "a@b.c")

    def test_folder_id_from_url(self) -> None:
        self.assertEqual(
            mod.folder_id_from_url("https://drive.google.com/drive/folders/AbC_-123?usp=x"),
            "AbC_-123",
        )
        self.assertIsNone(mod.folder_id_from_url(""))

    def test_upsert_env_replaces_and_appends(self) -> None:
        envf = self.dir / "w.env"
        envf.write_text("KEEP=1\nGDRIVE_CLIENT_ID=old\n", encoding="utf-8")
        mod.upsert_env(envf, {"GDRIVE_CLIENT_ID": r"new\1", "GDRIVE_REFRESH_TOKEN": "r"})
        self.assertEqual(
            envf.read_text(encoding="utf-8"),
            "KEEP=1\nGDRIVE_CLIENT_ID=new\\1\nGDRIVE_REFRESH_TOKEN=r\n",
        )

    def test_client_bits(self) -> None:
        cred = self.dir / "cred.json"
        cred.write_text(
            json.dumps({"installed": {"client_id": " id ", "client_secret": DUMMY_SECRET}}),
            encoding="utf-8",
        )
        self.assertEqual(mod._client_bits(cred), ("id", DUMMY_SECRET))


class TestDryRun(_EnvCase):
    def _run(self, *argv: str) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.main(list(argv))
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def test_dry_run_does_not_touch_google_or_print_secrets(self) -> None:
        envf = self.dir / "p.env"
        envf.write_text(
            f"NOTEBOOKLM_EMAIL=admin-user@example.com\nGDRIVE_REFRESH_TOKEN={DUMMY_SECRET}\n",
            encoding="utf-8",
        )
        os.environ["JARVIS_PRIVATE_ENV_FILE"] = str(envf)
        with mock.patch.object(mod, "load_credentials") as lc:
            out = self._run("--dry-run")
        lc.assert_not_called()
        self.assertIn("dry-run", out)
        self.assertIn("読込済", out)
        self.assertIn("GDRIVE_REFRESH_TOKEN: set", out)
        self.assertNotIn(DUMMY_SECRET, out)
        self.assertNotIn("admin-user", out)
        self.assertNotIn("example.com", out)

    def test_cli_login_hint_wins(self) -> None:
        os.environ["NOTEBOOKLM_EMAIL"] = "nb@example.com"
        out = self._run("--dry-run", "--login-hint", "zed@example.org")
        self.assertIn("z***@***.org", out)

    def test_google_libs_not_imported(self) -> None:
        self._run("--dry-run")
        self.assertNotIn("google_auth_oauthlib.flow", sys.modules.keys() - _PRELOADED)


_PRELOADED = set(sys.modules)

if __name__ == "__main__":
    unittest.main()
