#!/usr/bin/env python3
"""業者開拓 stall の保留ロジック（2026-11-30）の単体テスト（ネットワーク・Mac 不要・社名と URL は架空）。

- 保留の判定はバッチ／送信再開を書く前。保留中の社は入れない
- 渡したのと同じ実行では保留にしない（最後に渡してから 24 時間たっても mark が無ければ保留）
- Gmail の google.com/url?q= 包みは外して出力する（台帳は書き換えない）
- 同じドメインに接触済みの社がある discovered 社は「重複の疑い」として渡さない
"""
from __future__ import annotations

import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_mgmt_vendor_list as s9list  # noqa: E402
import jarvis_kurashift_vendor_list as s2list  # noqa: E402
import jarvis_vendor_outreach_stall_runner as runner  # noqa: E402
import jarvis_vendor_url_lib as urls  # noqa: E402

WRAPPED = (
    "https://www.google.com/url?q=https://wrapped.example.com/contact%3Fid%3D1"
    "&source=gmail&ust=1&sa=D"
)
PLAIN = "https://wrapped.example.com/contact?id=1"


def vendor(vid: str, status: str = "pending", **kw):
    row = {
        "id": vid,
        "name": f"架空商事-{vid}",
        "status": status,
        "channel": "web_form",
        "contact_url": f"https://{vid}.example.com/contact",
    }
    row.update(kw)
    return row


def offered(lane_lst: dict, vid: str, *hours_ago: float) -> None:
    now = datetime.now(timezone.utc)
    for h in hours_ago:
        runner.record_offers(lane_lst, [vid], via="batch", at=now - timedelta(hours=h))


def pass_time(lane_lst: dict, hours: float) -> None:
    """記録済みの時刻を過去へずらして、時間の経過を再現する。"""
    delta = timedelta(hours=hours)

    def back(s: str) -> str:
        return (runner.parse_iso(s) - delta).isoformat()

    for o in lane_lst.get("offers", {}).values():
        o["last"] = back(o["last"])
    for k in ("last_refill_at", "last_send_resume_at"):
        if lane_lst.get(k):
            lane_lst[k] = back(lane_lst[k])


