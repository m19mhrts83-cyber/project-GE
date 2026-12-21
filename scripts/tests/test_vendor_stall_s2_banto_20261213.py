#!/usr/bin/env python3
"""S2 の送り手を番頭さんに固定（2026-12-13 松野さん #ops・000 大佐指示）の単体テスト。

ネットワーク・Mac・Slack・Supabase 不要。社名と URL は架空。

- S2 のバッチ・#ops・#consult の文面は番頭さん宛て（Slack <@U000EXAMPLE>）。S4・S9 は変えない
- 出し直し（追加バッチ -r2・翌週バッチ）で、渡したが送られなかった社（mark なし）は候補に戻す。
  外すのは送った社（台帳の status が変わる）と保留中の社だけ
- 保留は「判断待ち」「人判断のみ」にしない。送り手が社ごとの理由を書き、無ければ送る
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jarvis_kurashift_vendor_list as s2list  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402
from test_vendor_stall_hold_grace_20261130 import (  # noqa: E402
    LaneHarness,
    offered,
    texts,
    vendor,
)

BANTO = "<@U000EXAMPLE>"


def batch_ids(body: str) -> list[str]:
    """outbox 本文の JSON から vendors の id を順に取り出す。"""
    import json

    payload = json.loads(body[body.find("{") : body.rfind("}") + 1])
    return [v["id"] for v in payload.get("vendors") or []]


class S2ReofferTests(LaneHarness):
    """C: 送られずに戻った社は出し直しの候補に戻す。"""

    def test_stale_r2_batch_brings_back_unsent_vendor_first(self):
        ledger = [
            vendor("chubu-new1"),
            vendor("chubu-unsent"),  # 3日前のバッチで渡したが送られていない（mark なし）
            vendor("chubu-sent", "contacted"),  # 渡して送った（mark あり）
            vendor("chubu-held"),  # 2回渡して mark なし → 保留
        ]
        state: dict = {"lanes": {"s2": {"last_batch_id": "2020-W01"}}}
        lst = state["lanes"]["s2"]
        offered(lst, "chubu-unsent", 72)
        offered(lst, "chubu-sent", 72)
        offered(lst, "chubu-held", 24 * 3, 24 * 2)

        r, ev = self.run_lane("s2", ledger, state, stale=True)
        ids = batch_ids(texts(ev, "outbox"))
        self.assertIn("chubu-unsent", ids, "送られずに戻った社は候補に戻す")
        self.assertEqual(ids[0], "chubu-unsent", "戻った社は先頭（24時間で保留になるため）")
        self.assertIn("chubu-new1", ids)
        self.assertNotIn("chubu-sent", ids, "送った社は出さない")
        self.assertNotIn("chubu-held", ids, "保留中の社は出さない")
        self.assertEqual(lst["offers"]["chubu-unsent"]["count"], 2)

    def test_28_day_window_no_longer_thins_candidates(self):
        """以前は28日以内に渡した社を一律に外し、全員渡し済みだと候補0件になっていた。"""
        ledger = [vendor(f"chubu-{n}") for n in ("a", "b", "c")]
        state: dict = {"lanes": {"s2": {}}}
        for vid in ("chubu-a", "chubu-b", "chubu-c"):
            offered(state["lanes"]["s2"], vid, 24 * 5)
        r, ev = self.run_lane("s2", ledger, state, stale=False)
        self.assertEqual(
            sorted(batch_ids(texts(ev, "outbox"))), ["chubu-a", "chubu-b", "chubu-c"]
        )
        self.assertTrue(r["refill"]["ok"])


@mock.patch.dict("os.environ", {"SLACK_BANTO_USER_ID": "U000EXAMPLE"})
class S2SenderTextTests(LaneHarness):
    """A・B: S2 の文面は番頭さん宛て。ホークは送らない。"""

    def test_batch_outbox_names_banto_and_tells_hawk_not_to_send(self):
        state: dict = {"lanes": {"s2": {}}}
        _, ev = self.run_lane("s2", [vendor("chubu-a")], state, stale=False)
        body = texts(ev, "outbox")
        self.assertIn("番頭さんだけ", body)
        self.assertIn("ホークは送らず", body)
        self.assertIn("了承なしで送る", body)
        self.assertIn("安全確認を通らなかった", body)

    def test_r2_kickoff_says_unsent_are_returned(self):
        ledger = [vendor("chubu-a")]
        state: dict = {"lanes": {"s2": {"last_batch_id": "2020-W01"}}}
        with mock.patch.object(runner, "s2_next_batch_id", return_value="2026-W50-r2"):
            _, ev = self.run_lane("s2", ledger, state, stale=True)
        body = texts(ev, "outbox")
        self.assertIn("追加バッチ · 2026-W50-r2", body)
        self.assertIn("送られていない社（--mark なし）はこのバッチに戻して", body)
        self.assertNotIn("再送不要", body)

    def test_s2_held_consult_goes_to_banto(self):
        ledger = [vendor("chubu-held"), vendor("chubu-b")]
        state: dict = {"lanes": {"s2": {}}}
        offered(state["lanes"]["s2"], "chubu-held", 24 * 3, 24 * 2)
        _, ev = self.run_lane("s2", ledger, state, stale=False)
        consult = texts(ev, "consult")
        self.assertIn("架空商事-chubu-held", consult)
        self.assertIn(f"{BANTO} 番頭さん", consult)
        self.assertIn("社名・何が気になるか・どうすれば送れるか", consult)
        self.assertIn("次: 番頭さんが理由を書く／無ければ送信", consult)
        self.assertNotIn("Grok", consult)
        self.assertNotIn("人判断のみ", consult)
        self.assertNotIn("判断待ち", consult)

    def test_s9_consult_goes_to_banto(self):
        """2026-12-18 松野さん決定: S9 も番頭さんが送る。"""
        text = runner.build_held_consult(
            "s9", [{"id": "mgmt-a", "name": "架空管理", "channel": "email"}], {}
        )
        self.assertIn("次: 番頭さんが理由を書く", text)
        self.assertIn(f"{BANTO} 番頭さん", text)
        self.assertNotIn("ホーク", text)


@mock.patch.dict("os.environ", {"SLACK_BANTO_USER_ID": "U000EXAMPLE"})
class OpsAlertTests(unittest.TestCase):
    """B・D: #ops の文面。"""

    def _r(self, lane: str, **kw):
        r = {
            "lane": lane,
            "label": lane.upper(),
            "stall_status": "stale_marks",
            "q": {"last_contacted": "2026-12-01", "pending_discovered": 9, "queue_ready": 9},
            "refill": {},
            "held_pending": [],
            "url": "https://example.com/ui",
        }
        r.update(kw)
        return r

    def test_s2_held_is_not_waiting_for_boss(self):
        text = runner.build_ops_alert(
            self._r("s2", held_pending=[{"id": "x", "name": "架空商事"}], refill={"ok": True, "skipped": True})
        )
        self.assertNotIn("判断待ち", text)
        self.assertNotIn("人判断", text)
        self.assertIn(f"{BANTO} 番頭さん", text)
        self.assertIn("理由1行", text)

    def test_s2_default_remedy_mentions_banto(self):
        text = runner.build_ops_alert(self._r("s2"))
        self.assertIn(f"{BANTO} 番頭さんが本日分を送信", text)
        self.assertNotIn("Grok", text)

    def test_s9_remedy_goes_to_banto(self):
        """2026-12-18 松野さん決定: S9 も番頭さんが送る。"""
        text = runner.build_ops_alert(self._r("s9"))
        self.assertIn(f"{BANTO} 番頭さんが本日分を送信", text)
        self.assertNotIn("ホーク", text)

    def test_s4_remedy_unchanged(self):
        text = runner.build_ops_alert(self._r("s4"))
        self.assertIn("ホークが本日分を送信", text)
        self.assertNotIn(BANTO, text)


