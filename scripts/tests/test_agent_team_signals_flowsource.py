"""社員ビルダーへの転換（2026-12-06）: 状態シグナルの週次付け替えと、入口の「フローの正」。

架空の社員（990 番台）と一時フォルダだけを使う。最後の2件はリポの今の状態がそろっているかを見る。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent_flow_source_links as afs  # noqa: E402
import agent_scaffold as scaf  # noqa: E402
import jarvis_agent_team_status_sync as sync  # noqa: E402

FF = "https://flowforge.example.com/flows/flow_abc"


class FlowSourceBlockTest(unittest.TestCase):
    def test_flow_md_block_is_idempotent(self):
        block = afs.render_flow_block("990", has_flow_json=True, flowforge_url=FF)
        src = "# フロー — 見本係\n\n本文\n"
        once = afs.apply_flow_md(src, block)
        self.assertEqual(once, afs.apply_flow_md(once, block))
        self.assertTrue(once.startswith("# フロー — 見本係\n\n<!-- flow-source:begin"))
        self.assertIn("`/agent-team/990`", once)
        self.assertIn("[`flow.json`](./flow.json)", once)
        self.assertIn("移行期間の参考・読むだけ: [flow_abc](" + FF + ")", once)
        self.assertTrue(once.endswith("本文\n"))

    def test_block_is_replaced_not_duplicated(self):
        old = afs.apply_flow_md("# x\n", afs.render_flow_block("990", has_flow_json=False))
        new = afs.apply_flow_md(old, afs.render_flow_block("990", has_flow_json=True))
        self.assertEqual(new.count("flow-source:begin"), 1)
        self.assertNotIn("flow.json はまだ", new)

    def test_no_flow_json_wording(self):
        self.assertIn("flow.json はまだ（この flow.md の図が今の正）",
                      afs.render_flow_block("990", has_flow_json=False, kind="flow"))
        self.assertIn("flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）",
                      afs.render_flow_block("990", has_flow_json=False, kind="entry"))

    def test_dashboard_base_from_profile(self):
        b = afs.render_flow_block("990", has_flow_json=True, base="https://dash.example.com")
        self.assertIn("[Jarvis ダッシュボード /agent-team/990](https://dash.example.com/agent-team/990)", b)
        self.assertEqual(afs.dashboard_base({"dashboard": {"base_url": "https://d.example.com/"}}), "https://d.example.com")

    def test_entry_section_labels(self):
        src = (
            "# 見本係\n\n## AIオートメーション（作業フロー）\n\n"
            f"- **FlowForge 改訂版（本線）**: [a]({FF})\n"
            f"- **FlowForge 変更前（デモ・触らない）**: [b]({FF})\n"
            f"- **FlowForge（開く）**: [c]({FF})\n\n"
            "## 1. 役割\n\n- **FlowForge（本線）** は節の外なので残す\n"
        )
        block = afs.render_flow_block("990", has_flow_json=True, flowforge_url=FF, kind="entry")
        out = afs.apply_entry_md(src, block)
        self.assertEqual(out, afs.apply_entry_md(out, block))
        self.assertIn("**FlowForge 改訂版（移行期間の参考・読むだけ）**", out)
        self.assertIn("**FlowForge（移行期間の参考・読むだけ）**", out)
        self.assertIn("**FlowForge 変更前（デモ・触らない）**", out)
        self.assertIn("- **FlowForge（本線）** は節の外なので残す", out)
        self.assertLess(out.index("flow-source:begin"), out.index("FlowForge 改訂版"))

    def test_entry_without_section_adds_one_before_first_h2(self):
        out = afs.apply_entry_md("# 見本係\n\n前書き\n\n## 1. 役割\n", afs.render_flow_block("990", has_flow_json=True, kind="entry"))
        self.assertLess(out.index("前書き"), out.index(afs.SECTION))
        self.assertLess(out.index(afs.SECTION), out.index("## 1. 役割"))
        self.assertEqual(out.count(afs.SECTION), 1)

    def test_existing_flowforge_section_is_reused(self):
        src = "# 見本係\n\n## 作業フロー（FlowForge）\n\n表\n"
        out = afs.apply_entry_md(src, afs.render_flow_block("990", has_flow_json=True, kind="entry"))
        self.assertNotIn(afs.SECTION, out)
        self.assertLess(out.index("## 作業フロー（FlowForge）"), out.index("flow-source:begin"))

    def test_plan_on_temp_hub(self):
        with tempfile.TemporaryDirectory() as d:
            hub = Path(d)
            f = hub / "900_見本室" / "990_見本係"
            f.mkdir(parents=True)
            (f / "flow.md").write_text("# フロー\n", encoding="utf-8")
            (f / "CLAUDE.md").write_text("# 見本係\n\n## 1. 役割\n", encoding="utf-8")
            reg = {"agents": {"990": {"path": "900_見本室/990_見本係", "flowforge_url": FF}}}
            ch = afs.plan(reg, hub=hub, base="")
            self.assertEqual({p.name for p in ch}, {"flow.md", "CLAUDE.md"})
            for p, body in ch.items():
                p.write_text(body, encoding="utf-8")
            self.assertEqual(afs.plan(reg, hub=hub, base=""), {})


class ScaffoldFlowSourceTest(unittest.TestCase):
    def test_scaffold_has_same_block(self):
        with tempfile.TemporaryDirectory() as d:
            hub = Path(d)
            prof = {"chat": {"channels": {"report": "#r"}}, "paths": {"agent_hub": "hub"}}
            _, files = scaf.scaffold(agent_id="990", name="見本係", room="900_見本室", flow_path=None,
                                     profile=prof, hub=hub, write=False, today="2026-12-06")
            for name in ("flow.md", "CLAUDE.md", "README.md"):
                self.assertEqual(files[name].count("flow-source:begin"), 1, name)
            self.assertIn("flow.json はまだ", files["CLAUDE.md"])


class SignalMarkerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.hub = Path(self._tmp.name)
        self.folder = self.hub / "900_見本室" / "990_見本係"
        self.folder.mkdir(parents=True)
        (self.folder / "CLAUDE.md").write_text("x", encoding="utf-8")
        self._p = mock.patch.object(sync, "HUB", self.hub)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def test_every_status_has_a_marker(self):
        for st in ("候補", "設計中", "運用確認", "運用", "停止"):
            self.assertIn(st, sync.MARKER)
        self.assertEqual(sync.base_status("廃止（611へ統合）"), "停止")

    def test_rename_then_idempotent_and_keep_date(self):
        a = {"name": "見本係", "status": "候補", "note": "根拠の文"}
        fname, ch = sync.write_marker(self.folder, "990", a, "候補", False, today="2026-12-01")
        self.assertEqual((fname, ch), ("00_⚪候補.md", True))
        a["status"] = "停止（統合 2026-12-06）"
        fname, ch = sync.write_marker(self.folder, "990", a, "停止", False, today="2026-12-06")
        self.assertTrue(ch)
        names = sorted(p.name for p in self.folder.iterdir())
        self.assertEqual(names, ["00_⛔停止.md", "CLAUDE.md"])
        body = (self.folder / fname).read_text(encoding="utf-8")
        for s in ("停止（統合 2026-12-06）", "判断の根拠: 根拠の文", "/agent-team/990", "- 更新: 2026-12-06"):
            self.assertIn(s, body)
        # 次の週（変化なし）は書かず、更新日もそのまま
        _, ch = sync.write_marker(self.folder, "990", a, "停止", False, today="2026-12-13")
        self.assertFalse(ch)
        self.assertIn("- 更新: 2026-12-06", (self.folder / fname).read_text(encoding="utf-8"))

    def test_dry_run_writes_nothing(self):
        _, ch = sync.write_marker(self.folder, "990", {"name": "x"}, "設計中", True)
        self.assertTrue(ch)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["CLAUDE.md"])


class RepoStateTest(unittest.TestCase):
    """リポの今の状態: registry の全社員にシグナルの行き先がある（ずれ自体は週次で直るので、ここでは止めない）。"""

    def test_every_agent_gets_a_signal(self):
        reg = sync.load_registry()
        res = sync.sync_signals(reg, True)
        self.assertEqual(sum(v for k, v in res.items() if k != "changed"), len(reg["agents"]),
                         json.dumps(res, ensure_ascii=False))
        self.assertNotIn("—", res)


class DashboardUrlTest(unittest.TestCase):
    """週次の GHA（profile.yaml の無い CI）でも、Mac と同じダッシュボードの URL でリンクを作る。"""

    REPO = Path(__file__).resolve().parents[2]

    def test_repo_value_is_committed_not_ignored(self):
        import subprocess
        p = self.REPO / "config" / "profile.repo.yaml"
        self.assertTrue(p.is_file())
        r = subprocess.run(["git", "-C", str(self.REPO), "check-ignore", "-q", str(p)], check=False)
        self.assertNotEqual(r.returncode, 0, "profile.repo.yaml が .gitignore で外れている")

    def test_ci_and_mac_use_the_same_url(self):
        import agent_profile
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "config").mkdir()
            for name in ("profile.example.yaml", "profile.repo.yaml"):
                (root / "config" / name).write_text(
                    (self.REPO / "config" / name).read_text(encoding="utf-8"), encoding="utf-8")
            ci = agent_profile.load(repo=root)  # CI: profile.yaml が無い
            (root / "config" / "profile.yaml").write_text(
                "dashboard:\n  base_url: https://other.example.com\n", encoding="utf-8")
            mac_shared = agent_profile.load(repo=root)  # Mac でもリンク作りは共有の値だけ
        want = "https://jarvis-dashboard-amber.vercel.app"
        self.assertEqual(afs.dashboard_base(ci), want)
        self.assertEqual(afs.dashboard_base(mac_shared), want)
        self.assertEqual(afs.dashboard_base(), want)
        self.assertEqual(sync.DASHBOARD_BASE, want)
        self.assertIn(f"]({want}/agent-team/311)", sync.dashboard_ref("311"))

    def test_example_stays_blank(self):
        import yaml
        ex = yaml.safe_load((self.REPO / "config" / "profile.example.yaml").read_text(encoding="utf-8"))
        self.assertEqual(ex["dashboard"]["base_url"], "")

    def test_repo_files_link_to_dashboard(self):
        f = self.REPO / "docs" / "AIエージェントチーム" / "300_品質・タスク運用管理室" / "311_送信前品質係"
        for name in ("flow.md", "CLAUDE.md", "README.md", "00_🟡運用確認.md"):
            self.assertIn("https://jarvis-dashboard-amber.vercel.app/agent-team/311", (f / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
