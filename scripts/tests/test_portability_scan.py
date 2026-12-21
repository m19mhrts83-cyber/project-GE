#!/usr/bin/env python3
"""「人に渡せる作り」KPI（アイテム455）の数え方。架空の値だけ。個人の値は書かない。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_portability_scan as m  # noqa: E402


AT = "@"  # 架空のメールを作るため（公開ガードに見本の宛先を書かない）


def kinds(line, lit=None):
    return m.line_kinds(line, m.compile_literals(lit or {}), set())


class LineKindsTest(unittest.TestCase):
    def test_home_path(self):
        self.assertEqual(kinds('p = "/Users/tanaka/work"'), {"home_path"})
        self.assertEqual(kinds('p = "/Users/Shared/x" # /Users/<you>/y /Users/runner/z'), set())

    def test_email_placeholder_and_images(self):
        self.assertEqual(kinds(f"to = 'taro{AT}mail-sample.jp'"), {"email"})
        self.assertEqual(kinds(f"to = 'a{AT}example.com' icon{AT}2x.png noreply{AT}foo.jp"), set())

    def test_allow_domain(self):
        self.assertEqual(m.line_kinds(f"a{AT}corp-sample.jp", {}, {"corp-sample.jp"}), set())

    def test_slack_id_needs_context(self):
        self.assertEqual(kinds('SLACK_CHANNEL = "C01ABCDE2FG"'), {"slack_id"})
        self.assertEqual(kinds('X = "C01ABCDE2FG"'), set())

    def test_supabase_and_google(self):
        self.assertEqual(kinds("u='https://abcdefghijklmnopqrst.supabase.co'"), {"supabase"})
        self.assertEqual(kinds("https://drive.google.com/drive/folders/" + "A1b2C3d4E5" * 3), {"google_id"})

    def test_private_literal(self):
        lit = {"person_name": {"架空太郎"}, "member_no": {"900123"}}
        self.assertEqual(kinds("# 架空太郎さんへ", lit), {"person_name"})
        self.assertEqual(kinds("id=900123", lit), {"member_no"})
        self.assertEqual(kinds("id=9001234", lit), set())  # 数字の途中は当てない

    def test_count_is_per_line_and_kind(self):
        self.assertEqual(kinds(f"/Users/a1/x /Users/b2/y a{AT}b-sample.jp c{AT}d-sample.jp"), {"home_path", "email"})


class EnvKindTest(unittest.TestCase):
    def test_kind_and_skips(self):
        self.assertEqual(m._env_kind("PERSONAL_EMAIL"), "email")
        self.assertIsNone(m._env_kind("ZAIM_PASSWORD"))
        self.assertIsNone(m._env_kind("COMPANY_BANK_NAME"))
        self.assertEqual(m._env_kind("PERSONAL_NAME_FAMILY"), "person_name")
        self.assertEqual(m._env_kind("SLACK_OWNER_USER_ID"), "slack_id")

    def test_variants_drop_short(self):
        self.assertEqual(m._literal_variants("email", "ab@c"), set())
        self.assertIn("山田太郎", m._literal_variants("person_name", "山田 太郎"))
        self.assertEqual(m._literal_variants("supabase", "https://abcdefghijklmnopqrst.supabase.co"), {"abcdefghijklmnopqrst"})


class FileRulesTest(unittest.TestCase):
    def test_is_code(self):
        self.assertTrue(m.is_code("scripts/a.py"))
        self.assertFalse(m.is_code("scripts/tests/test_a.py"))
        self.assertFalse(m.is_code("docs/a.md"))
        self.assertFalse(m.is_code("config/x.example.yaml"))
        self.assertFalse(m.is_code("apps/x/node_modules/a.js"))

    def test_area(self):
        self.assertEqual(m.area_of("docs/AIエージェントチーム/300_品質室/x.py"), "室:300_品質室")
        self.assertEqual(m.area_of("apps/loopware/a.ts"), "アプリ:loopware")
        self.assertEqual(m.area_of("scripts/a.py"), "scripts")

    def test_env_reads_only_personal_names(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            (r / "a.py").write_text('os.environ.get("OWNER_EMAIL")\nos.environ.get("API_TOKEN")\nos.getenv("SLACK_CHANNEL_ID")\nos.getenv("DEBUG")\n')
            (r / "b.ts").write_text("process.env.COMPANY_PHONE; process.env.NODE_ENV")
            self.assertEqual(m.env_reads(r, ["a.py", "b.ts"]), {"OWNER_EMAIL", "SLACK_CHANNEL_ID", "COMPANY_PHONE"})

    def test_listed_names(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            (r / "config").mkdir()
            (r / "config" / "personal.example.env").write_text("# メモ\nOWNER_EMAIL=\n# SLACK_CHANNEL_ID=\n")
            self.assertEqual(m.listed_env_names(r), {"OWNER_EMAIL", "SLACK_CHANNEL_ID"})

    def test_handover_sections(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "CLAUDE.md"
            p.write_text("# x\n## 人に渡す時に変える所\n- a\n## 入れる物の一覧\n- b\n")
            u = m.handover_unit(p, "社員", "111_x")
            self.assertTrue(u["change"] and u["install"])
            p.write_text("# x\n本文に 入れる物の一覧 と書いただけ\n")
            u = m.handover_unit(p, "社員", "111_x")
            self.assertFalse(u["change"] or u["install"])


class EndToEndTest(unittest.TestCase):
    def test_collect_never_prints_values(self):
        secret = "架空花子さん専用"
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            subprocess.run(["git", "init", "-q", str(r)], check=True)
            (r / "scripts").mkdir()
            (r / "scripts" / "a.py").write_text(f"# {secret}\nx = '/Users/tanaka/a'\n")
            (r / "scripts" / "b.py").write_text("print('ok')\n")
            subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
            pf = r / "pat.json"
            pf.write_text(json.dumps({"literals": {"person_name": [secret]}}))
            import os
            os.environ["JARVIS_PORTABILITY_PATTERNS_FILE"] = str(pf)
            try:
                rep = m.collect(r, public_only=True)
            finally:
                del os.environ["JARVIS_PORTABILITY_PATTERNS_FILE"]
            out = json.dumps(m.public_view(rep), ensure_ascii=False) + m.brief(rep)
            self.assertNotIn(secret, out)
            self.assertNotIn("tanaka", out)
            self.assertEqual(rep["A_hardcoded"], 2)
            self.assertEqual(rep["B_clean_file_pct"], 50.0)
            self.assertEqual(rep["top_files"][0]["path"], "scripts/a.py")


class ItemJudgeTest(unittest.TestCase):
    """アイテム523: 項目ごとの A 判定（架空の値だけ）。"""

    def _repo(self, d, code, doc):
        r = Path(d)
        (r / "scripts").mkdir()
        (r / "config").mkdir()
        (r / "docs").mkdir()
        (r / "scripts" / "x.py").write_text(code)
        (r / "docs" / "x.md").write_text(doc)
        (r / "config" / "personal.example.env").write_text("OWNER_NAME=\n")
        (r / "config" / "portability_items.yaml").write_text(
            "items:\n  - id: x\n    name: 例\n    files: [scripts/x.py]\n    docs: [docs/x.md]\n"
        )
        return r

    def _judge(self, r):
        return m.judge_items(r, {}, set(), m.listed_env_names(r))[0]

    def test_ready_when_clean_listed_and_sections(self):
        doc = "## 人に渡す時に変える所\n- a\n## 入れる物の一覧\n- b\n"
        with tempfile.TemporaryDirectory() as d:
            r = self._repo(d, "from jarvis_personal_config import personal_value\nn = personal_value('OWNER_NAME')\n", doc)
            j = self._judge(r)
            self.assertEqual(j["grade"], "A", j)

    def test_not_ready_reasons(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._repo(d, "x = '/Users/tanaka/a'\nimport os\ny = os.environ.get('OWNER_EMAIL')\n", "# 見出しだけ\n")
            j = self._judge(r)
            self.assertEqual(j["grade"], "B")
            self.assertEqual(j["hardcoded"], 1)
            self.assertEqual(j["env_missing"], ["OWNER_EMAIL"])
            self.assertFalse(j["handover_ok"])
            self.assertNotIn("tanaka", json.dumps(j, ensure_ascii=False))

    def test_missing_file_is_not_ready(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._repo(d, "print(1)\n", "## 人に渡す時に変える所\n## 入れる物の一覧\n")
            (r / "scripts" / "x.py").unlink()
            self.assertEqual(self._judge(r)["grade"], "B")

    def test_repo_items_config_loads(self):
        items = m.load_items(REPO)
        self.assertGreaterEqual(len(items), 8)
        for it in items:
            self.assertTrue(it["files"] and it["docs"])


if __name__ == "__main__":
    unittest.main()
