"""判断ログの CLI・Orca アイテムの答えの取り込み・毎朝の見張り（記録の健康）のテスト（ネットワークなし）。"""
from __future__ import annotations

import argparse
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_owner_decision_log as odl  # noqa: E402
import jarvis_orca_item_decisions_sync as sync  # noqa: E402
import jarvis_record_health_watch as watch  # noqa: E402

TABLE_A = """
| 日付 | 事項 | 松野さんの言葉（要旨） | 基準／今回だけ | 出どころ |
|---|---|---|---|---|
| 2026-12-01 | 口調 | もっと熱い口調で | 基準 | Homeチャット |
| 2026-12-01 | 置き場 | 大佐案で進めてよい | 基準 | アイテム195の回答 |
| 2026-12-02 | 置き場（ボット判断） | 第2回専用ノートを作った | 今回だけ | ジョナサン判断 |
| 2026-12-02 | 名前 | 検討中の案 | 検討中 | Homeチャット |
"""

TABLE_B = """
| 日付 | 事項 | AI案 | 松野さんの選択 | 述べた理由 | 対象 | 今回だけ／次回も |
|---|---|---|---|---|---|---|
| 12/01 | コンセプト | 案A | 案Aで進める | 記載なし | キャラメル | 指定なし |
| 12/01 | 物件名 | 変えない | 未回答 | － | キャラメル | － |
| 12/05 | 札 | 置く | このまま置く | 生活感が分かるように | 101 | 今回だけ |
"""


class DecisionTableTest(unittest.TestCase):
    def test_owner_words_format(self):
        rows, skipped = odl.parse_decision_table(TABLE_A, today=date(2026, 12, 8))
        self.assertEqual([r["subject"] for r in rows], ["口調", "置き場"])
        self.assertEqual(rows[0]["scope"], "standing")
        self.assertEqual(rows[1]["item"], "195")
        self.assertEqual(len(skipped), 2)  # ボット自身の判断・検討中

    def test_choice_reason_format(self):
        rows, _ = odl.parse_decision_table(TABLE_B, today=date(2026, 12, 8))
        self.assertEqual([r["final_text"] for r in rows], ["案Aで進める", "このまま置く"])
        self.assertIsNone(rows[0]["reason"])  # 記載なし は空のまま（補作しない）
        self.assertEqual(rows[1]["reason"], "生活感が分かるように")
        self.assertEqual(rows[1]["scope"], "once")
        self.assertEqual(rows[0]["date"], date(2026, 12, 1))

    def test_file_rows_are_stable(self):
        rows, _ = odl.parse_decision_table(TABLE_A, today=date(2026, 12, 8))
        a = odl.file_rows(rows, employee="ジョナサン", surface="orca_chat", path="x.md")
        b = odl.file_rows(rows, employee="ジョナサン", surface="orca_chat", path="x.md")
        self.assertEqual([r["payload"]["idem_key"] for r in a], [r["payload"]["idem_key"] for r in b])
        self.assertEqual(a[1]["target_type"], "item")
        self.assertEqual(a[1]["target_id"], "195")
        self.assertEqual(a[0]["final_text"], "もっと熱い口調で")


