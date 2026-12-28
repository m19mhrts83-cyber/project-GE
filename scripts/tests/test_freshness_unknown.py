"""Q08: 取得不能は正常・認証切れと断定せず、他の監視を継続。"""
import sys
import unittest
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_freshness_watch as fw


class UnknownTests(unittest.TestCase):
    def test_config_variable_is_resolved_and_missing_name_is_reported(self):
        with mock.patch.object(fw, "personal_value", return_value="test-account"):
            self.assertEqual(fw.resolve_config_variables({"mirror": "${FRESHNESS_GUIDE_DRIVE_ACCOUNT}"}),
                             {"mirror": "test-account"})
        with mock.patch.object(fw, "personal_value", return_value=""):
            with self.assertRaisesRegex(ValueError, "FRESHNESS_GUIDE_DRIVE_ACCOUNT"):
                fw.resolve_config_variables("${FRESHNESS_GUIDE_DRIVE_ACCOUNT}")

    def test_mirror_state_persists_without_age_limit(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, state = Path(d) / "config.yaml", Path(d) / "state.json"
            cfg.write_text("products: []")
            row = dict(id="m", label="Mirror", last=None, age_h=None, stale=False, status="ok", why="正本を案内", kind="guide_pointer")
            with mock.patch.object(fw, "CONFIG", cfg), mock.patch.object(fw, "STATE", state), mock.patch.object(fw, "evaluate", return_value=[row]), mock.patch.object(sys, "argv", ["watch"]), mock.patch.dict(fw.os.environ, {"JARVIS_FRESHNESS_WATCH_DISABLE": "0"}):
                self.assertEqual(fw.main(), 0)
            saved = json.loads(state.read_text())
            self.assertEqual(saved["rows"][0]["status"], "ok")
            self.assertIsNone(saved["rows"][0]["max_age_h"])

    def test_guide_pointer_checks_pointer_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            source, guide = Path(d) / "source.md", Path(d) / "guide.md"
            source.write_text("正本の本文", encoding="utf-8")
            guide.write_text("案内だけ。場所なし", encoding="utf-8")
            cfg = {"products": [{"id": "g", "kind": "guide_pointer", "source": str(source), "mirror": str(guide), "points_to": "repo/docs/チーム/CLAUDE.md"}]}
            def status():
                return fw.evaluate(cfg, datetime.now(timezone.utc))[0]["status"]
            self.assertEqual(status(), "stale")
            # 全文一致でなくても、正本の場所を指していれば ok（濁点が分解された表記でも同じ）
            guide.write_text(unicodedata.normalize("NFD", "正本: `/x/repo/docs/チーム/CLAUDE.md`"), encoding="utf-8")
            self.assertEqual(status(), "ok")
            guide.unlink()
            self.assertEqual(status(), "unknown")

    def test_repo_drive_entry_points_to_source(self):
        """Drive へ写す案内の元が、設定した正本の場所を指している。"""
        cfg = fw.yaml.safe_load(fw.CONFIG.read_text(encoding="utf-8"))
        p = next(x for x in cfg["products"] if x["id"] == "drive_team_rules")
        entry = fw.REPO / "docs/AIエージェントチーム/_drive/CLAUDE.md"
        row = fw.evaluate({"products": [{**p, "mirror": str(entry)}]}, datetime.now(timezone.utc))[0]
        self.assertEqual(row["status"], "ok")

    def test_timeout_does_not_stop_other_products_or_leak_exception(self):
        now = datetime.now(timezone.utc)
        cfg = {"products": [dict(id=x, label=x, max_age_h=24, owner="315", action="確認") for x in ("a", "b")]}
        def getter(p):
            if p["id"] == "a":
                raise subprocess.TimeoutExpired("SECRET_SENTINEL", 1)
            return now, ""
        rows = fw.evaluate(cfg, now, getter)
        self.assertEqual([r["status"] for r in rows], ["unknown", "ok"])
        message = fw.build_message([rows[0]], [])
        self.assertIn("未確認", message)
        self.assertNotIn("SECRET_SENTINEL", message)

    def test_missing_timestamp_is_unknown(self):
        rows = fw.evaluate({"products": [{"id": "x", "max_age_h": 24}]}, datetime.now(timezone.utc), lambda _: (None, "成功履歴なし"))
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertTrue(rows[0]["stale"])
