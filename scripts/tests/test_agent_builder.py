"""社員ビルダー第1弾（2026-12-06）: flow.json の読み込み・プロンプト生成・既存社員の上書きガード・FlowForge 移し。

架空の社員（990 番台）と一時フォルダだけを使う。FlowForge・Slack には触れない。
613・311 の実ファイルは読むだけ（形が契約どおりかの確認）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent_builder_prompt as abp  # noqa: E402
import agent_flow_from_flowforge as conv  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def sample_flow() -> dict:
    return {
        "flow_id": "990-sample",
        "title": "見本の係（990）作業フロー",
        "version": "見本",
        "reference_date": "2026-12-06",
        "purpose": "見本の目的",
        "decided": [{"id": "K1", "decision": "見本の決定"}],
        "unconfirmed": [{"id": "U1", "item": "見本の未確認"}],
        "lanes": [{"id": "a", "title": "取込"}, {"id": "b", "title": "報告"}],
        "nodes": [
            {"id": "n01", "number": 1, "lane": "a", "title": "起動", "actor": "プログラム",
             "executor": "GHA", "trigger": "毎朝", "implementation": "実装済", "success": "ログが残る"},
            {"id": "n02", "number": 2, "lane": "a", "title": "判断", "actor": "人",
             "implementation": "手動"},
            {"id": "n03", "number": 3, "lane": "b", "title": "報告", "actor": "プログラム",
             "implementation": "未実装(提案)", "report": "{{chat.channels.report}} に1行"},
        ],
        "edges": [
            {"from": "n01", "to": "n02", "condition": "取れた", "kind": "normal"},
            {"from": "n02", "to": "n03", "condition": "よい", "kind": "branch"},
            {"from": "n02", "to": "n01", "condition": "取り直し", "kind": "retry"},
            {"from": "n03", "to": "n01", "condition": "採用した基準", "kind": "next_run"},
        ],
    }


class FakeHub:
    def __init__(self, tmp: Path):
        self.hub = tmp / "hub"
        self.hub.mkdir()
        self.registry = {"agents": {}}

    def add(self, aid: str, name: str, status: str = "設計中", flow: dict | None = None, folder: bool = True) -> None:
        path = f"900_見本室/{aid}_{name}"
        self.registry["agents"][aid] = {"name": name, "path": path, "status": status}
        if folder:
            d = self.hub / path
            d.mkdir(parents=True)
            if flow is not None:
                (d / "flow.json").write_text(json.dumps(flow, ensure_ascii=False), encoding="utf-8")


class LoadFlowTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fake = FakeHub(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_flow_json_returns_none(self):
        self.fake.add("991", "工程なし係")
        self.assertIsNone(abp.load_flow("991", self.fake.registry, self.fake.hub))

    def test_normalizes_words_and_counts(self):
        self.fake.add("990", "見本係", flow=sample_flow())
        flow = abp.load_flow("990", self.fake.registry, self.fake.hub)
        self.assertEqual([n["implementation"] for n in flow["nodes"]], ["稼働", "手動", "未着手"])  # 6つ（2026-12-06）。古い書き方も寄せて読む
        self.assertEqual(flow["counts"]["by_kind"], {"normal": 1, "branch": 1, "retry": 1, "next_run": 1})
        self.assertEqual(flow["nodes"][1]["input"], abp.UNFILLED)  # 空欄は埋めない
        self.assertEqual(flow["state"], "draft")  # 確認の印が無ければ下書き
        retry = [e for e in flow["edges"] if e["kind"] == "retry"][0]
        self.assertEqual(retry["max_retry"], 2)  # 無条件の繰り返しにしない

    def test_broken_edge_stops(self):
        bad = sample_flow()
        bad["edges"].append({"from": "n03", "to": "n99", "kind": "normal"})
        self.fake.add("990", "見本係", flow=bad)
        with self.assertRaises(abp.FlowError):
            abp.load_flow("990", self.fake.registry, self.fake.hub)

    def test_duplicate_number_stops(self):
        bad = sample_flow()
        bad["nodes"][2]["number"] = 1
        self.fake.add("990", "見本係", flow=bad)
        with self.assertRaises(abp.FlowError):
            abp.load_flow("990", self.fake.registry, self.fake.hub)

    def test_invalid_json_stops(self):
        self.fake.add("990", "見本係", flow={})
        (self.fake.hub / self.fake.registry["agents"]["990"]["path"] / "flow.json").write_text("{", encoding="utf-8")
        with self.assertRaises(abp.FlowError):
            abp.load_flow("990", self.fake.registry, self.fake.hub)

    def test_unknown_actor_becomes_unconfirmed(self):
        f = sample_flow()
        f["nodes"][0]["actor"] = "claude"
        self.fake.add("990", "見本係", flow=f)
        n = abp.load_flow("990", self.fake.registry, self.fake.hub)["nodes"][0]
        self.assertEqual(n["actor"], "未確認")
        self.assertIsNone(n["runtime_ai"])

    def test_real_613_and_311_load(self):
        reg = abp.load_registry()
        f613 = abp.load_flow("613", reg)
        self.assertEqual(f613["counts"]["nodes"], 31)
        f311 = abp.load_flow("311", reg)
        self.assertEqual(f311["source"]["kind"], "flowforge")
        # 12/6: 文書（CLAUDE.md・flow.md・スクリプト）で 2〜12 を埋めた。1 だけ未確認・実行時 AI は 0
        self.assertEqual(f311["counts"]["actor_unconfirmed"], 1)
        self.assertEqual(f311["counts"]["runtime_ai"], 0)
        for n in f311["nodes"]:
            if n["actor"] != "未確認":
                self.assertIn("l.", n["evidence"])
                self.assertIn("実ログ未確認", n["confirmed"])

    def test_lane_prompt_and_long_note(self):
        reg = abp.load_registry()
        f613 = abp.load_flow("613", reg)
        agent = {"name": "613"}
        full = abp.build_prompt(f613, agent, mode="diff", profile=None)
        self.assertIn("長いプロンプトです", full)
        lane = f613["lanes"][1]["id"]
        part = abp.build_prompt(f613, agent, mode="diff", profile=None, lane_id=lane)
        self.assertLess(len(part), len(full))
        others = [n for n in f613["nodes"] if n["lane"] != lane]
        mine = [n for n in f613["nodes"] if n["lane"] == lane]
        self.assertIn(mine[0]["title"], part)
        self.assertNotIn(f"（工程 {others[0]['number']}・ID {others[0]['source_id']}）", part)

    def test_advisors_load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sync", REPO / "scripts" / "jarvis_agent_team_status_sync.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        adv = mod.load_advisors()
        self.assertEqual({a["id"] for a in adv}, {"banto", "hawk", "jugem"})
        self.assertEqual([a["tab"] for a in adv if a["id"] == "hawk"], ["grok"])


class GuardTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fake = FakeHub(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_registered_agent_is_diff_mode(self):
        self.fake.add("990", "見本係", flow=sample_flow())
        self.assertEqual(abp.build_mode("990", self.fake.registry, self.fake.hub), "diff")

    def test_folder_without_registry_is_diff_mode(self):
        (self.fake.hub / "900_見本室" / "992_野良係").mkdir(parents=True)
        self.assertEqual(abp.build_mode("992", self.fake.registry, self.fake.hub), "diff")

    def test_new_agent_is_new_mode(self):
        self.assertEqual(abp.build_mode("993", self.fake.registry, self.fake.hub), "new")

    def test_stopped_agent_gets_no_prompt(self):
        self.fake.add("994", "停止係", status="停止（318へ統合 2026-12-05）", flow=sample_flow())
        self.assertEqual(abp.build_mode("994", self.fake.registry, self.fake.hub), "stopped")
        payload = abp.build_payload("994", self.fake.registry, {}, self.fake.hub)
        self.assertIsNone(payload["prompts"])
        self.assertEqual(payload["node_fix_prompts"], {})

    def test_diff_prompt_forbids_overwrite(self):
        self.fake.add("990", "見本係", flow=sample_flow())
        payload = abp.build_payload("990", self.fake.registry, {}, self.fake.hub)
        self.assertEqual(payload["mode"], "diff")
        self.assertIn("差分モード", payload["prompts"]["own"])
        self.assertIn("既存ファイルを上書きしない", payload["prompts"]["own"])

    def test_converter_never_overwrites_flow_json(self):
        out = Path(self._tmp.name) / "flow.json"
        out.write_text('{"keep": true}', encoding="utf-8")
        with self.assertRaises(conv.ConvertError):
            conv.write_guarded(out, {"nodes": []})
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), {"keep": True})


class PromptTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fake = FakeHub(Path(self._tmp.name))
        self.fake.add("990", "見本係", flow=sample_flow())
        self.flow = abp.load_flow("990", self.fake.registry, self.fake.hub)
        self.agent = self.fake.registry["agents"]["990"]

    def tearDown(self):
        self._tmp.cleanup()

    def test_one_step_per_node_with_gate(self):
        text = abp.build_prompt(self.flow, self.agent, mode="diff", profile=None)
        self.assertEqual(text.count("### ステップ "), 3)
        self.assertEqual(text.count("**次へ進む条件**"), 3)
        self.assertIn("動きを確かめるだけ。直さない", text)  # 実装済
        self.assertIn("人向けの手順書を書く。自動にしない", text)  # 手動
        self.assertIn("作る。確かめ方も用意する", text)  # 未実装

    def test_lists_unconfirmed_and_returns(self):
        text = abp.build_prompt(self.flow, self.agent, mode="diff", profile=None)
        self.assertIn("U1 見本の未確認", text)
        self.assertIn("K1 見本の決定", text)
        self.assertIn("2→1（取り直し・2回まで", text)
        self.assertIn("3→1（採用した基準）", text)
        self.assertIn("未取得", text)  # 判断ログは読めていない＝基準なしと扱わない

    def test_share_keeps_vars_and_own_fills(self):
        share = abp.build_prompt(self.flow, self.agent, mode="diff", profile=None)
        self.assertIn("{{chat.channels.report}}", share)
        own = abp.build_prompt(self.flow, self.agent, mode="diff",
                               profile={"chat.channels.report": "#report-x", "chat.kind": "Slack"})
        self.assertNotIn("{{chat.channels.report}}", own)
        self.assertIn("#report-x", own)
        self.assertIn("{{chat.channels.consult}}", own)  # 値が無いキーは変数のまま（推測しない）

    def test_deterministic_and_no_ai(self):
        a = abp.build_prompt(self.flow, self.agent, mode="diff", profile=None)
        b = abp.build_prompt(self.flow, self.agent, mode="diff", profile=None)
        self.assertEqual(a, b)
        self.assertIn("池田朋弘", a)  # 出どころの表記

    def test_mermaid_returns_toggle(self):
        normal = abp.build_mermaid(self.flow, with_returns=False)
        full = abp.build_mermaid(self.flow, with_returns=True)
        self.assertNotIn("-.->", normal)
        self.assertIn("-.->", full)
        self.assertIn("==>", full)
        self.assertIn('subgraph L0["取込"]', full)

    def test_mermaid_report_outlets_and_plain(self):
        """合図・報告の出口（Slack #チャンネル）を別の形で描き、人向けの図は平易な工程名（2026-12-06）"""
        flow = {**self.flow, "nodes": [dict(n) for n in self.flow["nodes"]]}
        flow["nodes"][-1]["report"] = "Slack #report に件数のみ"
        flow["nodes"][0]["plain_title"] = "メールを読む"
        full = abp.build_mermaid(flow, with_returns=True, agent={"trigger": "時間", "schedule": "毎朝7時"})
        self.assertIn("Slack #35;report", full)
        self.assertIn('-->|"報告"| ch_n_report', full)
        self.assertIn("▶ きっかけ: 時間・毎朝7時", full)
        self.assertIn("linkStyle", full)
        plain = abp.build_plain_mermaid(flow, {"trigger": "時間", "schedule": "毎朝7時"})
        self.assertIn("メールを読む", plain)
        self.assertNotIn("subgraph L0", plain)
        self.assertNotIn("-.->", plain)
        self.assertEqual(abp.node_report_channels({"report": "未記入", "title": "失敗を #ops に通知"}), ["ops"])
        self.assertEqual(abp.node_report_channels({"report": "なし", "title": "Slack報告内容の整形（送信しない）"}), [])

    def test_profile_example_has_no_secret_values(self):
        vals = abp.flatten_profile(abp.load_profile())
        for k, v in vals.items():
            self.assertNotIn("@", v, k)
            self.assertFalse(v.startswith(("xox", "sk-", "ghp_")), k)
            # 公開リポの入口と、皆が使う公開ツール（FlowForge）の入口だけは URL を許す
            if not k.startswith(("repo.", "flowforge.base_url")):
                self.assertFalse(v.startswith(("http://", "https://")), k)

    def test_missing_profile_stops(self):
        with self.assertRaises(abp.FlowError):
            abp.load_profile(Path(self._tmp.name) / "none.yaml")


