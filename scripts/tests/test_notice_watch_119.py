"""119 お知らせ見張り係のふるい：照合・除外・急ぎ・期日・二度足さない・失敗の間引き。

Gmail は呼ばない（fetch を差し替え）。架空の語・架空の送り主だけ。状態は一時フォルダ。
"""
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import notice_watch_119 as nw  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 13, 10, 0, tzinfo=JST)
TODAY = NOW.date()
KW = nw.load_keywords()


def msg(i, subject="", body="", sender="info@example.test", ms=None):
    return {
        "id": i,
        "internal_ms": ms if ms is not None else int(NOW.timestamp() * 1000) - 1000,
        "subject": subject,
        "from": sender,
        "body": body,
    }


class Classify(unittest.TestCase):
    def c(self, subject="", body=""):
        return nw.classify(subject, "info@example.test", body, KW, TODAY)

    def test_no_hit(self):
        self.assertIsNone(self.c("ご利用ありがとうございます", "今月もよろしくお願いします"))

    def test_payment_hit_not_urgent(self):
        r = self.c("お支払いのご案内", "請求書を送付しました")
        self.assertEqual(r["kinds"], ["payment"])
        self.assertFalse(r["urgent"])

    def test_payment_failure_urgent(self):
        r = self.c("お支払いが確認できませんでした", "")
        self.assertTrue(r["urgent"])

    def test_fullwidth_and_case(self):
        self.assertIsNotNone(self.c("ＰＡＳＳＷＯＲＤ…", "パスワード変更のお願い"))

    def test_leak_strong_urgent_weak_not(self):
        self.assertTrue(self.c("不正アクセスのお知らせ", "")["urgent"])
        weak = self.c("セキュリティのご案内", "")
        self.assertEqual(weak["kinds"], ["leak"])
        self.assertFalse(weak["urgent"])

    def test_promo_excluded(self):
        self.assertIsNone(self.c("ポイント2倍キャンペーン", "お支払いはカードで。配信停止はこちら"))

    def test_promo_with_strong_word_kept(self):
        r = self.c("メールマガジン", "未納のお知らせが別途あります")
        self.assertIsNotNone(r)
        self.assertTrue(r["urgent"])

    def test_deadline_near_urgent(self):
        r = self.c("提出のお願い", "12月15日までにご提出ください")
        self.assertEqual(r["due"], "2026-12-15")
        self.assertTrue(r["urgent"])
        self.assertIn("期日が近い", r["urgent_reasons"])

    def test_deadline_far_not_urgent(self):
        r = self.c("提出のお願い", "12月25日までに提出")
        self.assertFalse(r["urgent"])

    def test_sender_is_matched(self):
        r = nw.classify("お知らせ", "未納通知 <a@example.test>", "", KW, TODAY)
        self.assertIsNotNone(r)

    def test_body_limited_to_2000(self):
        r = self.c("お知らせ", "あ" * 2100 + "未納")
        self.assertIsNone(r)