class PreferIdsTests(unittest.TestCase):
    LEDGER = [
        {"id": "f1", "name": "A", "status": "pending", "channel": "web_form", "contact_url": "https://a.example/"},
        {"id": "m1", "name": "B", "status": "pending", "channel": "email", "contact_url": ""},
        {"id": "f2", "name": "C", "status": "pending", "channel": "web_form", "contact_url": "https://c.example/"},
    ]

    def _payload(self, **kw):
        with mock.patch.object(s2list, "load_list", return_value={"settings": {}, "vendors": self.LEDGER}), \
             mock.patch.object(s2list, "next_pending", side_effect=lambda limit: list(self.LEDGER)[:limit]), \
             mock.patch.object(s2list, "enrich_vendor", side_effect=lambda v: dict(v)), \
             mock.patch.object(s2list, "contacted_snapshot", return_value=([], [], [])), \
             mock.patch.object(s2list, "load_form_contact", return_value={"name": "x"}):
            return s2list.build_batch_week_payload(batch_days=1, **kw)

    def test_prefer_first_but_forms_still_first(self):
        p = self._payload(prefer_ids={"f2", "m1"})
        self.assertEqual([v["id"] for v in p["vendors"]], ["f2", "f1", "m1"])

    def test_excluded_wins_over_prefer(self):
        p = self._payload(prefer_ids={"f2"}, exclude_ids={"f2"})
        self.assertNotIn("f2", [v["id"] for v in p["vendors"]])


if __name__ == "__main__":
    unittest.main()