class ExportTest(unittest.TestCase):
    def test_cli_matches_dashboard_payload(self):
        """同じ flow.json から、CLI とダッシュの写しで同じ文が出る。"""
        out = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "agent_builder_prompt.py"), "--agent", "613"],
            capture_output=True, text=True, check=True,
        ).stdout
        reg = abp.load_registry()
        vals = abp.flatten_profile(abp.load_profile())
        payload = abp.build_payload("613", reg, vals)
        self.assertEqual(out, payload["prompts"]["own"])
        self.assertIn("613", payload["prompts"]["review"])
        # 点検して直す往復: 概要は依頼文と同じ表から作る・直す依頼のひな形に貼る所の印がある
        summ = payload["prompts"]["summaries"]
        self.assertEqual(len(summ["review"]["rows"][1]["items"]), 6)
        for name in summ["review"]["rows"][1]["items"]:
            self.assertIn(name, payload["prompts"]["review"])
        fix = payload["prompts"]["fix_request"]
        self.assertIn(summ["slots"]["review_result"], fix)
        self.assertIn(summ["slots"]["owner_notes"], fix)
        self.assertIn("review_log", fix)
        self.assertIn(summ["slots"]["owner_notes"], payload["prompts"]["review_owner_block"])
        self.assertEqual(len(summ["loop"]["steps"]), 4)
        self.assertIn("CLAUDE.md", payload["links"])

    def test_export_writes_into_temp_dir(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "999.json").write_text("{}", encoding="utf-8")  # 消えた社員の写しは片づける
            self.assertTrue(abp.export_dashboard(out_dir=out))
            names = {p.name for p in out.iterdir()}
            self.assertIn("613.json", names)
            self.assertIn("311.json", names)
            self.assertIn("index.ts", names)
            self.assertIn("builder.json", names)
            self.assertNotIn("999.json", names)
            self.assertTrue(abp.export_dashboard(check=True, out_dir=out))