class CliRowTest(unittest.TestCase):
    def ns(self, **kw):
        base = dict(surface="orca_chat", source="owner", action="decide", employee="ディオ", subject="事項",
                    final_text="そのまま", ai_proposal=None, reason=None, scope="once", target_type="item",
                    target_id="12", origin=None, decided_at=None, idem_key=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_reason_left_empty_and_scope(self):
        row = odl.cli_row(self.ns(), now=1796690000)
        self.assertIsNone(row["note"])
        self.assertEqual(row["payload"]["scope"], "once")
        self.assertEqual(row["final_text"], "そのまま")
        self.assertEqual(row["source"], "script")
        self.assertEqual(row["payload"]["source_detail"], "owner")

    def test_same_words_same_day_same_key(self):
        a = odl.cli_row(self.ns(), now=1796690000)
        b = odl.cli_row(self.ns(), now=1796690100)
        self.assertEqual(a["payload"]["idem_key"], b["payload"]["idem_key"])


def ev(i, kind, actor, data, at):
    return {"id": i, "kind": kind, "actor": {"kind": actor}, "data": data, "at": at}


class OrcaItemRowsTest(unittest.TestCase):
    item = {"number": 347, "title": "古いスレッドの取りこぼし", "status": "waiting", "owner": {"name": "100連絡・物件動向_こんぶ隊長"}}
    events = [
        ev("e1", "commented", "bot", {"text": "週1で見に行きますか？", "ask": {"questions": [
            {"prompt": "週1で見に行きますか？", "options": [{"label": "足す"}, {"label": "足さない"}]}]}}, 1796690649652),
        ev("e2", "commented", "owner", {"text": "足す", "answers": "e1", "requestId": "r"}, 1796692304303),
        ev("e3", "status", "owner", {"from": "needs_you", "to": "in_progress"}, 1796692304303),
        ev("e4", "commented", "owner", {"text": "差分だけでよい？", "plain": True}, 1796698179723),
        ev("e5", "commented", "owner", {"text": "（見送り）", "answers": "e1", "skipped": True}, 1796698179999),
    ]

    def test_rows(self):
        rows = sync.owner_answer_rows(self.item, self.events, since_ms=0)
        self.assertEqual([r["action"] for r in rows], ["answer", "comment", "skip"])
        a = rows[0]
        self.assertEqual((a["surface"], a["target_type"], a["target_id"]), ("orca_item", "item", "347"))
        self.assertEqual(a["ai_proposal"], "週1で見に行きますか？")
        self.assertEqual(a["final_text"], "足す")
        self.assertEqual(a["employee"], "100連絡・物件動向_こんぶ隊長")
        self.assertEqual(a["payload"]["idem_key"], "orca_item:347:1796692304303")
        self.assertTrue(a["decided_at"].endswith("+09:00"))
        self.assertIsNone(rows[1]["ai_proposal"])  # 自由記述に問いを勝手に当てない
        self.assertIsNone(a["note"])

    def test_since_filter(self):
        rows = sync.owner_answer_rows(self.item, self.events, since_ms=1796698000000)
        self.assertEqual(len(rows), 2)

    def test_list_stops_at_since(self):
        pages = {
            ("bot", "list"): {"bots": [{"name": "A"}]},
        }

        def run(args):
            if args[:2] == ["bot", "list"]:
                return pages[("bot", "list")]
            if "--cursor" not in args:
                return {"items": [{"number": 2, "lastActivityAt": 300}, {"number": 1, "lastActivityAt": 100}],
                        "nextCursor": "c1"}
            raise AssertionError("old page must not be read")

        self.assertEqual(sorted(sync.list_item_numbers(run, since_ms=200)), [2])


class DecisionChecksTest(unittest.TestCase):
    def rows(self, surfaces_by_day):
        out = []
        for d, ss in surfaces_by_day.items():
            for s in ss:
                out.append({"surface": s, "decided_at": f"{d}T10:00:00+09:00"})
        return out

    def test_zero_surfaces_on_weekday(self):
        checks = watch.decision_checks(self.rows({"2026-12-07": ["triage", "orca_item", "slack_feedback"],
                                                   "2026-12-03": ["orca_chat"]}), date(2026, 12, 7))
        by = {c.name: c for c in checks}
        self.assertEqual(by["owner_decisions:orca_item"].status, "ok")
        self.assertEqual(by["owner_decisions:slack*"].status, "ok")
        self.assertEqual(by["owner_decisions:orca_chat"].status, "miss")
        self.assertEqual(by["owner_decisions:orca_chat"].metrics["week"], 1)
        self.assertEqual(by["owner_decisions:commute_voice"].status, "miss")
        self.assertEqual(by["owner_decisions:commute_voice"].owner_bot, watch.COLONEL)
        self.assertEqual(by["owner_decisions:summary"].metrics["day"]["triage"], 1)

    def test_commute_not_checked_on_sunday(self):
        names = {c.name for c in watch.decision_checks([], date(2026, 12, 6))}
        self.assertNotIn("owner_decisions:commute_voice", names)


class PlanRowsTest(unittest.TestCase):
    def test_escalate_and_fix(self):
        today = date(2026, 12, 9)
        prev = [
            {"id": 1, "check_date": "2026-12-08", "check_name": "owner_decisions:orca_chat", "status": "miss", "owner_bot": "大佐"},
            {"id": 2, "check_date": "2026-12-08", "check_name": "owner_decisions:orca_item", "status": "miss", "owner_bot": "大佐"},
            {"id": 3, "check_date": "2026-12-06", "check_name": "diary:2026-12-05:mac", "status": "miss", "owner_bot": "大佐"},
        ]
        checks = [watch.Check("owner_decisions:orca_chat", "miss", owner_bot="大佐"),
                  watch.Check("owner_decisions:orca_item", "ok"),
                  watch.Check("diary:2026-12-05:mac", "miss")]
        rows, fixed = watch.plan_rows(checks, prev, today, "now")
        by = {r["check_name"]: r for r in rows}
        self.assertEqual(by["owner_decisions:orca_chat"]["status"], "escalated")
        self.assertEqual(by["owner_decisions:orca_item"]["status"], "ok")
        self.assertEqual(fixed, [2])
        self.assertEqual(by["diary:2026-12-05:mac"]["status"], "miss")  # 前日ではない miss は続きにしない
        self.assertEqual(by["diary:2026-12-05:mac"]["owner_bot"], "大佐")  # 担当は前の行から引き継ぐ

    def test_known_gap_is_not_red(self):
        today = date(2026, 12, 9)
        prev = [{"id": 5, "check_date": "2026-12-08", "check_name": "diary:2026-11-30:mac", "status": "miss",
                 "owner_bot": "大佐"}]
        checks = [watch.Check("diary:2026-11-30:mac", "miss", detail="Mac に無い: 2026-11-30.md", owner_bot="大佐"),
                  watch.Check("diary:2026-11-30:drive", "miss", owner_bot="大佐"),
                  watch.Check("diary:2026-11-29:mac", "miss", owner_bot="大佐")]
        rows, fixed = watch.plan_rows(checks, prev, today, "now")
        by = {r["check_name"]: r for r in rows}
        self.assertEqual(by["diary:2026-11-30:mac"]["status"], "known")  # 前日も miss でも escalated にしない
        self.assertIsNone(by["diary:2026-11-30:mac"]["owner_bot"])
        self.assertIn("松野さん覚えていない", by["diary:2026-11-30:mac"]["detail"])
        self.assertEqual(by["diary:2026-11-30:mac"]["metrics"]["known_gap"]["decided"], "2026-12-08")
        self.assertEqual(by["diary:2026-11-30:drive"]["status"], "known")
        self.assertEqual(by["diary:2026-11-29:mac"]["status"], "miss")  # 一覧に無い日はそのまま
        self.assertEqual(fixed, [])  # 前の行は変えない
        text = watch.render(rows, date(2026, 12, 8))
        self.assertIn("欠け 1 件", text)
        self.assertIn("既知（赤にしない）", text)

    def test_known_gap_match(self):
        self.assertIsNotNone(watch.known_gap("diary:2026-11-30:drive"))
        self.assertIsNone(watch.known_gap("diary:2026-11-3:drive"))
        self.assertIsNone(watch.known_gap("owner_decisions:2026-11-30:x"))


class DiaryChecksTest(unittest.TestCase):
    def test_mac_and_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            p = "01_Journaling/★Journal/2026-12/2026-12-07.md"
            (vault / p).parent.mkdir(parents=True)
            (vault / p).write_text("x", encoding="utf-8")
            rows = [
                {"review_date": "2026-12-07", "saved_paths": [p]},
                {"review_date": "2026-11-30", "saved_paths": ["01_Journaling/★Journal/2026-11/2026-11-30.md"]},
                {"review_date": "2099-12-31", "saved_paths": ["x.md"]},
            ]
            checks = watch.diary_checks(rows, vault=vault, known={p}, logged={"2026-11-30.md"})
            by = {c.name: c for c in checks}
            self.assertEqual(by["diary:2026-12-07:mac"].status, "ok")
            self.assertEqual(by["diary:2026-12-07:drive"].status, "ok")
            self.assertEqual(by["diary:2026-11-30:mac"].status, "miss")
            self.assertEqual(by["diary:2026-11-30:drive"].status, "miss")  # ログより索引が正
            self.assertIn("ログでは一度上げた", by["diary:2026-11-30:drive"].detail)
            self.assertNotIn("diary:2099-12-31:mac", by)

    def test_same_day_two_notes_one_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = [{"review_date": "2026-11-19", "saved_paths": ["a/2026-11-19.md"]},
                    {"review_date": "2026-11-19", "saved_paths": ["a/2026-11-19_2.md"]}]
            checks = watch.diary_checks(rows, vault=Path(tmp), known=set(), logged=set())
            self.assertEqual([c.name for c in checks], ["diary:2026-11-19:mac", "diary:2026-11-19:drive"])
            self.assertEqual(checks[0].metrics["paths"], 2)

    def test_log_fallback_when_index_unreadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            checks = watch.diary_checks([{"review_date": "2026-12-07", "saved_paths": []}], vault=Path(tmp),
                                        known=None, logged={"2026-12-07.md"})
            self.assertEqual({c.name: c.status for c in checks}["diary:2026-12-07:drive"], "ok")

    def test_ogd_log_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "inbox_20261207_225500.log").write_text(
                "# start\nOGD upload ok 2 note(s): 2026-12-07.md, 2026-12-01.md\n# end exit=0\n", encoding="utf-8")
            self.assertEqual(watch.ogd_logged_names(Path(tmp)), {"2026-12-07.md", "2026-12-01.md"})