class Dates(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(nw.extract_due("2026年12月17日まで", TODAY), date(2026, 12, 17))
        self.assertEqual(nw.extract_due("12月17日まで", TODAY), date(2026, 12, 17))
        self.assertEqual(nw.extract_due("期限 12/17", TODAY), date(2026, 12, 17))
        self.assertEqual(nw.extract_due("期限 2026/12/17", TODAY), date(2026, 12, 17))

    def test_none(self):
        self.assertIsNone(nw.extract_due("日付なし", TODAY))
        self.assertIsNone(nw.extract_due("13月40日", TODAY))
        self.assertIsNone(nw.extract_due("12月1日にご利用", TODAY))  # 過去は取らない

    def test_year_rollover_and_nearest(self):
        self.assertEqual(nw.extract_due("1月5日まで", TODAY), date(2027, 1, 5))
        self.assertEqual(nw.extract_due("12月30日と12月16日", TODAY), date(2026, 12, 16))

    def test_url_like_not_date(self):
        self.assertIsNone(nw.extract_due("http://x.test/12/17/20", TODAY))


class Precheck(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.sdir = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def pending_ids(self):
        return [i["id"] for i in nw._read_json(self.sdir / "pending.json", {"items": []})["items"]]

    def test_hit_exit0_nohit_exit1(self):
        self.assertEqual(nw.run_precheck(self.sdir, lambda a: [msg("a", "雑談")], KW, NOW), 1)
        self.assertEqual(nw.run_precheck(self.sdir, lambda a: [msg("b", "未納のお知らせ")], KW, NOW), 0)
        self.assertEqual(self.pending_ids(), ["b"])

    def test_first_run_looks_back_24h(self):
        seen = []
        nw.run_precheck(self.sdir, lambda a: seen.append(a) or [], KW, NOW)
        self.assertEqual(seen[0], int((NOW - timedelta(hours=24)).timestamp() * 1000))
        nw.run_precheck(self.sdir, lambda a: seen.append(a) or [], KW, NOW)
        self.assertGreater(seen[1], seen[0])

    def test_no_double_add_and_ack(self):
        f = lambda a: [msg("a", "未納のお知らせ")]  # noqa: E731
        nw.run_precheck(self.sdir, f, KW, NOW)
        nw.run_precheck(self.sdir, f, KW, NOW)
        self.assertEqual(self.pending_ids(), ["a"])
        r = nw.do_ack(self.sdir, ["a", "zzz"], NOW)
        self.assertEqual(r["acked"], ["a"])
        self.assertEqual(r["not_found"], ["zzz"])
        nw.run_precheck(self.sdir, f, KW, NOW)  # 知らせ済みは足さない
        self.assertEqual(self.pending_ids(), [])
        self.assertEqual(nw.run_precheck(self.sdir, f, KW, NOW), 1)

    def test_old_messages_ignored(self):
        old = msg("o", "未納", ms=1000)
        self.assertEqual(nw.run_precheck(self.sdir, lambda a: [old], KW, NOW), 1)

    def test_stats(self):
        nw.run_precheck(
            self.sdir,
            lambda a: [msg("a", "未納"), msg("b", "提出のお願い 12月30日まで")],
            KW,
            NOW,
        )
        s = nw.do_stats(self.sdir, 7, NOW)
        self.assertEqual((s["total"], s["urgent"]), (2, 1))
        self.assertEqual(s["by_kind"], {"payment": 1, "deadline": 1})
        self.assertEqual(nw.do_stats(self.sdir, 7, NOW + timedelta(days=8))["total"], 0)


class Failure(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.sdir = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def boom(self, a):
        raise ConnectionError("x")

    def test_throttle_first_then_six_hours(self):
        run = lambda t: nw.run_precheck(self.sdir, self.boom, KW, t)  # noqa: E731
        self.assertEqual(run(NOW), 0)
        self.assertEqual(run(NOW + timedelta(minutes=5)), 1)
        self.assertEqual(run(NOW + timedelta(hours=5, minutes=55)), 1)
        self.assertEqual(run(NOW + timedelta(hours=6)), 0)
        self.assertEqual(run(NOW + timedelta(hours=6, minutes=5)), 1)
        f = nw._read_json(self.sdir / "failure.json", None)
        self.assertEqual(f["count"], 5)
        self.assertIn("ネット不通", f["reason"])

    def test_recover_then_new_failure_alerts_again(self):
        nw.run_precheck(self.sdir, self.boom, KW, NOW)
        nw.run_precheck(self.sdir, lambda a: [], KW, NOW + timedelta(minutes=5))
        self.assertTrue(nw._read_json(self.sdir / "failure.json", {}).get("recovered_at"))
        self.assertEqual(nw.run_precheck(self.sdir, self.boom, KW, NOW + timedelta(minutes=10)), 0)

    def test_reason_has_no_message_text(self):
        class RefreshError(Exception):
            pass

        r = nw.describe_error(RefreshError("invalid_grant: secret-ish text"))
        self.assertIn("token切れ", r)
        self.assertNotIn("secret", r)

    def test_failure_not_updating_last_seen(self):
        nw.run_precheck(self.sdir, self.boom, KW, NOW)
        self.assertFalse((self.sdir / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