class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.schema = json.loads(abp.SCHEMA.read_text(encoding="utf-8"))

    def test_real_flows_pass_schema(self):
        reg = abp.load_registry()
        for aid in ("613", "311", "614"):
            path = abp.HUB / reg["agents"][aid]["path"] / "flow.json"
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(abp.schema_errors(raw, self.schema), [], aid)

    def test_broken_flows_fail_schema(self):
        cases = [
            {"title": "x"},  # nodes が無い
            {"title": "x", "nodes": []},  # 工程0
            {"title": "x", "nodes": [{"id": "n1"}]},  # title が無い
            {"title": "x", "nodes": [{"id": "n1", "title": "a", "number": "1"}]},  # 番号が文字
            {"title": "x", "nodes": [{"id": "n1", "title": "a"}], "edges": [{"from": "n1", "to": "n1", "kind": "loop"}]},
            {"title": "x", "nodes": [{"id": "n1", "title": "a"}], "state": "done"},
            {"title": "x", "nodes": [{"id": "n1", "title": "a"}], "review_log": [{"date": "2026-12-06"}]},
        ]
        for c in cases:
            self.assertTrue(abp.schema_errors(c, self.schema), c)
            with self.assertRaises(abp.FlowError):
                abp.normalize_flow(c, agent_id="990", flow_rel="x")

    def test_review_log_shown(self):
        f = sample_flow()
        f["review_log"] = [{"date": "2026-12-06", "change": "見本の直し", "source_url": "https://example.com/t/1"}]
        flow = abp.normalize_flow(f, agent_id="990", flow_rel="x")
        self.assertEqual(flow["review_log"][0]["change"], "見本の直し")


