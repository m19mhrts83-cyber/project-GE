"""516 保留の相談は 🟡（続く赤の決まり①④・2026-12-23）。

#consult の既定（判定行が無いと 🔴）に任せると、毎日の保留が /kpi/red の
「516 業者開拓フォロー｜S2地場紹介」の赤を延ばし続けていた。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import jarvis_red_streaks as rs  # noqa: E402
import jarvis_slack_webhook_post as wp  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402


class HeldConsultYellowTests(unittest.TestCase):
    def _text(self, lane: str = "s2") -> str:
        return runner.build_held_consult(
            lane, [{"id": "x-001", "name": "テスト不動産", "channel": "web_form"}], {}
        )

    def test_has_yellow_signal_line(self) -> None:
        text = self._text()
        self.assertEqual(wp.existing_signal(text), "yellow")
        self.assertTrue(text.splitlines()[1].startswith("判定: 🟡"))

    def test_webhook_keeps_yellow_on_consult(self) -> None:
        text = self._text()
        self.assertEqual(wp.ensure_signal(text, "consult"), text)

    def test_red_streaks_reads_yellow_for_same_key(self) -> None:
        for lane, label in (("s2", "S2地場紹介"), ("s9", None)):
            obs = rs.parse_message(self._text(lane))
            self.assertEqual(len(obs), 1)
            self.assertEqual(obs[0].color, "yellow")
            if label:
                self.assertEqual(obs[0].key, f"516 業者開拓フォロー｜{label}")

    def test_ops_stale_alert_stays_red(self) -> None:
        alert = runner.build_ops_alert(
            {"lane": "s2", "label": "S2地場紹介", "stall_status": "stale_marks",
             "q": {"last_contacted": "2026-12-01"}, "url": "https://example.invalid"}
        )
        obs = rs.parse_message(alert)
        self.assertEqual(obs[0].color, "red")


if __name__ == "__main__":
    unittest.main()
