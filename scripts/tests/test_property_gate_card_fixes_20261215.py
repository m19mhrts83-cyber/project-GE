"""114 Bカードの崩れ4つの直し（2026-12-15 松野さん了承）。通信はしない。

1. 件名（新着物件：所在／駅／価格 利回り）から読み、調べ欄・ふるい線の目安・概要・表で同じ値を使う
2. 複数の物件のまとめメールは1物件として B に出さない（C）
3. 同じ物件の前の判断（見送り・問合せ済み）をカードの頭と「これまでのやり取り」に出す
4. 元メールの HTML の改行（<br>）を文字のまま載せない
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_114 as gate  # noqa: E402
import jarvis_property_gate_lib as lib  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402

CFG = {
    "enabled": True,
    "required": list(pc.DEFAULT_REQUIRED),
    "hold_when_insufficient": False,
    "non_listing_to_c": True,
    "hazard_radius_m": 250,
}
PORTAL_TITLE = "新着物件：見本県見本市／JR見本線見本／2,500万円 14.2％"
PORTAL_HTML = (
    "<html><head><style>body{color:#fff}</style></head><body>一棟売りマンション<br>\n"
    " 見本県見本市 ／ JR見本線 見本駅 徒歩23分<br><table><tr><td>価格/<br>利回り</td>"
    "<td>2,500万円 / 14.2％</td></tr><tr><td>住所</td><td>見本県見本市見本町2丁目24</td></tr>"
    "<tr><td>築年月</td><td>1967年3月（築59年）</td></tr><tr><td>建物</td><td>RC造 (総戸数 10戸)</td></tr>"
    "</table></body></html>"
)
BR_MAIL = (
    "<html><body>運営より物件紹介です<br>\n築11年の木造AP<br>\n所在地：見本県見本市見本岩戸<br>\n"
    "間取り：要確認<br>\n価格：7,000万円<br>\n想定年収：約667.1万円<br>\n</body></html>"
)


def deal(title: str, snippet: str = "", **kw) -> dict:
    sj = {"from": '"見本ポータル" <info@example.com>', "snippet": f"{title}\n{snippet}", "research_source": "orca"}
    sj.update(kw.pop("sj", {}))
    return {
        "id": "00000000-0000-0000-0000-0000000000bb",
        "title": title,
        "source": "mail_estate",
        "area": "見本",
        "structure": None,
        "price_man": None,
        "yield_pct": None,
        "match_score": 8.0,
        "inquiry_status": "none",
        "first_seen_at": "2026-12-10T04:00:00+00:00",
        "summary_json": sj,
        **kw,
    }


class SubjectTest(unittest.TestCase):
    def test_subject_pattern(self) -> None:
        f = pc.parse_subject_facts(PORTAL_TITLE)
        self.assertEqual(f["location"], "見本県見本市")
        self.assertEqual(f["station"], "JR見本線見本")
        self.assertEqual(pc.price_to_man(f["price"]), 2500.0)
        self.assertEqual(f["yield"], "14.2%")
        self.assertNotIn("yield", pc.parse_subject_facts("新着値下げ物件：見本県見本市／見本線見本／1,400万円"))
        self.assertEqual(pc.parse_subject_facts("物件のご紹介【見本ハイツ】"), {})

    def test_subject_only_fills_card_sieve_and_table(self) -> None:
        d = deal(PORTAL_TITLE, "<html><head><style>x{}</style></head><body>", price_man=2500.0)
        pre = pc.run_precheck(d, None, online=False, cfg=CFG)
        self.assertEqual(pre["facts"]["yield"], {"value": "14.2%", "source": "メールの件名"})
        self.assertEqual(pre["facts"]["location"]["value"], "見本県見本市")
        v = pc.view_deal(d, pre)
        self.assertEqual(v["yield_pct"], 14.2)
        self.assertFalse(any("表面利回り＝不明" in x for x in pre["sieve_view"]))
        tv = pc.compact(pre)["view"]
        self.assertEqual((tv["price_man"], tv["yield_pct"]), (2500.0, 14.2))
        self.assertIn("見本県見本市", tv["location"])
        text = lib.format_b_card(d, {"reason": "x", "listen": ""}, include_action_links=False, pre=pre)
        self.assertIn("利回り 表面 14.2%", text)
        self.assertIn("• 利回り：表面 14.2%", text)

    def test_number_only_yield_from_research_is_used_everywhere(self) -> None:
        f = {"value": 17.28, "basis": "掲載", "source_url": ""}
        d = deal("見本の物件", "価格：2,500万円", sj={"research_117": {"fields": {"yield_pct": f}}})
        pre = pc.run_precheck(d, None, online=False, cfg=CFG)
        self.assertEqual(pre["facts"]["yield"]["value"], "17.28%")
        self.assertEqual(pc.view_deal(d, pre)["yield_pct"], 17.28)
        self.assertFalse(any("表面利回り＝不明" in x for x in pre["sieve_view"]))

    def test_table_style_html_body(self) -> None:
        f = pc.parse_listing_facts(PORTAL_HTML)
        self.assertEqual(f["location"], "見本県見本市見本町2丁目24")
        self.assertEqual((f["price"], f["yield"]), ("2,500万円", "14.2%"))
        self.assertEqual(pc.built_year(f["built"]), 1967)
        self.assertIn("駅", f["station"])
        self.assertIn("一棟マンション", f["kind"])


class DigestTest(unittest.TestCase):
    def test_detect(self) -> None:
        self.assertTrue(pc.is_multi_listing_digest("値下げ＆新着物件（5件）：[見本県見本市他][一棟売りアパート他]"))
        self.assertFalse(pc.is_multi_listing_digest("新着物件（1件）：見本"))
        self.assertFalse(pc.is_multi_listing_digest(PORTAL_TITLE))

    def test_digest_goes_to_c_with_its_own_bucket(self) -> None:
        d = deal("値下げ＆新着物件（5件）：[見本県見本市他][一棟売りアパート他]", "", price_man=280.0, structure="戸建")
        with mock.patch.object(pc, "load_config", return_value=dict(CFG)), mock.patch.object(
            gate, "heal_handoff_status", return_value=None
        ), mock.patch(
            "jarvis_kurashift_re_inquiry_rules.evaluate_inquiry_candidate", return_value={"has_to": True}
        ), mock.patch.object(gate, "post_slack") as post:
            out = gate.process_deal(None, d, st={"deals": {}}, post=True, dry_run=True, force=False, run_a511=False)
        post.assert_not_called()
        self.assertIn("まとめメール", out["reason"])
        self.assertEqual(lib._c_reason_bucket(out["_c_pair"][1]), "まとめメール")

    def test_intro_form_is_never_digest(self) -> None:
        d = deal("物件紹介（3件）", "", sj={"kamiooya_intro": True})
        self.assertEqual(pc.mail_kind(d), pc.KIND_LISTING)


class HtmlTest(unittest.TestCase):
    def test_br_is_not_carried_into_values(self) -> None:
        d = deal("見本の紹介メール 見本岩戸AP 7000万円", BR_MAIL)
        pre = pc.run_precheck(d, None, online=False, cfg=CFG)
        lines = pc.card_sections(pre) + pc.compact(pre)["lines"]
        self.assertFalse(any("<br" in ln or "&lt;br" in ln for ln in lines), lines)
        self.assertEqual(pre["facts"]["location"]["value"], "見本県見本市見本岩戸")
        self.assertNotIn("layout", pre["facts"])  # 「要確認」は値にしない
        self.assertIn("築11年", pre["facts"]["built"]["value"])

    def test_decode_prefers_plain_and_falls_back_to_html(self) -> None:
        import base64

        def part(mime: str, text: str) -> dict:
            return {"mimeType": mime, "body": {"data": base64.urlsafe_b64encode(text.encode()).decode()}}

        html_only = {"mimeType": "multipart/alternative", "parts": [part("text/html", PORTAL_HTML)]}
        self.assertIn("見本町2丁目24", pc.decode_mail_body(html_only))
        self.assertNotIn("<td", pc.decode_mail_body(html_only))
        both = {"parts": [part("text/plain", "所在地：見本県見本市見本町1-2\n価格：980万円\n" * 3), part("text/html", "<p>別</p>")]}
        self.assertNotIn("別", pc.decode_mail_body(both))


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


class FakeSb:
    def __init__(self, deals, comm=None):
        self.deals, self.comm = deals, comm or []

    def table(self, name):
        return FakeQuery(self.deals)

    def rpc(self, name, params):
        return FakeQuery(self.comm)


PRIOR = {
    "id": "00000000-0000-0000-0000-0000000000cc",
    "title": "[Grok調査] 見本市 見本町苅安薬師480万",
    "status": "viewing",
    "price_man": 480.0,
    "inquiry_status": "none",
    "first_seen_at": "2026-11-30T02:02:17+00:00",
    "updated_at": "2026-11-30T02:07:30+00:00",
    "summary_json": {
        "grok": {
            "location": "見本県見本市見本町苅安字薬師10（地図と一致）",
            "listen_value": "見送り",
            "reason_line": "市街化調整区域、洪水3〜5m、旧耐震。",
        }
    },
}


class SamePropertyTest(unittest.TestCase):
    def test_town_key(self) -> None:
        self.assertEqual(pc.town_key("見本県見本市見本町苅安字薬師10"), ("見本町苅安", "見本町苅安薬師", "10"))
        self.assertEqual(pc.town_key("見本県見本市"), ("", "", ""))

    def test_prior_pass_is_found_and_flagged(self) -> None:
        lines, flag, tried, _ = pc.same_property_history(
            {"id": "x"}, FakeSb([PRIOR]), location="見本県見本市見本町苅安字薬師10", price_man=480.0
        )
        self.assertEqual(flag, "同じ物件は 11/30 に見送り済み")
        self.assertIn("見送り（ホークの調査）", lines[0])
        self.assertIn("市街化調整区域", lines[0])

    def test_other_property_in_same_town_is_not_matched(self) -> None:
        other = {**PRIOR, "price_man": 980.0, "summary_json": {"grok": {**PRIOR["summary_json"]["grok"], "location": "見本県見本市見本町苅安字別所3"}}}
        lines, flag, tried, _ = pc.same_property_history(
            {"id": "x"}, FakeSb([other]), location="見本県見本市見本町苅安字薬師10", price_man=480.0
        )
        self.assertEqual((lines, flag), ([], ""))
        self.assertTrue(any("見つからず" in t for t in tried))

    def test_inquired_and_owner_no(self) -> None:
        sent = {**PRIOR, "inquiry_status": "awaiting_reply", "summary_json": {"location": "見本県見本市見本町苅安薬師10", "inquiry_sent_at": "2026-12-04T01:00:00+00:00"}}
        _, flag, _, _ = pc.same_property_history({"id": "x"}, FakeSb([sent]), location="見本県見本市見本町苅安字薬師10", price_man=480.0)
        self.assertEqual(flag, "同じ物件は 12/04 に問合せ済み")
        no = {**PRIOR, "summary_json": {"location": "見本県見本市見本町苅安薬師10", "property_gate": {"decision": "no", "decided_at": "2026-12-14T03:00:00+00:00"}}}
        _, flag, _, _ = pc.same_property_history({"id": "x"}, FakeSb([no]), location="見本県見本市見本町苅安字薬師10", price_man=480.0)
        self.assertEqual(flag, "同じ物件は 12/14 に見送り済み")

    def test_read_failure_is_not_reported_as_none(self) -> None:
        class Boom(FakeSb):
            def table(self, name):
                raise RuntimeError("x")

        lines, flag, tried, _ = pc.same_property_history({"id": "x"}, Boom([]), location="見本県見本市見本町苅安字薬師10", price_man=480.0)
        self.assertEqual(lines, [])
        self.assertTrue(any("読めなかった" in t for t in tried))

    def test_flag_is_shown_right_under_the_title(self) -> None:
        mail = "物件名：見本町戸建て\n価格：480万円\n利回り：13.75％\n住所：見本県見本市見本町苅安字薬師10\n"
        d = deal("お問い合わせありがとうございます。見本不動産", mail)
        with mock.patch.object(pc, "history_lines", return_value=([], [])):
            pre = pc.run_precheck(d, FakeSb([PRIOR]), online=False, cfg=CFG)
        text = lib.format_b_card(d, {"reason": "x", "listen": ""}, include_action_links=False, pre=pre).split("\n")
        i = next(n for n, ln in enumerate(text) if ln.startswith("*お問い合わせ"))
        self.assertIn("同じ物件は 11/30 に見送り済み", text[i + 1])
        self.assertEqual(pc.compact(pre)["prior_flag"], "同じ物件は 11/30 に見送り済み")


if __name__ == "__main__":
    unittest.main()