FF_SAMPLE = {
    "flow": {
        "id": "flow_sample",
        "name": "見本フロー",
        "description": "見本の説明",
        "updatedAt": "2026-11-21T00:00:00Z",
        "nodes": [
            {"id": "start", "data": {"kind": "start", "title": "起動", "trigger": "event", "toolName": "CLI"}},
            {"id": "sub", "data": {"kind": "subflow", "title": "点検"}},
            {"id": "c1", "parentId": "sub", "data": {"kind": "claude", "title": "照合", "description": "ルールで照合"}},
            {"id": "c2", "parentId": "sub", "data": {"kind": "tool", "title": "通知", "toolName": "Slack"}},
            {"id": "lonely", "parentId": "sub", "data": {"kind": "tool", "title": "つながっていない"}},
            {"id": "end", "data": {"kind": "end", "title": "完了"}},
        ],
        "edges": [
            {"source": "start", "target": "sub"},
            {"source": "c1", "target": "c2"},
            {"source": "sub", "target": "end"},
        ],
    }
}


class ConvertTest(unittest.TestCase):
    def setUp(self):
        self.data = conv.convert(FF_SAMPLE, agent_id="990", share_id="s", fetched_at="2026-12-06T00:00:00+09:00")

    def test_all_actors_unconfirmed_and_blanks_unfilled(self):
        for n in self.data["nodes"]:
            self.assertEqual(n["actor"], "未確認")
            self.assertIsNone(n["runtime_ai"])
            self.assertEqual(n["success"], "未記入")
            self.assertEqual(n["implementation"], "未確認")
        claude = [n for n in self.data["nodes"] if n["source_kind"] == "claude"]
        self.assertEqual(len(claude), 1)  # 元の種類は残すが AI とは書かない

    def test_subflow_becomes_lane_and_edges_resolve(self):
        lanes = [l["id"] for l in self.data["lanes"]]
        self.assertIn("sub", lanes)
        title = {n["id"]: n["title"] for n in self.data["nodes"]}
        pairs = {(title[e["from"]], title[e["to"]]) for e in self.data["edges"]}
        self.assertIn(("起動", "照合"), pairs)
        self.assertIn(("通知", "完了"), pairs)
        self.assertTrue(all(e["kind"] == "normal" for e in self.data["edges"]))

    def test_draft_state_and_isolated_listed(self):
        self.assertEqual(self.data["state"], "draft")
        self.assertEqual(self.data["source"]["kind"], "flowforge")
        self.assertTrue(any("つながっていない" in u["item"] for u in self.data["unconfirmed"]))

    def test_converted_flow_loads(self):
        flow = abp.normalize_flow(self.data, agent_id="990", flow_rel="x/flow.json")
        self.assertEqual(flow["counts"]["actor_unconfirmed"], len(flow["nodes"]))


