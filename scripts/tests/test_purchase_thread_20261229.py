"""物件の見分け・席取り・鍵の番号の伏せ（アイテム740 PR2）。見本データだけ。DB・Slack には触らない。"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import jarvis_purchase_thread as pt  # noqa: E402

ON = mock.patch.dict(os.environ, {pt.CHANNEL_ENV: "dummy"})
OFF = mock.patch.dict(os.environ, {pt.CHANNEL_ENV: ""})
URL = "https://portal.example.com/kodate/1"


def deal(id_, location="", price=500.0, **kw):
    sj = {"grok": {"location": location}, **kw.pop("sj", {})}
    return {"id": id_, "title": kw.pop("title", "見本"), "status": "viewing", "price_man": price,
            "first_seen_at": "2030-01-01T00:00:00+00:00", "summary_json": sj, **kw}


class AddressTest(unittest.TestCase):
    def test_same_place_written_differently(self):
        want = "見本市例町2-127-10"
        for t in ("愛知県見本市例町二丁目127番10", "見本市例町2-127-10（掲載）", "所在地：愛知県 見本市 例町２丁目１２７番地１０"):
            self.assertEqual(pt.split_address(pt.address_key(t))[1], want, t)
        self.assertEqual(pt.address_key("愛知県見本市例町1-2"), "愛知県/見本市例町1-2")
        self.assertEqual(pt.address_key("東京都府中市例町1-2"), "東京都/府中市例町1-2")
        self.assertEqual(pt.address_key("愛知県例郡見本町大字北字上12-2"), "愛知県/" + pt.address_key("見本町北上12-2"))

    def test_without_banchi_is_empty(self):
        for t in ("見本市例町2丁目", "見本市例町（番地12-3は未確認）", "見本市例町", "例町5", ""):
            self.assertEqual(pt.address_key(t), "", t)

    def test_price_is_not_read_as_banchi(self):
        self.assertEqual(pt.address_key("[見出し] 見本市 例町134-2 740万"), "見本市例町134-2")
        self.assertEqual(pt.address_key("見本市 例町4丁目800万"), "")
        self.assertEqual(pt.address_key("見本市 例町3丁目1,180万"), "")

    def test_rooms_are_different(self):
        self.assertNotEqual(pt.address_key("見本市例町1-2 101号室"), pt.address_key("見本市例町1-2 102号室"))

    def test_top_page_is_not_a_property(self):
        self.assertEqual(pt.url_key("https://agent.example.jp/"), "")
        self.assertTrue(pt.url_key(URL))


class GroupTest(unittest.TestCase):
    def test_url_address_and_duplicate_join_transitively(self):
        p = pt.group_deals([
            deal("a", "見本市例町1-2"), deal("b", "見本市例町1番2号", sj={"listing_url": URL}),
            deal("c", sj={"listing_url": URL + "?utm_source=x"}), deal("d", sj={"duplicate_of": "c"}, status="archived"),
            deal("e", "見本市例町1-2", price=600.0), deal("f", "見本市例町"),
        ])
        self.assertEqual(sorted(p.group_of("a")), ["a", "b", "c", "d"])
        self.assertEqual(p.group_of("e"), ["e"])  # 値段が違えば自動では寄せない
        self.assertEqual(p.group_of("f"), ["f"])

    def test_same_town_name_in_another_prefecture_is_another_property(self):
        aichi, gifu, bare = deal("a", "愛知県見本市例町1-2"), deal("g", "岐阜県見本市例町1-2"), deal("n", "見本市例町1-2")
        p = pt.group_deals([aichi, gifu])
        self.assertEqual((p.group_of("a"), p.group_of("g")), (["a"], ["g"]))
        self.assertEqual(p.at_address("岐阜県/見本市例町1-2", "500"), "g")
        self.assertEqual(p.at_address("見本市例町1-2", "500"), "")  # 県が無いと決まらない
        p = pt.group_deals([aichi, bare])
        self.assertEqual(sorted(p.group_of("a")), ["a", "n"])  # 県が1つなら、省いた書き方も同じ物件
        self.assertEqual(p.at_address("見本市例町1-2", "500"), p.root["a"])
        self.assertEqual(p.at_address("岐阜県/見本市例町1-2", "500"), "")
        for rows in ([aichi, gifu, bare], [bare, gifu, aichi]):
            p = pt.group_deals(rows)
            self.assertEqual([len(p.group_of(i)) for i in "agn"], [1, 1, 1])  # 省いた行が橋渡しにならない

    def test_representative_prefers_thread_then_progress(self):
        rows = [deal("a", "見本市例町1-2"), deal("b", "見本市例町1-2", inquiry_status="has_reply"),
                deal("c", "見本市例町1-2", status="passed", inquiry_status="has_reply")]
        p = pt.group_deals(rows)
        self.assertEqual(p.representative(p.root["a"]), "b")
        rows[0]["summary_json"][pt.DEAL_ACTIVE_KEY] = {"ts": "1.2", "state": "active"}
        self.assertEqual(p.representative(p.root["a"]), "a")


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.p = pt.group_deals([
            deal("a", "見本市例町1-2", inquiry_status="awaiting_reply", sj={"listing_url": URL}),
            deal("b", "別市北町3-4", 700.0, inquiry_status="has_reply"),
        ])

    def route(self, threads=None, **kw):
        r = pt.route_mail(pt.Mail(from_email="x@agent.example.jp", received_at="2030-01-05T00:00:00+00:00", **kw), self.p, threads or {})
        return r.kind, r.how, r.roots or r.candidates

    def test_thread_url_address(self):
        self.assertEqual(self.route({"b": {"t1"}}, gmail_thread_id="t1"), ("property", "thread", ("b",)))
        self.assertEqual(self.route(body=f"こちら {URL} です"), ("property", "listing_url", ("a",)))
        self.assertEqual(self.route(body="所在地：別市北町3番4号", price_man=700.0), ("property", "address_price", ("b",)))

    def test_address_without_price_is_not_automatic(self):
        self.assertEqual(self.route(body="所在地：別市北町3番4号"), ("vendor", "candidates", ("b",)))

    def test_town_only_is_a_candidate(self):
        self.assertEqual(self.route(subject="見本市例町のお問い合わせありがとうございます"), ("vendor", "candidates", ("a",)))

    def test_passed_property_is_not_a_town_candidate(self):
        self.p.deals["a"]["status"] = "passed"
        self.assertEqual(self.route(subject="見本市例町の件"), ("vendor", "unknown", ()))

    def test_several_properties_are_split(self):
        body = f"{URL}\n別市北町3-4"
        self.assertEqual(self.route(body=body, price_man=700.0), ("split", "many", ("a", "b")))

    def test_old_thread_with_another_property_is_asked(self):
        self.assertEqual(self.route({"b": {"t1"}}, gmail_thread_id="t1", body=URL), ("vendor", "thread_vs_text", ("a", "b")))

    def test_unknown_has_no_candidates(self):
        self.assertEqual(self.route(subject="はじめまして"), ("vendor", "unknown", ()))

    def test_empty_thread_id_does_not_match(self):
        self.assertEqual(self.route({"b": {""}})[0], "vendor")

    def test_vendor_key(self):
        self.assertEqual(pt.vendor_key(pt.Mail(from_email="A <x@agent.example.jp>")), "v:domain:agent.example.jp")
        self.assertEqual(pt.vendor_key(pt.Mail(from_email="x@agent.example.jp", vendor_id="9")), "v:id:9")
        self.assertTrue(pt.vendor_key(pt.Mail(from_email="x@gmail.com")).startswith("v:addr:"))  # public-ok: 架空のフリーメール
        self.assertEqual(pt.vendor_key(pt.Mail()), "")


class Duplicate(Exception):
    code = "23505"


class FakeDB:
    """sync_meta だけの見本。key が主キー。追加のたびに時計が進む。"""

    def __init__(self):
        self.rows = {}
        self.clock = 0
        self.after_insert = None

    def table(self, name):
        assert name == "sync_meta"
        return FakeQuery(self)

    def put(self, key, value):
        if key in self.rows:
            raise Duplicate()
        self.clock += 1
        self.rows[key] = {"key": key, "value": value, "updated_at": f"2030-01-01T00:00:{self.clock:02d}+00:00"}


class FakeQuery:
    def __init__(self, db):
        self.db, self.op, self.arg, self.key = db, "select", None, ""

    def __getattr__(self, name):
        return lambda *a, **k: self

    def insert(self, row):
        self.op, self.arg = "insert", row
        return self

    def update(self, row):
        self.op, self.arg = "update", row
        return self

    def eq(self, _, key):
        self.key = key
        return self

    def execute(self):
        db = self.db
        if self.op == "insert":
            db.put(self.arg["key"], self.arg["value"])
            if db.after_insert:
                hook, db.after_insert = db.after_insert, None
                hook()
        elif self.op == "update":
            db.rows[self.key].update(self.arg)
        return SimpleNamespace(data=[dict(r) for r in db.rows.values()])


@ON
class SeatTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()

    def test_claim_post_then_reuse_by_alias(self):
        c = pt.claim_thread(self.db, "a", ["b"])
        self.assertEqual(c.status, "mine")
        pt.mark_posted(self.db, c.seat, channel_id="C", ts="1.2")
        for key, aliases in (("a", []), ("b", []), ("z", ["b"])):
            got = pt.claim_thread(self.db, key, aliases)
            self.assertEqual((got.status, got.seat.value["ts"]), ("existing", "1.2"))
        self.assertEqual(len(self.db.rows), 1)

    def test_second_runner_waits_while_first_is_posting(self):
        pt.claim_thread(self.db, "a")
        self.assertEqual(pt.claim_thread(self.db, "a").status, "busy")

    def test_race_on_the_same_key(self):
        value = json.dumps({"state": "posting", "aliases": []})
        with mock.patch.object(pt, "load_seats", side_effect=[[]]):
            self.db.put("purchase_thread:a", value)
            self.assertEqual(pt.claim_thread(self.db, "a").status, "busy")

    def test_race_with_another_representative_only_one_posts(self):
        # 取った直後に、別の代表 id で同じ物件の席が取られた。先に取った自分が立て、後の係は譲る
        late = []
        self.db.after_insert = lambda: late.append(pt.claim_thread(self.db, "b", ["a"]).status)
        self.assertEqual(pt.claim_thread(self.db, "a", ["b"]).status, "mine")
        self.assertEqual(late, ["busy"])

    def test_later_seat_yields_and_does_not_block(self):
        first = json.dumps({"state": "posting", "aliases": ["b"]})
        self.db.put("purchase_thread:a", first)
        real, calls = pt.load_seats, []

        def stale_once(sb):
            calls.append(1)
            return [] if len(calls) == 1 else real(sb)

        with mock.patch.object(pt, "load_seats", stale_once):
            self.assertEqual(pt.claim_thread(self.db, "b", ["a"]).status, "busy")
        self.assertEqual(json.loads(self.db.rows["purchase_thread:b"]["value"])["state"], "yielded")

    def test_two_posted_threads_are_a_conflict(self):
        for k, ts in (("a", "1"), ("b", "2")):
            self.db.put(f"purchase_thread:{k}", json.dumps({"state": "posted", "ts": ts, "aliases": []}))
        self.assertEqual(pt.claim_thread(self.db, "a", ["b"]).status, "conflict")

    def test_same_mail_once_per_thread(self):
        self.assertTrue(pt.claim_message(self.db, "<m1@example.com>", "a"))
        self.assertFalse(pt.claim_message(self.db, " m1@example.com ", "a"))
        self.assertTrue(pt.claim_message(self.db, "<m1@example.com>", "b"))  # 複数物件の振り分け
        self.assertFalse(pt.claim_message(self.db, "", "a"))
        self.assertNotIn("m1@example.com", "".join(self.db.rows))

    def test_other_db_errors_are_not_swallowed(self):
        with mock.patch.object(self.db, "put", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                pt.claim_message(self.db, "m", "a")

    def test_stuck_seat_is_reported_not_reposted(self):
        pt.claim_thread(self.db, "a")
        at = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(pt.stuck_seats(pt.load_seats(self.db), at + timedelta(minutes=5)), [])
        self.assertEqual(len(pt.stuck_seats(pt.load_seats(self.db), at + timedelta(hours=1))), 1)
        self.assertEqual(pt.claim_thread(self.db, "a").status, "busy")

    def test_nothing_is_written_while_channel_is_empty(self):
        with OFF:
            for f in (lambda: pt.claim_thread(self.db, "a"), lambda: pt.claim_message(self.db, "m", "a"),
                      lambda: pt.mark_posted(self.db, pt.Seat("k"), channel_id="C", ts="1")):
                self.assertRaises(pt.WritesOff, f)
        self.assertEqual(self.db.rows, {})


class MaskTest(unittest.TestCase):
    def test_numbers_near_key_words_are_hidden(self):
        for t in ("キーボックスの番号は１２３４です", "鍵は現地です\n\n番号：0-1-2-3", "暗証番号 A12B", "4567\nがダイヤルの番号です",
                  "Key Box: 12 34", "キーボックス 右に3、左に5", "キーボックス1234 時間は自由です", "暗証番号1234/56", "鍵は1205日曜から", "解錠用 https://lock.example.com/k/998877"):
            r = pt.mask_key_numbers(t)
            self.assertIn(pt.MASK_KEY, r.text, t)
            self.assertNotRegex(r.text, r"[0-9０-９]", t)

    def test_spelled_numbers_hide_the_whole_text(self):
        for t in ("暗証番号は一二三四です", "鍵の番号：ABCD", "ダイヤルは①②③の順", "キーボックスはABCDです", "キーボックスは十六です",
                  "キーボックスはＡＢＣＤです", "鍵は五です", "ダイヤルは右に三、左に五", "暗証番号 一・二・三・四", "キーボックス\nabcd",
                  "暗証番号はいちにさんよんです", "鍵の番号 AB12CD", "パスコードはXYZ", "カギはXYZ", "鍵はKです", "暗証番号は弐参"):
            r = pt.safe_text(t)
            self.assertTrue(r.hidden, t)
            self.assertEqual(r.text, pt.HIDDEN_TEXT)

    def test_date_price_room_and_phone_stay(self):
        t = "鍵の件は1月5日10:30、101号室、500万円、電話 03-0000-0000 へ"  # public-ok: 架空の電話番号
        self.assertEqual(pt.mask_key_numbers(t).text, t)

    def test_phone_or_time_shaped_key_numbers_are_hidden(self):
        for t in ("鍵の番号 01012345678", "鍵の番号 010-1234-5678", "暗証番号は12:34", "キーボックス：12/25"):  # public-ok: 架空の番号
            r = pt.safe_text(t)
            self.assertNotRegex(r.text, r"\d", t)

    def test_ordinary_words_near_a_key_do_not_hide_all(self):
        for t in ("鍵は一度お返しください", "鍵の件、PDF を添付します", "Key Box は玄関です", "鍵は2LDKの方です", "鍵は tanto@agent.example.jp へ連絡ください"):
            self.assertEqual(pt.mask_key_numbers(t), pt.SafeText(t), t)

    def test_text_without_key_words_is_untouched(self):
        for t in ("築1990年 土地123㎡ 番号4567", "フリーダイヤル 番号4567", "オートロック完備 駐車場10台"):
            self.assertEqual(pt.mask_key_numbers(t), pt.SafeText(t))


class PreviewTest(unittest.TestCase):
    def test_preview_counts_only_and_never_writes(self):
        rows = {
            "kurashift_re_deals": [deal("a", "見本市例町1-2", inquiry_status="awaiting_reply", sj={"listing_url": URL})],
            "triage_items": [
                {"id": "re-vendor-1", "subject": "秘密の題名", "original_body": URL, "from_email": "x@agent.example.jp",
                 "payload": {"message_id_header": "<m1>"}},
                {"id": "re-vendor-2", "subject": "鍵 1234", "original_body": "", "from_email": "x@agent.example.jp", "payload": {}},
            ],
        }

        class Q:
            def __init__(self, name):
                self.data = rows.get(name, [])

            def __getattr__(self, name):
                if name in ("insert", "update", "upsert", "delete"):
                    raise AssertionError("preview が書こうとした")
                return lambda *a, **k: self

            def execute(self):
                return SimpleNamespace(data=self.data)

        with OFF:
            out = pt.preview(SimpleNamespace(table=Q), days=30)
        self.assertEqual(out["kind"], {"property": 1, "vendor": 1})
        self.assertEqual((out["no_destination"], out["no_message_id"], out["writes"]), (0, 1, False))
        self.assertEqual(out["key_numbers"], {"as_is": 1, "masked": 1})
        self.assertNotIn("秘密", json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