class LaneHarness(unittest.TestCase):
    """run_lane を架空の台帳で動かす。events に Slack と outbox の順番を残す。"""

    def run_lane(self, lane: str, ledger: list, state: dict, *, stale: bool = True):
        data = {"settings": {"daily_outreach_limit": 1}, "vendors": ledger}
        before = copy.deepcopy(data)
        events: list[tuple[str, str]] = []
        q = {
            "lane": lane, "phase": 1, "daily_limit": 1, "queue_ready": 5,
            "pending_discovered": 5, "needs_refill": False, "followup": 0,
            "contacted_today": 0,
            "last_contacted": "2020-01-06" if stale else None,
            "by_status": {}, "total": len(ledger), "extra": {},
        }

        def pending(limit, **_kw):
            return [
                dict(v) for v in ledger if v["status"] in ("pending", "discovered")
            ][:limit]

        def outbox(*, action, title, body, dry_run, priority="high"):
            events.append(("outbox", body))
            return {"ok": True, "path": title}

        def slack(*, channel, text, dry_run):
            events.append((channel, text))
            return {"ok": True}

        patches = [
            mock.patch.dict(runner.ASSESSORS, {lane: lambda: q}),
            mock.patch.object(runner, "load_s2", return_value=data),
            mock.patch.object(runner, "load_s9", return_value=data),
            mock.patch.object(runner, "s9_next_pending", side_effect=pending),
            mock.patch.object(s2list, "load_list", return_value=data),
            mock.patch.object(s2list, "load_form_contact", return_value={"name": "x"}),
            mock.patch.object(runner, "bridge_available", return_value=True),
            mock.patch.object(runner, "write_outbox_md", side_effect=outbox),
            mock.patch.object(runner, "post_slack", side_effect=slack),
            mock.patch.object(runner, "push_sync_meta"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        try:
            result = runner.run_lane(
                lane, dry=False, force_refill=False, skip_sync=True, skip_refill=False,
                state=state, inbox_hits=[], archive_inbox=False,
            )
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertEqual(data, before, "台帳は書き換えない")
        return result, events


def texts(events, kind: str) -> str:
    return "\n".join(t for k, t in events if k == kind)


class GraceTests(unittest.TestCase):
    def test_boundary(self):
        lst: dict = {}
        t = datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)
        runner.record_offers(lst, ["a"], via="send_resume", at=t - timedelta(days=1))
        runner.record_offers(lst, ["a"], via="send_resume", at=t)
        almost = t + timedelta(hours=runner.OFFER_HOLD_GRACE_HOURS, seconds=-1)
        self.assertEqual(runner.held_ids(lst, now=almost), set())
        self.assertEqual(runner.no_reoffer_ids(lst, now=almost), {"a"})
        self.assertEqual(
            runner.held_ids(lst, now=almost + timedelta(seconds=1)), {"a"}
        )

    def test_one_offer_is_never_held(self):
        lst: dict = {}
        offered(lst, "a", 72)
        self.assertEqual(runner.no_reoffer_ids(lst), set())
        self.assertEqual(runner.held_ids(lst), set())


class S9HoldTests(LaneHarness):
    def ledger(self):
        return [vendor("mgmt-a"), vendor("mgmt-b"), vendor("mgmt-c")]

    def test_second_offer_waits_one_day_before_hold(self):
        state: dict = {"lanes": {"s9": {}}}
        lst = state["lanes"]["s9"]
        offered(lst, "mgmt-a", 25)

        # 2回目を渡す実行: 渡すだけで保留にしない
        _, ev = self.run_lane("s9", self.ledger(), state)
        self.assertIn("mgmt-a", texts(ev, "outbox"))
        self.assertEqual(texts(ev, "consult"), "")
        self.assertEqual(lst["offers"]["mgmt-a"]["count"], 2)
        second = lst["offers"]["mgmt-a"]["last"]

        # 7時間後: 猶予中。渡し直さず（時計を戻さず）次の社へ。保留にもしない
        pass_time(lst, 7)
        _, ev = self.run_lane("s9", self.ledger(), state)
        self.assertNotIn("mgmt-a", texts(ev, "outbox"))
        self.assertIn("mgmt-b", texts(ev, "outbox"))
        self.assertEqual(texts(ev, "consult"), "")
        self.assertLess(
            runner.parse_iso(lst["offers"]["mgmt-a"]["last"]), runner.parse_iso(second)
        )

        # 25時間後: 保留。相談はファイルを書く前に1回だけ
        pass_time(lst, 18)
        r, ev = self.run_lane("s9", self.ledger(), state)
        self.assertEqual([k for k, _ in ev], ["consult", "outbox"])
        self.assertIn("架空商事-mgmt-a", texts(ev, "consult"))
        self.assertNotIn("mgmt-a", texts(ev, "outbox"))
        self.assertEqual([v["id"] for v in r["held_pending"]], ["mgmt-a"])

        pass_time(lst, 7)
        _, ev = self.run_lane("s9", self.ledger(), state)
        self.assertNotIn("架空商事-mgmt-a", texts(ev, "consult"))
        self.assertNotIn("mgmt-a", texts(ev, "outbox"))

    def test_marked_vendor_is_not_held(self):
        state: dict = {"lanes": {"s9": {}}}
        offered(state["lanes"]["s9"], "mgmt-a", 50, 25)
        ledger = [vendor("mgmt-a", "contacted"), vendor("mgmt-b")]
        _, ev = self.run_lane("s9", ledger, state)
        self.assertEqual(texts(ev, "consult"), "")

    def test_consult_record_kept_in_window_and_dropped_after_expiry(self):
        state: dict = {"lanes": {"s9": {"held_consulted": {"mgmt-a": "x"}}}}
        lst = state["lanes"]["s9"]
        offered(lst, "mgmt-a", 26, 1)  # 旧版が同じ実行で相談済みにした社（猶予中）
        _, ev = self.run_lane("s9", self.ledger(), state)
        self.assertIn("mgmt-a", lst["held_consulted"])
        self.assertNotIn("mgmt-a", texts(ev, "outbox"))
        pass_time(lst, 24 * runner.OFFER_HOLD_DAYS)
        self.run_lane("s9", self.ledger(), state)
        self.assertNotIn("mgmt-a", lst["held_consulted"])

    def test_resume_skips_domain_duplicate_and_unwraps_url(self):
        ledger = [
            vendor("mgmt-old", "contacted", contact_url="https://same.example.com/a"),
            vendor("mgmt-dup", "discovered", contact_url="https://www.same.example.com/b"),
            vendor("mgmt-new", "discovered", contact_url=WRAPPED),
        ]
        state: dict = {"lanes": {"s9": {}}}
        offered(state["lanes"]["s9"], "mgmt-dup", 50, 25)
        r, ev = self.run_lane("s9", ledger, state)
        body = texts(ev, "outbox")
        self.assertNotIn("mgmt-dup", body)
        self.assertIn(PLAIN, body)
        self.assertNotIn("google.com/url", body)
        self.assertEqual(texts(ev, "consult"), "", "重複の疑いは保留の相談にも出さない")
        self.assertEqual(r["meta"]["duplicate_suspects"], 1)


class S2HoldTests(LaneHarness):
    def test_weekly_batch_excludes_held_and_does_not_hold_what_it_hands_over(self):
        """W49 相当: 28日の除外が明けて2回目になる社と、保留中の社が混ざる週次バッチ。"""
        ledger = [vendor(f"chubu-{n}") for n in ("held", "back", "fresh")]
        state: dict = {"lanes": {"s2": {"held_consulted": {}}}}
        lst = state["lanes"]["s2"]
        offered(lst, "chubu-held", 24 * 9, 24 * 2)
        offered(lst, "chubu-back", 24 * 29)

        _, ev = self.run_lane("s2", ledger, state, stale=False)
        self.assertEqual([k for k, _ in ev], ["consult", "outbox"])
        batch = texts(ev, "outbox")
        self.assertNotIn("chubu-held", batch)
        self.assertIn("chubu-back", batch)
        self.assertIn("chubu-fresh", batch)
        consult = texts(ev, "consult")
        self.assertIn("架空商事-chubu-held", consult)
        self.assertNotIn("架空商事-chubu-back", consult)
        self.assertEqual(set(lst["held_consulted"]), {"chubu-held"})

        pass_time(lst, 25)
        _, ev = self.run_lane("s2", ledger, state, stale=False)
        self.assertIn("架空商事-chubu-back", texts(ev, "consult"))

    def test_batch_excludes_domain_duplicate_and_unwraps_urls(self):
        ledger = [
            vendor("chubu-old", "contacted", contact_url=PLAIN),
            vendor("chubu-dup", "discovered", contact_url=WRAPPED),
            vendor("chubu-same-pending", contact_url="https://wrapped.example.com/other"),
            vendor(
                "chubu-new", "discovered",
                contact_url="https://www.google.com/url?q=https://new.example.com/f&source=gmail",
            ),
        ]
        r, ev = self.run_lane("s2", ledger, {"lanes": {"s2": {}}}, stale=False)
        body = texts(ev, "outbox")
        self.assertNotIn('"id": "chubu-dup"', body)
        self.assertIn('"id": "chubu-same-pending"', body)
        self.assertIn("https://new.example.com/f", body)
        self.assertNotIn("google.com/url", body)
        self.assertEqual(r["meta"]["duplicate_suspects"], 1)

    def test_s2_send_resume_filters_and_unwraps(self):
        ledger = [
            vendor("chubu-old", "contacted", contact_url="https://same.example.com/a"),
            vendor("chubu-dup", "discovered", contact_url="https://same.example.com/b"),
            vendor("chubu-new", "discovered", contact_url=WRAPPED),
        ]
        data = {"settings": {}, "vendors": ledger}
        bodies: list[str] = []
        with mock.patch.object(runner, "load_s2", return_value=data), \
             mock.patch.object(runner, "s2_next_pending", return_value=ledger[1:]), \
             mock.patch.object(
                 runner, "write_outbox_md",
                 side_effect=lambda **kw: bodies.append(kw["body"]) or {"ok": True},
             ):
            out = runner.write_send_resume("s2", dry_run=True)
        self.assertEqual(out["vendor_ids"], ["chubu-new"])
        self.assertIn(PLAIN, bodies[0])


class S4Tests(unittest.TestCase):
    def test_s4_queue_excludes_held_and_duplicates(self):
        ledger = [
            vendor("repair-old", "contacted", contact_url="https://same.example.com/a"),
            vendor("repair-dup", "discovered", contact_url="https://same.example.com/b"),
            vendor("repair-held"),
            vendor("repair-new", contact_url=WRAPPED),
        ]
        with mock.patch.object(runner, "load_s4", return_value={"vendors": ledger}), \
             mock.patch.object(runner, "s4_next_for_contact", return_value=ledger[1:]):
            picked = runner.s4_sendable(4, exclude={"repair-held"})
        self.assertEqual([v["id"] for v in picked], ["repair-new"])
        self.assertEqual(picked[0]["contact_url"], PLAIN)


class UrlTests(unittest.TestCase):
    def test_unwrap(self):
        self.assertEqual(urls.unwrap_redirect_url(WRAPPED), PLAIN)
        self.assertEqual(urls.unwrap_redirect_url(PLAIN), PLAIN)
        self.assertEqual(urls.unwrap_redirect_url(""), "")
        for keep in (
            "https://www.google.com/search?q=https://a.example.com",
            "https://www.google.com/url?q=not-a-url",
            "https://a.example.com/url?q=https://b.example.com",
        ):
            self.assertEqual(urls.unwrap_redirect_url(keep), keep)

    def test_unwrap_inside_notes(self):
        v = {"contact_url": WRAPPED, "notes": f"窓口（{WRAPPED}）平日のみ"}
        out = urls.normalize_vendor_urls(v)
        self.assertEqual(out["notes"], f"窓口（{PLAIN}）平日のみ")
        self.assertEqual(v["contact_url"], WRAPPED, "元の行は変えない")

    def test_route_keys_use_real_host(self):
        v = {"contact_url": WRAPPED}
        for key in (s2list.outreach_route_key(v), s9list.route_key(v)):
            self.assertEqual(key, "route:wrapped.example.com/contact")
        self.assertEqual(s2list.infer_group_key(v), "domain:wrapped.example.com")

    def test_shared_hosts_are_not_duplicates(self):
        rows = [
            vendor("a", "contacted", contact_url="https://docs.google.com/forms/a"),
            vendor("b", "discovered", contact_url="https://docs.google.com/forms/b"),
            vendor("c", "contacted", contact_url=""),
            vendor("d", "discovered", contact_url=""),
        ]
        self.assertEqual(urls.domain_duplicate_ids(rows), set())


if __name__ == "__main__":
    unittest.main()
