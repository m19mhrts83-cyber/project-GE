"""kamiooya_navi_dropbox_backup の除外・走査・入れ替えのテスト。"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import kamiooya_navi_dropbox_backup as b  # noqa: E402


def _real_looking(*parts: str) -> str:
    # テストファイル自体が秘密の形にならないよう、組み立てて作る
    return "".join(parts)


class BackupTest(unittest.TestCase):


    def test_is_excluded_by_component_and_glob(self):
        pats = ["node_modules", ".env", ".env.*", "state", "*.csv", "運用記録_*"]
        assert b.is_excluded("apps/x/node_modules/a.js", pats)
        assert b.is_excluded("a/scripts/.env", pats)
        assert b.is_excluded("a/scripts/.env.local", pats)
        assert b.is_excluded("a/state/x.json", pats)
        assert b.is_excluded("a/data/knowledge.csv", pats)
        assert b.is_excluded("a/運用記録_20261027.md", pats)
        assert not b.is_excluded("a/scripts/build_delta_csv.py", pats)
        assert not b.is_excluded("a/scripts/run_westudy_pipeline.sh", pats)


    def test_prune_removes_files_and_empty_dirs(self):
        tmp_path = Path(tempfile.mkdtemp())
        (tmp_path / "keep").mkdir()
        (tmp_path / "keep" / "a.py").write_text("x")
        (tmp_path / "state").mkdir()
        (tmp_path / "state" / "ids.json").write_text("{}")
        (tmp_path / "keep" / ".env").write_text("K=v")
        assert b.prune(tmp_path, ["state", ".env"]) == 2
        assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")) == ["keep", "keep/a.py"]


    def test_scan_flags_secrets_and_personal_info(self):
        text = "\n".join([
            "key = '" + _real_looking("sk-ant-", "a" * 10, "B" * 20) + "'",
            "url = 'https://" + _real_looking("hooks.slack.com/services/", "T000/B000/abc") + "'",
            "mail = '" + _real_looking("taro.yamada", "@", "gmail.com") + "'",
            "tel = '" + _real_looking("090-", "1234-", "5678") + "'",
            "password = '" + _real_looking("Hunter2", "Pass9x") + "'",
        ])
        hits = b.scan_text(text, set())
        assert hits.get("anthropic_or_openai_key") == 1
        assert hits.get("slack_webhook") == 1
        assert hits.get("email") == 1
        assert hits.get("phone") == 1
        assert hits.get("password_literal") == 1


    def test_scan_ignores_examples_placeholders_and_anon_jwt(self):
        def seg(d):
            return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

        anon = seg({"alg": "HS256"}) + "." + seg({"role": "anon", "iss": "supabase"}) + "." + "s" * 20
        service = seg({"alg": "HS256"}) + "." + seg({"role": "service_role", "iss": "supabase"}) + "." + "s" * 20
        text = "\n".join([
            "a@example.com user@example.test noreply@x.jp logo@2x.png",  # public-ok: 例示用の宛先と画像名（走査が誤検知しないことの確認）
            "secret: 'fixture-ops-secret-0123456789abcdef'",
            "password = process.env.PASSWORD_VALUE",
            "anon = '" + anon + "'",
            "version 2026-12-11 / 03-1234",
        ])
        assert b.scan_text(text, set()) == {}
        assert b.scan_text("k='" + service + "'", set()) == {"jwt": 1}


    def test_allowlist_by_fingerprint(self):
        mail = _real_looking("info", "@", "kamiooya-club.jp")
        assert b.scan_text(mail, set()) == {"email": 1}
        assert b.scan_text(mail, {b.fingerprint(mail.lower())}) == {}


    def test_swap_into_replaces_only_after_copy(self):
        tmp_path = Path(tempfile.mkdtemp())
        dest = tmp_path / "dest"
        (dest / "01").mkdir(parents=True)
        (dest / "01" / "old.txt").write_text("old")
        (dest / "other").mkdir()
        staged = tmp_path / "staged"
        staged.mkdir()
        (staged / "new.txt").write_text("new")
        b.swap_into(dest, "01", staged)
        assert sorted(p.name for p in (dest / "01").iterdir()) == ["new.txt"]
        assert sorted(p.name for p in dest.iterdir()) == ["01", "other"]


if __name__ == "__main__":
    unittest.main()
