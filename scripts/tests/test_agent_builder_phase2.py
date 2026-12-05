"""社員ビルダー第2弾（2026-12-06）: 直書きの検査・profile・根拠つきの主体・flow.md 変換・判断ログ・ひな形。

架空の社員（990 番台）と一時フォルダだけを使う。Supabase・FlowForge・Slack には触れない。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent_builder_prompt as abp  # noqa: E402
import agent_decisions_sync as ads  # noqa: E402
import agent_flow_from_flowforge as conv  # noqa: E402
import agent_flow_from_flowmd as fmd  # noqa: E402
import agent_profile  # noqa: E402
import agent_scaffold as scaf  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
DASH = REPO / "apps" / "jarvis-dashboard"

# 個人のメールアドレス（見本・サービスの窓口は除く）・絶対パス・Drive の個人フォルダ名
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+(?:@|%40)([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
OK_DOMAINS = ("example.com", "example.org", "example.jp", "users.noreply.github.com", "anthropic.com")
ABS_PATH_RE = re.compile(r"/Users/[A-Za-z0-9._-]+|/home/[a-z][a-z0-9_-]+/|C:\\\\Users\\\\|GoogleDrive-[^/\"\s]*@")


def scanned_files() -> list[Path]:
    """agent-team 配下（画面・写し）と社員ビルダーのスクリプト・見本・社員の flow.json。"""
    out: list[Path] = []
    for d in (DASH / "app" / "agent-team", DASH / "components" / "agent-team", DASH / "data" / "agentFlows"):
        out += [p for p in d.rglob("*") if p.is_file()]
    out += [DASH / "data" / "agentTeam.json", DASH / "lib" / "agentTeam.ts", DASH / "lib" / "agentFlow.ts",
            DASH / "lib" / "agentFlowData.ts"]
    dec = DASH / "data" / "agentDecisions.json"
    if dec.is_file():
        out.append(dec)
    for name in ("agent_builder_prompt.py", "agent_flow_from_flowforge.py", "agent_flow_from_flowmd.py",
                 "agent_profile.py", "agent_scaffold.py", "agent_decisions_sync.py", "agent_flow_source_links.py",
                 "jarvis_agent_team_status_sync.py", "jarvis_agent_team_drive_sync.py",
                 "jarvis_flowforge_share_fetch.py"):
        out.append(REPO / "scripts" / name)
    out.append(REPO / "config" / "profile.example.yaml")
    out += list((REPO / "docs" / "AIエージェントチーム" / "社員ビルダー").glob("*.md"))
    out += list((REPO / "docs" / "AIエージェントチーム").glob("*/*/flow.json"))
    return [p for p in out if p.is_file()]


class NoPersonalValuesTest(unittest.TestCase):
    def test_no_personal_email_or_absolute_path(self):
        bad: list[str] = []
        for p in scanned_files():
            text = p.read_text(encoding="utf-8", errors="replace")
            for m in EMAIL_RE.finditer(text):
                dom = m.group(1).lower()
                if dom.endswith(OK_DOMAINS) or dom.endswith((".test", ".invalid", ".local")):
                    continue
                bad.append(f"{p.relative_to(REPO)}: メール {m.group(0)[:3]}…@{dom}")
            for m in ABS_PATH_RE.finditer(text):
                bad.append(f"{p.relative_to(REPO)}: 絶対パス {m.group(0)[:20]}")
        self.assertEqual(bad[:10], [], "個人の値が直書きされています（profile.yaml へ）")

    def test_scan_covers_files(self):
        self.assertGreater(len(scanned_files()), 20)


class ProfileTest(unittest.TestCase):
    def test_repo_base_from_github_env_when_empty(self):
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "someone/somerepo"}):
            data = agent_profile.fill_repo_defaults({"repo": {"web_base": "", "raw_base": ""}})
        self.assertEqual(data["repo"]["web_base"], "https://github.com/someone/somerepo/blob/main")
        self.assertEqual(data["repo"]["raw_base"], "https://raw.githubusercontent.com/someone/somerepo/main")

    def test_explicit_repo_base_wins(self):
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "someone/somerepo"}):
            data = agent_profile.fill_repo_defaults({"repo": {"web_base": "https://x.test/b", "raw_base": "https://x.test/r"}})
        self.assertEqual(data["repo"]["web_base"], "https://x.test/b")

    def test_local_overlays_example_and_blank_does_not_erase(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "config").mkdir()
            (root / "config" / "profile.example.yaml").write_text(
                "chat:\n  channels:\n    report: '#report'\npaths:\n  agent_hub_drive: ''\n", encoding="utf-8")
            (root / "config" / "profile.yaml").write_text(
                "paths:\n  agent_hub_drive: ~/drive/hub\nchat:\n  channels:\n    report: ''\n", encoding="utf-8")
            shared = agent_profile.load(repo=root)
            local = agent_profile.load(repo=root, local=True)
        self.assertEqual(agent_profile.get(shared, "paths.agent_hub_drive"), "")
        self.assertTrue(str(agent_profile.expand_path(agent_profile.get(local, "paths.agent_hub_drive"))).endswith("drive/hub"))
        self.assertEqual(agent_profile.get(local, "chat.channels.report"), "#report")

    def test_example_has_no_personal_drive_or_email(self):
        data = agent_profile.load()
        self.assertEqual(agent_profile.get(data, "paths.agent_hub_drive"), "")
        self.assertEqual(agent_profile.get(data, "flowforge.login_hint"), "")

    def test_dashboard_json_has_no_login_email(self):
        data = json.loads((DASH / "data" / "agentTeam.json").read_text(encoding="utf-8"))
        self.assertNotIn("flowforge_login_email", data)


class FillActorsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name) / "990_見本係"
        (self.dir / "scripts").mkdir(parents=True)
        (self.dir / "scripts" / "sample_plain_990.py").write_text("import json\nprint(1)\n", encoding="utf-8")
        (self.dir / "scripts" / "sample_ai_990.py").write_text("import os\nimport anthropic\n", encoding="utf-8")
        (self.dir / "flow.md").write_text(
            "# 見本\n\n7 プログラム:結果をチャンネルへ投稿 → 8 人間:候補ごとに起票か見送り\n"
            "| 3 | 人が確かめる 下書きの最終確認をする | 人 |\n", encoding="utf-8")
        (self.dir / "CLAUDE.md").write_text("# 見本係\n\n- 集計は `sample_plain_990.py`\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _node(self, nid, title, kind="tool/cli", executor="未記入", process="未記入"):
        return {"id": nid, "title": title, "actor": "未確認", "source_kind": kind, "executor": executor,
                "process": process, "evidence": "FlowForge の node から機械変換"}

    def test_fills_only_with_evidence(self):
        data = {"nodes": [
            self._node("n1", "7 プログラム｜結果をチャンネルへ投稿"),
            self._node("n2", "8 人間｜候補ごとに起票か見送り", kind="human/human"),
            self._node("n3", "集計する", executor="sample_plain_990.py"),
            self._node("n4", "要約する", executor="sample_ai_990.py"),
            self._node("n5", "下書きの最終確認", kind="human/human"),
            self._node("n6", "まったく別の何か"),
        ], "unconfirmed": [{"id": "FF1", "item": ""}]}
        counts = conv.fill_actors_from_docs(data, self.dir)
        actors = [n["actor"] for n in data["nodes"]]
        self.assertEqual(actors, ["プログラム", "人", "プログラム", "AI", "人", "未確認"])
        self.assertIn("flow.md l.3", data["nodes"][0]["evidence"])
        self.assertIn("sample_ai_990.py l.2", data["nodes"][3]["evidence"])
        self.assertIs(data["nodes"][2]["runtime_ai"], False)
        self.assertNotIn("主体の根拠", data["nodes"][5]["evidence"])
        self.assertEqual(counts["未確認"], 1)
        self.assertIn("根拠がある工程だけ", data["unconfirmed"][0]["item"])

    def test_does_not_overwrite_known_actor(self):
        node = self._node("n1", "7 プログラム｜結果をチャンネルへ投稿")
        node["actor"] = "人"
        conv.fill_actors_from_docs({"nodes": [node]}, self.dir)
        self.assertEqual(node["actor"], "人")


MERMAID_MD = """# フロー — 見本係

