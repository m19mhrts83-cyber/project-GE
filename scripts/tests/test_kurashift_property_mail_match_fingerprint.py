"""python3 -m unittest scripts/tests/test_kurashift_property_mail_match_fingerprint.py
fingerprint 付与と既存重複の判定（モックのみ。DB・Gmail は呼ばない）。データは架空。
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jarvis_kurashift_property_mail_match as m  # noqa: E402


class FakeSb:
    """select/update/eq/limit/execute をたどる最小モック。"""

    def __init__(self, rows):
        self.rows = rows
        self.updates = []
        self._sel = None
        self._eq = None

    def table(self, _):
        return self

    def select(self, *_):
        self._mode = "select"
        return self

    def update(self, payload):
        self._mode = "update"
        self._payload = payload
        return self

    def eq(self, _col, val):
        self._eq = val
        return self

    def limit(self, _):
        return self

    def execute(self):
        r = mock.Mock()
        if self._mode == "update":
            self.updates.append((self._eq, self._payload))
            r.data = []
        else:
            r.data = [x for x in self.rows if x["id"] == self._eq]
        return r


class FingerprintTest(unittest.TestCase):
    def test_row_fingerprint_url_normalized(self):
        a = m.row_fingerprint({"title": "t", "summary_json": {"listing_url": "https://example.com/p/1?utm_source=x"}})
        b = m.row_fingerprint({"title": "other", "summary_json": {"listing_url": "https://example.com/p/1/"}})
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("url:"))

    def test_row_fingerprint_title_price_area(self):
        r = {"title": "Re: 物件A", "price_man": 1000, "area": "X市", "summary_json": {}}
        self.assertTrue(m.row_fingerprint(r).startswith("tp:"))

    def test_row_fingerprint_empty_when_no_basis(self):
        self.assertEqual(m.row_fingerprint({"summary_json": {}}), "")

    def test_index_computes_missing_fingerprint_and_skips_losers(self):
        deals = [
            {"id": "1", "title": "物件A", "price_man": 1000, "area": "X", "summary_json": {}},
            {"id": "2", "title": "物件B", "price_man": 2000, "area": "Y", "summary_json": {"duplicate_of": "1"}},
        ]
        with mock.patch("jarvis_kurashift_re_deal_dedupe_merge.fetch_all_deals", return_value=deals):
            idx = m.build_fingerprint_index(object())
        self.assertEqual(list(idx.values()), ["1"])
        new = {"title": "物件A", "price_man": 1000, "area": "X", "summary_json": {}}
        self.assertIn(m.row_fingerprint(new), idx)

    def test_record_duplicate_gmail_appends_once(self):
        sb = FakeSb([{"id": "1", "summary_json": {"gmail_id": "g0"}}])
        m.record_duplicate_gmail(sb, "1", "g1")
        self.assertEqual(sb.updates[0][1]["summary_json"]["duplicate_gmail_ids"], ["g1"])
        sb2 = FakeSb([{"id": "1", "summary_json": {"duplicate_gmail_ids": ["g1"]}}])
        m.record_duplicate_gmail(sb2, "1", "g1")
        self.assertEqual(sb2.updates, [])


def _row(source, *, url=None, area=None, first_seen="2026-01-10T02:05:00+00:00", title="[Grok調査] 架空市 テスト町 100万", price=100):
    sj = {"listing_url": url} if url else {}
    return {"id": f"{source}-1", "title": title, "price_man": price, "area": area, "source": source,
            "status": "info", "first_seen_at": first_seen, "summary_json": sj}


class TitlePriceFallbackTest(unittest.TestCase):
    """mail_grok（url:）と mail_admin（tp:）で指紋が食い違う同一物件を1本にする（アイテム613）。"""

    def _index(self, existing):
        tp = {}
        with mock.patch("jarvis_kurashift_re_deal_dedupe_merge.fetch_all_deals", return_value=[existing]):
            fp = m.build_fingerprint_index(object(), tp)
        return fp, tp

    def test_grok_then_admin_is_one(self):
        grok = _row("mail_grok", url="https://example.com/p/1")
        admin = _row("mail_admin", area="架空市", first_seen="2026-01-10T03:28:00+00:00")
        fp, tp = self._index(grok)
        self.assertNotIn(m.row_fingerprint(admin), fp)  # 指紋では当たらない
        self.assertEqual(m.find_title_price_match(tp, admin), "mail_grok-1")

    def test_admin_then_grok_is_one(self):
        admin = _row("mail_admin", area="架空市")
        grok = _row("mail_grok", url="https://example.com/p/1", first_seen="2026-01-10T03:28:00+00:00")
        fp, tp = self._index(admin)
        self.assertNotIn(m.row_fingerprint(grok), fp)
        self.assertEqual(m.find_title_price_match(tp, grok), "mail_admin-1")

    def test_outside_seven_days_not_matched(self):
        fp, tp = self._index(_row("mail_grok"))
        late = _row("mail_admin", first_seen="2026-01-18T02:05:00+00:00")
        self.assertEqual(m.find_title_price_match(tp, late), "")
        edge = _row("mail_admin", first_seen="2026-01-17T02:05:00+00:00")
        self.assertEqual(m.find_title_price_match(tp, edge), "mail_grok-1")

    def test_different_price_or_no_price_not_matched(self):
        fp, tp = self._index(_row("mail_grok"))
        self.assertEqual(m.find_title_price_match(tp, _row("mail_admin", price=200)), "")
        self.assertEqual(m.find_title_price_match(tp, _row("mail_admin", price=None)), "")

    def test_archived_and_duplicate_of_are_not_targets(self):
        for patch in ({"status": "archived"}, {"summary_json": {"duplicate_of": "x"}}):
            fp, tp = self._index({**_row("mail_grok"), **patch})
            self.assertEqual(m.find_title_price_match(tp, _row("mail_admin")), "")

    def test_record_duplicate_gmail_adds_source(self):
        sb = FakeSb([{"id": "1", "summary_json": {"gmail_id": "g0"}}])
        m.record_duplicate_gmail(sb, "1", "g1", "mail_admin")
        sj = sb.updates[0][1]["summary_json"]
        self.assertEqual(sj["duplicate_sources"], ["mail_admin"])

    def test_record_duplicate_gmail_keeps_latest_mail_time_only(self):
        sb = FakeSb([{"id": "1", "summary_json": {"last_mail_at": "2026-01-05T00:00:00+00:00"}}])
        m.record_duplicate_gmail(sb, "1", "g1", "mail_admin", mail_at="2026-01-10T09:00:00+09:00")
        payload = sb.updates[0][1]
        self.assertEqual(payload["summary_json"]["last_mail_at"], "2026-01-10T00:00:00+00:00")
        # 見送りの行を候補へ戻さない・放置の判定も動かさない
        self.assertEqual(list(payload), ["summary_json"])
        m.record_duplicate_gmail(sb, "1", "g2", "mail_admin", mail_at="2026-01-01T00:00:00+00:00")
        self.assertEqual(sb.updates[1][1]["summary_json"]["last_mail_at"], "2026-01-05T00:00:00+00:00")
        m.record_duplicate_gmail(sb, "1", "g3", "mail_admin")
        self.assertEqual(sb.updates[2][1]["summary_json"]["last_mail_at"], "2026-01-05T00:00:00+00:00")

    def test_later_mail_at_bad_or_future_date(self):
        self.assertEqual(m.later_mail_at(None, "not a date"), "")
        self.assertEqual(m.later_mail_at("2026-01-05T00:00:00+00:00", None), "2026-01-05T00:00:00+00:00")
        self.assertLess(m.later_mail_at(None, "2999-01-01T00:00:00+00:00"), "2999")


class ReparsedPriceFingerprintTest(unittest.TestCase):
    """価格の桁落ちを直した行（price_man_reparse の印）の指紋が、直す前の価格のまま残る件（アイテム613）。"""

    TITLE = "架空市 テスト町 戸建"

    def _stale(self, **over):
        return {"id": "old", "title": self.TITLE, "price_man": 1090, "area": "架空市", "source": "mail_estate",
                "status": "viewing", "first_seen_at": "2026-10-01T00:00:00+00:00",
                "property_fingerprint": "tp:架空市テスト町戸建|90|架空市",
                "summary_json": {"price_man_reparse": {"old": 90, "new": 1090}}, **over}

    def _new(self, price=1090):
        return _row("mail_admin", area="架空市", title=self.TITLE, price=price, first_seen="2026-12-25T00:00:00+00:00")

    def _index(self, mod, *deals):
        with mock.patch("jarvis_kurashift_re_deal_dedupe_merge.fetch_all_deals", return_value=list(deals)):
            return mod(object())

    def test_new_mail_hits_reparsed_row_months_later(self):
        idx = self._index(m.build_fingerprint_index, self._stale())
        self.assertEqual(idx.get(m.row_fingerprint(self._new())), "old")
        # 桁落ちの価格では当てない（本当にその価格の別物件を巻き込まない）
        self.assertNotIn(m.row_fingerprint(self._new(price=90)), idx)

    def test_row_without_marker_keeps_stored(self):
        # 印の無い行（値下げ等で price_man だけ動いた行）は保存値のまま
        d = self._stale(summary_json={})
        self.assertEqual(list(self._index(m.build_fingerprint_index, d)), [d["property_fingerprint"]])

    def test_url_fingerprint_and_missing_price_untouched(self):
        import jarvis_kurashift_re_deal_dedupe_merge as dm

        for over in ({"property_fingerprint": "url:example.com/p/1"}, {"price_man": None}):
            d = self._stale(**over)
            self.assertEqual(dm.current_fingerprint(d), d["property_fingerprint"])

    def test_117_index_finds_by_both(self):
        import jarvis_property_research_117 as r

        idx = self._index(r.fingerprint_index, self._stale())
        self.assertEqual(idx.get(m.row_fingerprint(self._new())), "old")
        self.assertEqual(idx.get(self._stale()["property_fingerprint"]), "old")


if __name__ == "__main__":
    unittest.main()
