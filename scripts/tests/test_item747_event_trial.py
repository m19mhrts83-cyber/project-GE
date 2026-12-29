import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "item747_event_trial"))
import collect  # noqa: E402


def run(run_id, posted, received, started, trigger="event"):
    return {
        "id": run_id, "status": "completed", "trigger": trigger,
        "createdAt": received, "dispatchedAt": started,
        "event": {"triggerId": "on-x", "key": "k", "occurredAt": str(posted), "text": "本文"},
    }


class Item747CollectTest(unittest.TestCase):
    def test_record_keeps_times_only(self):
        rec = collect.to_record(run("a", 1000, 2000, 2500))
        self.assertEqual((rec["posted_ms"], rec["received_ms"], rec["started_ms"]), (1000, 2000, 2500))
        self.assertNotIn("本文", str(rec))
        self.assertIsNone(collect.to_record(run("b", 1, 2, 3, trigger="manual")))

    def test_merge_is_idempotent_and_keeps_old_rows(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "e.jsonl"
            collect.merge(path, [collect.to_record(run("a", 1000, 2000, None))])
            collect.merge(path, [collect.to_record(run("a", 1000, 2000, 2500))])
            rows = collect.merge(path, [collect.to_record(run("b", 5000, 9000, None))])
        self.assertEqual([r["run_id"] for r in rows], ["a", "b"])
        summary = collect.summary(rows)
        self.assertEqual(summary["events"], 2)
        self.assertEqual(summary["not_started"], 1)
        self.assertEqual(summary["received_to_started_median_sec"], 0.5)
        self.assertEqual(summary["posted_to_received_median_sec"], 2.5)

    def test_missed_counts_only_target_senders_after_start(self):
        def msg(ts, label):
            return {"ref": f"slack:T:C:100.000000:{ts}", "label": label}

        rows = [{"posted_ms": 200000}]
        messages = [
            msg("50.000000", "松野"),            # 開始前
            msg("200.000100", "松野"),           # 受信済み
            msg("300.000000", "m19m.hrts83-dot"),  # 取りこぼし
            msg("400.000000", "番頭さん"),        # 対象外の送り主
        ]
        self.assertEqual(collect.missed(messages, rows, 100000), ["slack:T:C:100.000000:300.000000"])


if __name__ == "__main__":
    unittest.main()
