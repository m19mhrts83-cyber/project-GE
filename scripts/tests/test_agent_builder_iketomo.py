"""いけともさんの原文の型への差し込み（2026-12-06）。

原文は公開リポに置かない。ここでは「差し込む値が写しに入る」「配布用は自作のまま」
「公開の写し・スクリプトに原文が入っていない（手元に非公開の型がある時だけ照合）」を確かめる。
Supabase には触れない。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent_builder_prompt as abp  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
DASH = REPO / "apps" / "jarvis-dashboard"
PRIVATE_TPL = REPO / "config" / "iketomo_prompt_templates.private.json"


def _payload(aid: str = "311") -> dict:
    return json.loads((DASH / "data" / "agentFlows" / f"{aid}.json").read_text(encoding="utf-8"))


class IketomoPartsTest(unittest.TestCase):
    def test_parts_in_export(self) -> None:
        p = _payload()
        parts = p["prompts"]["iketomo"]
        flow = p["flow"]
        self.assertEqual([n["number"] for n in parts["nodes"]], [n["number"] for n in flow["nodes"]])
        for k in ("flow_title", "purpose", "trigger_title", "trigger_kind", "trigger_place", "report_title", "report_to"):
            self.assertTrue(parts["vars"][k], k)
        self.assertIn(flow["agent_id"], parts["vars"]["flow_title"])
        self.assertTrue(parts["house"].startswith(abp.IKETOMO_HOUSE_HEADING))
        self.assertIn(flow["flow_json_path"], parts["house"])
        self.assertIn("review_log", parts["house"])
        self.assertIn("欄A", parts["house"])
        self.assertNotIn("{{", parts["house"])  # 自分用は profile の値で埋まっている
        self.assertEqual(parts["source_line"], abp.IKETOMO_SOURCE_LINE)
        self.assertIn("own_iketomo", p["prompts"]["summaries"])

    def test_share_stays_own_wording(self) -> None:
        p = _payload()
        self.assertTrue(p["prompts"]["share"].startswith("# AI 社員づくりの伴走のお願い"))

    def test_every_node_has_status_line(self) -> None:
        for n in _payload()["prompts"]["iketomo"]["nodes"]:
            self.assertTrue(n["lines"][0].startswith("・実行者・道具："))
            self.assertTrue(n["lines"][-1].startswith("・【"))

    @unittest.skipUnless(PRIVATE_TPL.exists(), "非公開の型が手元に無い（CI）")
    def test_public_files_do_not_contain_template(self) -> None:
        tpl = json.loads(PRIVATE_TPL.read_text(encoding="utf-8"))
        # 原文の中で、この家の文に出てこない長めの行（40字以上）を目印にする
        marks = [l.strip() for l in (tpl["head"] + "\n" + tpl["tail"]).splitlines() if len(l.strip()) >= 40]
        self.assertGreater(len(marks), 20)
        # 公開リポに入る全ファイル（Git に載る物と、まだ載せていない新しい物。gitignore の *.private.* は除く）
        import subprocess

        listed = subprocess.run(
            ["git", "-c", "core.quotepath=off", "ls-files", "-co", "--exclude-standard"],
            cwd=REPO, capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        for rel in listed:
            f = REPO / rel
            if f.suffix.lower() not in (".md", ".json", ".ts", ".tsx", ".py", ".txt", ".html", ".yaml", ".yml") or not f.is_file():
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            hit = sum(1 for m in marks if m in text)
            # 1行だけ同じは前置きの一文が偶然重なる程度（114 などの貼付メモ）。3行以上は原文の写し
            self.assertLess(hit, 3, f"{rel} に原文の行が {hit} 本")


if __name__ == "__main__":
    unittest.main()