def note(d, suffix=""):
    return {"review_date": d, "saved_paths": [f"01_Journaling/★Journal/{d[:7]}/{d}{suffix}.md"]}


class DiaryMatchTest(unittest.TestCase):
    ROWS = [note("2026-12-29"), note("2026-12-30"), note("2026-12-30", "_2"), note("2026-11-30"), note("2099-12-31")]

    def test_all_same_and_test_rows_are_skipped(self):
        seen = []

        def compare(paths):
            seen.extend(paths)
            return {p: "ok" for p in paths}

        c = watch.diary_match_check(self.ROWS, compare=compare)
        self.assertEqual((c.status, c.metrics["files"], c.metrics["same"]), ("ok", 3, 3))
        self.assertFalse([p for p in seen if "2099" in p or "2026-11-30" in p])

    def test_no_answer_is_a_miss_not_ok(self):
        c = watch.diary_match_check(self.ROWS, compare=lambda paths: {})
        self.assertEqual((c.status, c.metrics["unread"], c.owner_bot), ("miss", 3, watch.DIARY_OWNER))
        self.assertIn("確かめられない 3 件", c.detail)

    def test_changed_copy_is_found(self):
        """わざと1文字変えた写しを、本物の retag --dry-run の比べ方で見つける（Drive だけ偽物）。"""
        import contextlib
        import hashlib
        import io
        import jarvis_obsidian_ogd_retag as retag
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            paths = [r["saved_paths"][0] for r in self.ROWS[:3]]
            drive = {}
            for p in paths:
                (vault / p).parent.mkdir(parents=True, exist_ok=True)
                (vault / p).write_text("記録", encoding="utf-8")
                drive[p] = {"id": "x", "md5Checksum": hashlib.md5((vault / p).read_bytes()).hexdigest()}
            (vault / paths[1]).write_text("記緑", encoding="utf-8")
            (vault / paths[2]).unlink()
            (vault / "data.json").write_text('{"refreshToken": "x"}', encoding="utf-8")

            def run(cmd, **_):
                buf = io.StringIO()
                with patch.object(sys, "argv", cmd[1:]), contextlib.redirect_stdout(buf):
                    code = retag.main()
                return watch.subprocess.CompletedProcess(cmd, code, buf.getvalue(), "")

            with patch.object(retag, "VAULT", vault), patch.object(retag, "DATA_JSON", vault / "data.json"), \
                 patch.object(retag, "access_token", return_value="x"), \
                 patch.object(retag, "find_by_path", side_effect=lambda _s, p: drive.get(p)), \
                 patch.object(watch, "MATCH_JOBS", 1), patch.object(watch.subprocess, "run", side_effect=run):
                c = watch.diary_match_check(self.ROWS[:3])
        self.assertEqual((c.status, c.metrics["same"], c.metrics["differ"], c.metrics["missing"]), ("miss", 1, 1, 1))
        self.assertIn("違う 1 件: 2026-12-30.md", c.detail)

    def test_timeout_is_not_ok(self):
        with patch.object(watch.subprocess, "run", side_effect=watch.subprocess.TimeoutExpired("x", 1)):
            self.assertEqual(watch.diary_match_check(self.ROWS).status, "miss")

    def test_week_lists_days(self):
        c = watch.diary_week_check(self.ROWS, date(2026, 12, 30))
        self.assertEqual((c.status, c.metrics["received"]), ("ok", ["2026-12-29", "2026-12-30"]))
        self.assertIn("7日のうち 2 日届いた（届いていない日 12/24・12/25", c.detail)

    def test_quiet_days_are_told_once_not_every_morning(self):
        rows = [note("2026-12-18"), note("2026-12-22"), note("2099-12-31")]
        got = {d: watch.diary_week_check(rows, date(2026, 12, d)) for d in range(22, 31)}
        self.assertEqual([d for d, c in got.items() if c.status == "miss"], [25, 29])  # 3日目と7日目だけ
        self.assertIn("12/22 の後 3 日続けて届いていない", got[25].detail)
        self.assertEqual(got[25].owner_bot, watch.DIARY_OWNER)
        self.assertEqual(watch.diary_week_check([], date(2026, 12, 30)).status, "ok")

    def test_names_do_not_look_like_a_dated_diary_check(self):
        self.assertFalse(watch.MATCH_NAME.startswith("diary:") or watch.WEEK_NAME.startswith("diary:"))


if __name__ == "__main__":
    unittest.main()