class ExecutorMarkTest(unittest.TestCase):
    """説明欄の「■実行者」から主体を決める規則（2026-12-06 松野さん）。"""

    def test_rules(self):
        cases = {
            "プログラム": "プログラム",
            "AI": "AI",
            "人（松野）": "人",
            "Slack": "外部サービス",
            "外部サービス": "外部サービス",
            "プログラム＋補助AI": "AI",
            "AI＋プログラム＋人": "AI",
            "プログラム＋人": "人",
            "プログラム＋Slack": "プログラム",
            "プログラム＋外部サービス": "プログラム",
            "AIまたは人": "未確認",
            "AI／人": "未確認",
            "プログラム＋謎の箱": "未確認",
        }
        for raw, want in cases.items():
            self.assertEqual(conv.actor_from_executor_mark(f"説明。\n■実行者: {raw}\n■入力: x"), (want, raw), raw)
        self.assertIsNone(conv.actor_from_executor_mark("印なし"))

    def _sample(self):
        import copy
        ff = copy.deepcopy(FF_SAMPLE)
        nodes = ff["payload"]["nodes"] if "payload" in ff else ff["flow"]["nodes"]
        by = {n["id"]: n for n in nodes}
        by["c1"]["data"]["description"] = "照合する\n■実行者: プログラム＋補助AI\n■入力: x"
        by["c2"]["data"]["description"] = "通知\n■実行者: AIまたは人"
        by["lonely"]["data"]["description"] = "■実行者: プログラム＋Slack"
        return ff

    def test_converter_fills_from_marks_and_keeps_raw(self):
        data = conv.convert(self._sample(), agent_id="990", share_id="s", fetched_at="2026-12-06T00:00:00+09:00")
        n = {x["title"]: x for x in data["nodes"]}
        self.assertEqual((n["照合"]["actor"], n["照合"]["runtime_ai"], n["照合"]["executor"]), ("AI", True, "プログラム＋補助AI"))
        self.assertEqual((n["通知"]["actor"], n["通知"]["executor"]), ("未確認", "Slack"))  # 道具名は残し、決まらない主体は未確認
        self.assertEqual((n["つながっていない"]["actor"], n["つながっていない"]["runtime_ai"]), ("プログラム", False))
        self.assertEqual(n["起動"]["actor"], "未確認")  # 印の無い開始・終了は推測しない
        self.assertEqual(n["完了"]["actor"], "未確認")
        self.assertEqual(abp.schema_errors(data, json.loads(abp.SCHEMA.read_text(encoding="utf-8"))), [])

    def test_apply_to_file_only_unconfirmed_and_logs_once(self):
        import tempfile
        data = conv.convert(FF_SAMPLE, agent_id="990", share_id="s", fetched_at="2026-12-06T00:00:00+09:00")
        data["nodes"][1]["process"] = "■実行者: プログラム"
        data["nodes"][2]["process"] = "■実行者: AI"
        data["nodes"][2]["actor"] = "人"  # 人が決めた主体は上書きしない
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "flow.json"
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            conv.apply_executor_marks_to_file(p)
            conv.apply_executor_marks_to_file(p)
            out = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(out["nodes"][1]["actor"], "プログラム")
        self.assertEqual(out["nodes"][2]["actor"], "人")
        self.assertEqual(sum(1 for r in out["review_log"] if "■実行者" in r["change"]), 1)


if __name__ == "__main__":
    unittest.main()
