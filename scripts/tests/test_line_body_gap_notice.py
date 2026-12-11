"""111 夜：LINE 本文の欠け通知（架空の値のみ。Slack・LINE には触らない）。"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_line_body_gap_notice as n  # noqa: E402
from jarvis_partner_night_pipeline import _body_gap_notice  # noqa: E402

NOW = datetime(2026, 12, 10, 20, 31, tzinfo=n.JST)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.cfg = {
            "_decode_stats_path": d / "stats.jsonl",
            "_retry_queue_path": d / "queue.json",
            "_export_reminder_path": d / "reminder.json",
            "_export_routes_path": d / "routes.yaml",
            "_state_path": d / "state.json",
            "max_stats_age_hours": 6,
            "remind_after_days": 7,
            "next_action": "トーク履歴を送信",
        }
        self.posted = []
        self.write_routes()
        self.write_reminder({})
        self.write_queue({})

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, text):
        self.posted.append(text)
        return 0

    def write_stats(self, stats, ts=NOW - timedelta(minutes=1)):
        self.cfg["_decode_stats_path"].write_text(
            json.dumps({"ts": ts.strftime("%Y-%m-%dT%H:%M:%S"), "stats": stats}) + "\n",
            encoding="utf-8",
        )

    def write_queue(self, items):
        self.cfg["_retry_queue_path"].write_text(json.dumps({"items": items}), encoding="utf-8")

    def write_reminder(self, routes):
        self.cfg["_export_reminder_path"].write_text(json.dumps({"routes": routes}), encoding="utf-8")

    def write_routes(self):
        self.cfg["_export_routes_path"].write_text(
            "routes:\n"
            "  - {id: g1, folder: P900_架空, group: true}\n"
            "  - {id: u1, folder: P900_架空, group: false}\n",
            encoding="utf-8",
        )

    def stat(self, mid="u0000", seen=4, ph=3):
        return {"target_mid": mid, "seen": seen, "placeholder": ph,
                "yoritoori_md": "/x/P900_架空/5.やり取り.md"}

    def exhausted(self, n_items, mid="u0000", at=datetime(2026, 11, 27, 10, tzinfo=n.JST)):
        return {f"k{mid}{i}": {"status": "exhausted", "target_mid": mid, "ts": _ms(at),
                               "route_path": "/x/P900_架空/5.やり取り.md"} for i in range(n_items)}

    def run_notice(self, now=NOW, push=True):
        return n.run(self.cfg, push=push, now=now, post=self.post)


class NoticeTests(Base):
    def test_reproduces_1210_counts_in_one_line_without_names(self):
        self.write_stats([self.stat()])
        q = self.exhausted(7)
        q.update(self.exhausted(5, mid="c1111"))
        self.write_queue(q)
        r = self.run_notice()
        self.assertEqual(r["decision"], "出した")
        t = self.posted[0]
        self.assertIn("1対1 3/4件", t)
        self.assertIn("打ち切り 1対1 7件・グループ 5件", t)
        self.assertTrue(t.startswith("【111 ") and "｜件:—｜次:" in t)
        self.assertNotIn("\n", t)
        self.assertNotIn("架空", t)  # フォルダ名・相手名は出さない

    def test_zero_night_is_silent(self):
        self.write_stats([self.stat(ph=0)])
        r = self.run_notice()
        self.assertEqual((r["decision"], r["reason"]), ("出さなかった", "欠け0件"))
        self.assertEqual(self.posted, [])

    def test_same_gap_next_night_is_not_reposted_then_reminded_after_7_days(self):
        self.write_stats([self.stat()])
        self.run_notice()
        self.write_stats([self.stat()], ts=NOW + timedelta(days=1))
        r = self.run_notice(now=NOW + timedelta(days=1, minutes=1))
        self.assertEqual(r["decision"], "出さなかった")
        self.write_stats([self.stat()], ts=NOW + timedelta(days=7))
        r = self.run_notice(now=NOW + timedelta(days=7, minutes=1))
        self.assertEqual(r["decision"], "出した")
        self.assertEqual(len(self.posted), 2)

    def test_more_gaps_are_reposted(self):
        self.write_stats([self.stat(ph=2)])
        self.run_notice()
        self.write_stats([self.stat(ph=3)], ts=NOW + timedelta(days=1))
        r = self.run_notice(now=NOW + timedelta(days=1, minutes=1))
        self.assertEqual(r["decision"], "出した")

    def test_group_export_does_not_count_as_filling_one_on_one(self):
        self.write_queue(self.exhausted(7))
        self.write_stats([self.stat(ph=0)])
        self.write_reminder({"g1": {"folder": "P900_架空", "last_import_at": "2026-12-09T22:00:00+09:00"}})
        r = self.run_notice(push=False)
        self.assertEqual(r["signature"], {"exhausted:1対1": 7})
        self.write_reminder({"u1": {"folder": "900_架空", "last_import_at": "2026-12-09T22:00:00+09:00"}})
        r = self.run_notice(push=False)
        self.assertEqual((r["decision"], r["exhausted_resolved_by_export"]), ("出さなかった", 7))

    def test_export_after_notice_stops_repeat(self):
        self.write_stats([self.stat()])
        self.run_notice()
        self.write_reminder({"u1": {"folder": "P900_架空", "last_import_at": (NOW + timedelta(hours=2)).isoformat()}})
        self.write_stats([self.stat()], ts=NOW + timedelta(days=8))
        r = self.run_notice(now=NOW + timedelta(days=8, minutes=1))
        self.assertIn("補完済み", r["reason"])
        self.assertEqual(len(self.posted), 1)

    def test_old_or_missing_stats_is_unknown_not_zero(self):
        self.write_stats([self.stat()], ts=NOW - timedelta(days=1))
        r = self.run_notice()
        self.assertEqual(r["decision"], "判定できない")
        self.cfg["_retry_queue_path"].unlink()
        r = self.run_notice()
        self.assertEqual(r["decision"], "判定できない")
        self.assertEqual(self.posted, [])

    def test_dry_run_does_not_post_or_save(self):
        self.write_stats([self.stat()])
        r = self.run_notice(push=False)
        self.assertEqual(r["decision"], "出す（dry・投稿しない）")
        self.assertFalse(self.cfg["_state_path"].exists())


class PipelineHookTests(unittest.TestCase):
    def test_line_failure_leaves_it_to_report(self):
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            _body_gap_notice(fails=["Mac版LINE起動中（トークン保護でLINEスキップ）"], dry=True)
        self.assertIn("#report", buf.getvalue())


class KindTests(unittest.TestCase):
    def test_kind_and_folder_key(self):
        self.assertEqual([n.kind_of(m) for m in ("u1", "c1", "r1", "")], ["1対1", "グループ", "複数人", "その他"])
        self.assertEqual(n.folder_key("P901_架空"), n.folder_key("901_架空"))

    def test_repo_config_loads(self):
        cfg = n.load_config()
        self.assertTrue(str(cfg["_decode_stats_path"]).endswith(".chrline_sync_decode_stats.jsonl"))
        self.assertTrue(cfg["next_action"])


if __name__ == "__main__":
    unittest.main()
