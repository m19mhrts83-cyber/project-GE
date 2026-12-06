"""社員ビルダーを渡す入れ物（agent_builder_starter.py）と最初の設定（agent_builder_setup.py）の確かめ（2026-12-06）。

空のフォルダに入れ物を作り、手順書どおりに設定して、社員の置き場と画面のデータができることを見る（npm は動かさない）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
PY = sys.executable


def run(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([PY, *args], cwd=cwd, capture_output=True, text=True)


class StarterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.kit = Path(self.tmp.name) / "kit"
        r = run(str(REPO / "scripts" / "agent_builder_starter.py"), "--out", str(self.kit), cwd=REPO)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_kit_has_only_builder_and_no_owner_name(self) -> None:
        files = [p for p in self.kit.rglob("*") if p.is_file()]
        self.assertTrue((self.kit / "docs" / "社員ビルダー_はじめかた.md").is_file())
        self.assertTrue((self.kit / "apps" / "agent-builder" / "package.json").is_file())
        self.assertFalse((self.kit / "apps" / "agent-builder" / "data").exists(), "本物の data/ を写さない")
        for p in files:
            if p.suffix in (".png", ".ico"):
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            for w in ("松野", "jarvis-dashboard-amber", "supabase.co", "@gmail"):
                self.assertNotIn(w, text, f"{p.relative_to(self.kit)} に {w}")
        team = json.loads((self.kit / "apps/agent-builder/demo/data/team.json").read_text(encoding="utf-8"))
        self.assertTrue(team["sample"])
        self.assertEqual(len(team["agents"]), 8)

    def test_kit_reads_six_stages(self) -> None:
        # 段階（6つ）と工程ごとの実装（6つ）の正の表が入れ物にも入り、入れ物の中の Python から読める（2026-12-06）
        self.assertTrue((self.kit / "apps/agent-builder/config/agent_stages.json").is_file())
        self.assertTrue((self.kit / "apps/agent-builder/lib/agentStages.ts").is_file())
        code = "import sys; sys.path.insert(0, 'scripts'); import agent_stages as s; print(','.join(s.STAGE_KEYS) + '|' + ','.join(s.IMPL_KINDS))"
        r = run("-c", code, cwd=self.kit)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "候補,設計中,製作中,運用確認,運用,停止|未着手,器だけ,試運転,稼働,手動,未確認")
        team = json.loads((self.kit / "apps/agent-builder/demo/data/team.json").read_text(encoding="utf-8"))
        self.assertIn("製作中", {a["status"] for a in team["agents"]})

    def test_refuses_non_empty_out(self) -> None:
        r = run(str(REPO / "scripts" / "agent_builder_starter.py"), "--out", str(self.kit), cwd=REPO)
        self.assertNotEqual(r.returncode, 0)

    def test_setup_sample(self) -> None:
        r = run("scripts/agent_builder_setup.py", "--owner", "オーナー", cwd=self.kit)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prof = yaml.safe_load((self.kit / "config/profile.yaml").read_text(encoding="utf-8"))
        self.assertEqual(prof["owner"]["display_name"], "オーナー")
        team = json.loads((self.kit / "apps/agent-builder/demo/data/team.json").read_text(encoding="utf-8"))
        self.assertTrue(team["sample"])

    def test_setup_empty_with_first_agent(self) -> None:
        r = run("scripts/agent_builder_setup.py", "--owner", "山田", "--start", "empty", "--first-agent", "111",
                "--first-name", "問い合わせ仕分け係", "--first-room", "100_問い合わせ受付室", cwd=self.kit)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        hub = self.kit / "docs" / "AIエージェントチーム"
        self.assertTrue((hub / "100_問い合わせ受付室/111_問い合わせ仕分け係/CLAUDE.md").is_file())
        self.assertTrue((hub / "_見本チーム/100_問い合わせ受付室/121_問い合わせ仕分け係/flow.json").is_file(), "見本は消さずに移す")
        reg = yaml.safe_load((hub / "agents_registry.yaml").read_text(encoding="utf-8"))
        self.assertEqual(list(reg["agents"]), ["111"])
        self.assertEqual(reg["agents"]["111"]["status"], "設計中")
        self.assertNotIn("sample", reg)
        team = json.loads((self.kit / "apps/agent-builder/demo/data/team.json").read_text(encoding="utf-8"))
        self.assertFalse(team["sample"])
        self.assertEqual(team["owner"], "山田")
        # 同じ番号はもう一度作らない
        r2 = run("scripts/agent_builder_setup.py", "--owner", "山田", "--start", "empty", "--first-agent", "111",
                 "--first-name", "別の係", "--first-room", "100_問い合わせ受付室", cwd=self.kit)
        self.assertNotEqual(r2.returncode, 0)
        # 2回目の設定（呼び名だけ変える）でも、今の社員を消さない・見本に戻さない
        r3 = run("scripts/agent_builder_setup.py", "--owner", "山田花子", cwd=self.kit)
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        reg = yaml.safe_load((hub / "agents_registry.yaml").read_text(encoding="utf-8"))
        self.assertEqual(list(reg["agents"]), ["111"])
        self.assertNotIn("sample", reg)
        self.assertEqual(reg["owner"]["display_name"], "山田花子")

    def test_setup_refuses_in_source_repo(self) -> None:
        r = run("scripts/agent_builder_setup.py", "--owner", "x", "--dry-run", cwd=REPO)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("配る元", r.stderr)


if __name__ == "__main__":
    unittest.main()
