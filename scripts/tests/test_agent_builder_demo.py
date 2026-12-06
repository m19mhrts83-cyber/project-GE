"""社員ビルダーのデモ（見本データだけ・2026-12-06）の確かめ。

- デモのデータ（apps/jarvis-dashboard/demo/data/）が見本チームから作り直した物と一致する
- 本物の社員の名前・本人の呼び名・いけともさんの原文の型・リポの URL が混ざっていない
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
DEMO = REPO / "apps" / "jarvis-dashboard" / "demo" / "data"
REAL_REG = REPO / "docs" / "AIエージェントチーム" / "agents_registry.yaml"


class DemoDataTest(unittest.TestCase):
    def test_in_sync_with_sample_team(self) -> None:
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "agent_builder_demo.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def _all_text(self) -> str:
        return "\n".join(p.read_text(encoding="utf-8") for p in sorted(DEMO.rglob("*")) if p.is_file())

    def test_no_real_agents_or_owner(self) -> None:
        text = self._all_text()
        reg = yaml.safe_load(REAL_REG.read_text(encoding="utf-8")) or {}
        names = [str(a.get("name")) for a in (reg.get("agents") or {}).values() if a.get("name")]
        names += [str((reg.get("team_lead") or {}).get("name") or "")]
        names += [str((d.get("lead") or {}).get("name") or "") for d in (reg.get("departments") or {}).values()]
        names += [str(d.get("name") or "") for d in (reg.get("departments") or {}).values()]
        hits = sorted({n for n in names if n and n != "隊長これから" and n in text})
        self.assertEqual(hits, [], f"本物の名前がデモに入っています: {hits}")
        for word in ("松野", "大佐", "チャッピー", "github.com/", "@gmail", "supabase.co", "vercel.app"):
            self.assertNotIn(word, text, word)

    def test_no_iketomo_template(self) -> None:
        for p in (DEMO / "flows").glob("*.json"):
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("prompts"):
                self.assertIsNone(d["prompts"].get("iketomo"), p.name)
                self.assertNotIn("own_iketomo", d["prompts"].get("summaries") or {}, p.name)
            self.assertEqual(d["links"], {}, p.name)


if __name__ == "__main__":
    unittest.main()
