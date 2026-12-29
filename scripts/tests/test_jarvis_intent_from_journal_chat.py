"""jarvis_intent_from_journal_chat.py のテスト（ネット・AI・画面・本物の設定なし）。

Supabase・定額 AI・子スクリプトは偽物、ホームと置き場は一時フォルダ。名前・件名は架空。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_intent_from_journal_chat as mod  # noqa: E402

KEY = "SECRET-VALUE"
SUPABASE = {"JARVIS_SUPABASE_URL": "https://example.invalid", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": KEY}


def mail(tid="t1", **kw):
    return {"id": tid, "kind": "skim", "subject": "退去と修繕の連絡", "summary": "要約", "payload": {}, **kw}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.state = Path(tmp.name) / "state"
        self.home.mkdir()
        # .env は読まず、環境変数だけを設定として見せる
        self.patch(mock.patch.dict(os.environ, {"JARVIS_STATE_DIR": str(self.state)}, clear=True))
        self.patch(mock.patch.object(mod, "personal_value", lambda k: os.environ.get(k, "")))
        self.patch(mock.patch.object(mod.Path, "home", return_value=self.home))
        self.run_child = self.patch(mock.patch.object(mod.subprocess, "run"))
        self.run_child.return_value = mock.Mock(stdout="", stderr="", returncode=0)

    def patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def write_journal(self, text, vault=None):
        day = mod.today_jst().strftime("%Y-%m-%d")
        base = (vault or self.home / "Documents/500_Obsidian_r1") / mod.JOURNAL_REL / day[:7]
        base.mkdir(parents=True)
        (base / f"{day}.md").write_text(text, encoding="utf-8")

    def write_chat(self, root, text, name="abcdefgh-1.jsonl"):
        root.mkdir(parents=True, exist_ok=True)
        rows = [
            {"role": "user", "message": {"content": [{"type": "text", "text": f"<user_query>{text}</user_query>"}]}},
            {"role": "assistant", "message": {"content": "返事"}},
        ]
        (root / name).write_text("\n".join(json.dumps(r) for r in rows) + "\n壊れた行\n", encoding="utf-8")

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mod.main(list(argv))
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        return rc, out.getvalue(), err.getvalue()


class SettingsTest(Base):
    def test_defaults_follow_home(self):
        self.assertEqual(mod.journal_dir(), self.home / "Documents/500_Obsidian_r1/01_Journaling/★Journal")
        with mock.patch.object(mod.Path, "home", return_value=Path("/Users/sample")):
            projects = Path("/Users/sample/.cursor/projects")
            self.assertEqual(mod.transcript_roots(), [
                projects / "Users-sample-Downloads/agent-transcripts",
                projects / "Users-sample-git-repos/agent-transcripts",
            ])
        os.environ.pop("JARVIS_STATE_DIR")
        self.assertEqual(mod.state_dir(), mod.REPO / ".jarvis_state")
        self.assertEqual(mod.child_python(), sys.executable)

    def test_overrides(self):
        os.environ.update({
            "JARVIS_OBSIDIAN_VAULT": "/x/vault",
            "JARVIS_INTENT_TRANSCRIPT_DIRS": "/x/a: /x/b:",
            "JARVIS_PYTHON_MAC": sys.executable,
        })
        self.assertEqual(mod.journal_dir(), Path("/x/vault") / mod.JOURNAL_REL)
        self.assertEqual(mod.transcript_roots(), [Path("/x/a"), Path("/x/b")])
        self.assertEqual(mod.child_python(), sys.executable)

    def test_broken_env_file_falls_back_to_environ(self):
        os.environ["JARVIS_OBSIDIAN_VAULT"] = "/x/vault"
        with mock.patch.object(mod, "personal_value", side_effect=ValueError):
            self.assertEqual(mod.journal_dir().parts[:3], ("/", "x", "vault"))

    def test_partner_keywords_come_from_setting(self):
        blob = "管理会社A と 管理会社B に電話"
        self.assertEqual(mod.rule_extract_themes(blob), [])
        os.environ[mod.PARTNER_KEYWORDS_ENV] = "管理会社A| 管理会社B |"
        themes = mod.rule_extract_themes(blob)
        self.assertEqual([t["id"] for t in themes], ["partner_ops"])
        self.assertEqual(themes[0]["keywords"], ["管理会社A", "管理会社B"])

    def test_generic_partner_words_still_work(self):
        self.assertEqual([t["id"] for t in mod.rule_extract_themes("退去のあと修繕")], ["partner_ops"])


class CheckTest(Base):
    def test_ng_lists_names_and_writes_nothing(self):
        rc, out, _ = self.run_main("--check")
        self.assertEqual(rc, 1)
        for word in ("JARVIS_SUPABASE_URL", "JARVIS_OBSIDIAN_VAULT", "JARVIS_INTENT_TRANSCRIPT_DIRS"):
            self.assertIn(word, out)
        self.assertFalse(self.state.exists())

    def test_ok_does_not_show_values(self):
        os.environ.update({**SUPABASE, mod.PARTNER_KEYWORDS_ENV: "管理会社A"})
        self.write_journal("x")
        self.write_chat(mod.transcript_roots()[1], "x")
        rc, out, _ = self.run_main("--check", "--push")
        self.assertEqual(rc, 0)
        self.assertNotIn("管理会社A", out)
        self.assertNotIn("example.invalid", out)
        self.assertFalse(self.state.exists())


class ReadTest(Base):
    def test_reads_journal_and_user_turns_only(self):
        self.write_journal("日誌の本文")
        root = mod.transcript_roots()[1]
        self.write_chat(root, "本人の発言")
        self.write_chat(root / "subagents", "子の発言")
        old = root / "old.jsonl"
        self.write_chat(root, "古い発言", old.name)
        os.utime(old, (0, 0))
        self.assertEqual([j["text"] for j in mod.read_recent_journals()], ["日誌の本文"])
        blob, used = mod.read_recent_user_chats()
        self.assertEqual(blob, "[chat abcdefgh]\n本人の発言")
        self.assertEqual(len(used), 1)

    def test_pull_uses_setting_python(self):
        os.environ["JARVIS_PYTHON_MAC"] = sys.executable
        self.assertEqual(mod.maybe_pull_journal(), 0)
        cmd = self.run_child.call_args.args[0]
        self.assertEqual(cmd, [sys.executable, str(mod.OGD_PULL), "--prefix", "01_Journaling/★Journal"])


class MainTest(Base):
    def setUp(self):
        super().setUp()
        self.sb = mock.MagicMock()
        self.digest = types.SimpleNamespace(build_and_maybe_push=mock.Mock())
        self.flat = types.SimpleNamespace(generate_json=mock.Mock(side_effect=RuntimeError("使えない")))
        self.patch(mock.patch.dict(sys.modules, {
            "supabase": types.SimpleNamespace(create_client=mock.Mock(return_value=self.sb)),
            "jarvis_other_mail_digest": self.digest,
            "jarvis_flat_ai": self.flat,
        }))
        self.items = self.patch(mock.patch.object(mod, "fetch_pending_other", return_value=[mail()]))
        self.write_journal("退去のあと修繕を頼む")

    def updated(self):
        return [c.args[0] for c in self.sb.table.return_value.update.call_args_list]

    def test_push_without_settings_stops_before_anything(self):
        os.environ["JARVIS_SUPABASE_URL"] = SUPABASE["JARVIS_SUPABASE_URL"]
        rc, out, err = self.run_main("--pull-journal", "--push")
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("設定が足りません: JARVIS_SUPABASE_SERVICE_ROLE_KEY（", err)
        self.run_child.assert_not_called()
        self.flat.generate_json.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_dry_run_without_settings_continues(self):
        rc, out, err = self.run_main("--dry-run", "--no-llm")
        self.assertEqual(rc, 0)
        self.assertIn("メールの照合を飛ばします", err)
        self.assertEqual(json.loads(out)["promoted"], [])
        self.flat.generate_json.assert_not_called()

    def test_dry_run_wins_over_push(self):
        os.environ.update(SUPABASE)
        rc, out, _ = self.run_main("--dry-run", "--push", "--no-llm")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["promoted"][0]["action"], "skim_to_mail")
        self.sb.table.assert_not_called()
        self.digest.build_and_maybe_push.assert_not_called()
        self.assertFalse((self.state / "intent_sync.json").exists())

    def test_push_promotes_and_saves(self):
        os.environ.update(SUPABASE)
        rc, out, _ = self.run_main("--push")  # AI が使えない時は規則で抽出
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["via"], "rule")
        self.assertEqual([(u["kind"], u["priority"]) for u in self.updated()], [("mail", "high")])
        self.assertEqual(self.sb.table.return_value.upsert.call_args.args[0]["key"], "intent_digest")
        self.digest.build_and_maybe_push.assert_called_once()
        self.assertEqual(json.loads((self.state / "intent_sync.json").read_text())["last_promoted"], ["t1"])
        self.assertEqual(json.loads((self.state / "intent_digest.json").read_text()), json.loads(out))

    def test_ai_result_is_limited_to_known_ids_and_max(self):
        os.environ.update(SUPABASE)
        self.items.return_value = [mail(f"t{i}", subject="無関係") for i in range(5)]
        self.flat.generate_json.side_effect = None
        self.flat.generate_json.return_value = (
            {"themes": [{"id": "x", "label": "題", "keywords": []}],
             "promote_candidates": [{"triage_id": t, "reason": "r"} for t in ("捏造", "t0", "t1", "t2", "t3")]},
            types.SimpleNamespace(provider="fake"),
        )
        _, out, _ = self.run_main("--push")
        self.assertEqual(json.loads(out)["via"], "flat:fake")
        self.assertEqual([p["triage_id"] for p in json.loads(out)["promoted"]], ["t0", "t1", "t2"])
        self.assertEqual(len(self.updated()), mod.PROMOTE_MAX)

    def test_already_promoted_is_skipped(self):
        os.environ.update(SUPABASE)
        self.items.return_value = [mail(kind="mail", priority="high", payload={"intent_promoted_at": "x"})]
        self.run_main("--push", "--no-llm")
        self.assertEqual(self.updated(), [])


if __name__ == "__main__":
    unittest.main()