```mermaid
flowchart TD
  subgraph IN["入口"]
    N01["01 プログラム｜メールを取り込む"]
    N02["02 人間｜スターを付ける"]
  end
  N03["03 AI＋人間｜週次で決める"]
  N04{"急ぎ？"}
  N01 --> N02 --> N04
  N04 -->|急ぎ| N03
  N04 -.->|今回の取り直し| N01
  N03 -.->|次回開始時だけ| N01
  N03 --> R["#report"]
```
"""


class FlowMdTest(unittest.TestCase):
    def test_convert_mermaid(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            data = fmd.convert_flowmd(MERMAID_MD, agent_id="990", agent_dir=d, name="見本係", generated_at="2026-12-06T00:00:00+09:00")
        abp.validate_flow_schema(data)
        self.assertEqual(data["state"], "draft")
        titles = [n["title"] for n in data["nodes"]]
        self.assertEqual(titles[:3], ["メールを取り込む", "スターを付ける", "週次で決める"])
        actors = {n["title"]: n["actor"] for n in data["nodes"]}
        self.assertEqual(actors["メールを取り込む"], "プログラム")
        self.assertEqual(actors["スターを付ける"], "人")
        self.assertEqual(actors["週次で決める"], "未確認")  # 混ざりは決めない
        self.assertIn("flow.md l.", data["nodes"][0]["evidence"])
        kinds = {(e["from"], e["to"], e["kind"]) for e in data["edges"]}
        self.assertIn(("n04", "n03", "branch"), kinds)
        self.assertIn(("n04", "n01", "retry"), kinds)
        self.assertIn(("n03", "n01", "next_run"), kinds)
        self.assertEqual({l["id"] for l in data["lanes"]}, {"main", "IN"})

    def test_no_mermaid_stops(self):
        with self.assertRaises(fmd.FlowMdError):
            fmd.extract_mermaid("# 文章だけ\n\n1. 取る\n2. 送る\n")


class DecisionsTest(unittest.TestCase):
    ROWS = [
        {"id": 1, "action": "rule_accept", "employee": "990", "surface": "rule_review", "decided_at": "2026-12-01T00:00:00Z",
         "payload": {"rule_id": "R1", "rule_line": "見本の基準1"}},
        {"id": 2, "action": "rule_accept", "employee": None, "surface": "rule_review", "decided_at": "2026-12-02T00:00:00Z",
         "payload": {"employee": "990", "rule_id": "R2", "rule_line": "見本の基準2"}},
        {"id": 3, "action": "rule_revert", "employee": "990", "surface": "rule_review", "payload": {"rule_id": "R2"}},
        {"id": 4, "action": "rule_accept", "employee": "991", "surface": "slack_feedback", "decided_at": "2026-12-03", "payload": {}},
    ]

    def test_adopted_excludes_reverted(self):
        got = ads.adopted_by_agent(self.ROWS)
        self.assertEqual([x["decision_id"] for x in got["990"]], [1])
        self.assertEqual(got["990"][0]["text"], "見本の基準1")
        self.assertEqual([x["decision_id"] for x in got["991"]], [4])

    def test_public_copy_has_no_text(self):
        copy = ads.public_copy("ok", ads.adopted_by_agent(self.ROWS))
        self.assertNotIn("見本の基準1", json.dumps(copy, ensure_ascii=False))
        self.assertEqual(copy["by_agent"]["990"][0]["decision_id"], 1)

    def test_missing_env_is_read_failed_not_empty(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ads.ReadFailed):
                ads.fetch_rows({"db": {"url_env": "X_URL_990", "key_env": "X_KEY_990"}})

    def _lines(self, payload: dict | None, aid: str = "990", own: bool = True) -> str:
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "agentDecisions.json"
            if payload is not None:
                p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return "\n".join(abp.decision_lines(aid, own=own, path=p))

    def test_prompt_states_are_distinct(self):
        self.assertIn("未取得", self._lines(None))
        self.assertIn("読取失敗", self._lines({"status": "read_failed", "reason": "HTTP 401", "read_at": "2026-12-06T07:00"}))
        ok = {"status": "ok", "read_at": "2026-12-06T07:00", "by_agent": {"990": [{"decision_id": 1, "decided_at": "2026-12-01", "surface": "rule_review"}]}}
        self.assertIn("1 件", self._lines(ok))
        self.assertIn("#1", self._lines(ok))
        zero = self._lines(ok, aid="992")
        self.assertIn("0 件", zero)
        self.assertNotIn("未取得", zero)
        self.assertIn("未取得", self._lines(ok, own=False))  # 配布用は自分の判断ログを出さない
        stale = dict(ok, last_attempt={"status": "read_failed", "read_at": "2026-12-06T08:00"})
        self.assertIn("読取は失敗", self._lines(stale))


class ScaffoldTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.hub = Path(self._tmp.name) / "hub"
        self.hub.mkdir()
        self.flow = Path(self._tmp.name) / "flow.json"
        self.flow.write_text(json.dumps({
            "title": "見本", "state": "confirmed",
            "nodes": [{"id": "n01", "number": 1, "title": "取る", "actor": "プログラム"},
                      {"id": "n02", "number": 2, "title": "見る", "actor": "人"}],
            "edges": [{"from": "n01", "to": "n02", "kind": "normal"}],
        }, ensure_ascii=False), encoding="utf-8")
        self.profile = {"chat": {"kind": "Slack", "channels": {"report": "#r-990", "consult": "#c-990", "ops": "#o-990"}},
                        "paths": {"agent_hub": "hub"}, "secrets": {"env_file": ".env"}}

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, write: bool, aid: str = "990"):
        return scaf.scaffold(agent_id=aid, name="見本係", room="900_見本室", flow_path=self.flow,
                             profile=self.profile, hub=self.hub, write=write, today="2026-12-06")

    def test_dry_run_writes_nothing(self):
        folder, files = self._run(write=False)
        self.assertFalse(folder.exists())
        for f in ("AGENTS.md", "CLAUDE.md", "TASK.md", "PROGRESS.md", "README.md", "flow.md", "flow.json",
                  "config/README.md", "input/README.md", "output/README.md", "scripts/README.md", "tests/README.md"):
            self.assertIn(f, files)

    def test_write_creates_and_uses_profile(self):
        folder, _ = self._run(write=True)
        self.assertTrue((folder / "tests" / "README.md").is_file())
        self.assertIn("#r-990", (folder / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("```mermaid", (folder / "flow.md").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((folder / "flow.json").read_text(encoding="utf-8"))["state"], "draft")

    def test_existing_folder_is_untouched(self):
        folder, _ = self._run(write=True)
        (folder / "CLAUDE.md").write_text("本人が書いた", encoding="utf-8")
        with self.assertRaises(scaf.ScaffoldError):
            self._run(write=True)
        self.assertEqual((folder / "CLAUDE.md").read_text(encoding="utf-8"), "本人が書いた")

    def test_registry_id_stops(self):
        (self.hub / "agents_registry.yaml").write_text("agents:\n  '991':\n    name: x\n", encoding="utf-8")
        with self.assertRaises(scaf.ScaffoldError):
            self._run(write=False, aid="991")

    def test_new_prompt_points_to_scaffold(self):
        flow = abp.normalize_flow(json.loads(self.flow.read_text(encoding="utf-8")), agent_id="990", flow_rel="x/flow.json")
        text = abp.build_prompt(flow, {"name": "見本係"}, mode="new", profile=None)
        self.assertIn("agent_scaffold.py", text)
        diff = abp.build_prompt(flow, {"name": "見本係"}, mode="diff", profile=None)
        self.assertNotIn("agent_scaffold.py", diff)


if __name__ == "__main__":
    unittest.main()
