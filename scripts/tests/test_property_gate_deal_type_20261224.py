"""114 Bカードと判断ページに「取引態様」の欄を足す（2026-12-24 松野さん「元付との調整のほうが確度高い」・アイテム481）。

1. 値は 売主／専任媒介／専属専任媒介／一般媒介／仲介（区分不明）／未記載 のどれか。元メール・掲載ページの見出し付きの欄から読む
2. 専任・専属専任・売主は「元付（確度高）」、一般・仲介は「元付を探す」
3. 取れなければ「未記載」と、何を見て取れなかったか
4. 見出しの無い文の「売主との直接交渉は禁止」「売主による測量」などは拾わない
通信はしない。業者名・物件名・金額は見本の物だけ。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_property_gate_lib as lib  # noqa: E402
import jarvis_property_gate_precheck as pc  # noqa: E402

CFG = {
    "enabled": True,
    "required": list(pc.DEFAULT_REQUIRED),
    "hold_when_insufficient": False,
    "non_listing_to_c": True,
    "hazard_radius_m": 250,
}
TITLE = "新着物件：見本県見本市／JR見本線見本／2,800万円 8.0％"
LISTING = "https://www.example-portal.jp/pp2/t/mihon/mihon-shi/re_99999zzz/"


def mail(extra: str = "", url: bool = True) -> str:
    return (
        "物件種別   ：一棟売りアパート\n"
        "価格/利回り：2,800万円／8.0％\n"
        "住所       ：見本県見本市見本町12-3\n"
        "築年月     ：2005年4月\n"
        f"{extra}\n"
        + (f"{LISTING}\n" if url else "")
        + "尚、売主との直接交渉は【禁止】します。\n"
    )


PAGE_TABLE = (
    "<html><body><table>"
    "<tr><th>価格</th><td>2,800 万円</td></tr>"
    "<tr><th>取引態様</th><td>仲介</td></tr>"
    "<tr><th>直前の更新日</th><td>2026年 12月 16日</td></tr>"
    "</table><p>*売主契約不適合責任免責 *売主による確定測量実施せず</p>"
    "<p>業務内容 不動産仲介業</p></body></html>"
)
PAGE_NONE = "<html><body><div>価格</div><div>2,800 万円</div><p>売主による確定測量実施せず</p></body></html>"


class _Resp:
    def __init__(self, text: str, status: int = 200) -> None:
        self.text, self.status_code, self.url = text, status, LISTING


def getter_of(html: str, status: int = 200):
    def get(url, **kw):  # noqa: ANN001
        return _Resp(html, status)

    return get


def deal() -> dict:
    return {
        "id": "00000000-0000-0000-0000-0000000000dd",
        "title": TITLE,
        "source": "mail_estate",
        "area": "見本",
        "structure": None,
        "price_man": 2800.0,
        "yield_pct": None,
        "match_score": 7.5,
        "inquiry_status": "none",
        "first_seen_at": "2026-12-10T04:00:00+00:00",
        "summary_json": {"from": '"見本ポータル" <info@example.com>', "snippet": TITLE, "research_source": "orca"},
    }


def run(mail_text: str | None, *, getter=None) -> dict:
    return pc.run_precheck(deal(), None, online=getter is not None, cfg=CFG, mail_text=mail_text, getter=getter)


class NormalizeTest(unittest.TestCase):
    def test_kinds(self) -> None:
        for raw, want in (
            ("売主", "売主"),
            ("売主（当社）", "売主"),
            ("専任媒介", "専任媒介"),
            ("媒介（専任）", "専任媒介"),
            ("専属専任媒介契約", "専属専任媒介"),
            ("一般媒介", "一般媒介"),
            ("一般", "一般媒介"),
            ("仲介", "仲介（区分不明）"),
            ("媒介", "仲介（区分不明）"),
            ("代理", "仲介（区分不明）"),
            ("売買", ""),
            ("", ""),
        ):
            self.assertEqual(pc.deal_type_of(raw), want, raw)

    def test_values_are_the_six(self) -> None:
        self.assertEqual(
            set(pc.DEAL_TYPES), {"売主", "専任媒介", "専属専任媒介", "一般媒介", "仲介（区分不明）", "未記載"}
        )

    def test_marks(self) -> None:
        for v in ("売主", "専任媒介", "専属専任媒介"):
            self.assertEqual(pc.DEAL_TYPE_MARK[v], "元付（確度高）")
        for v in ("一般媒介", "仲介（区分不明）"):
            self.assertEqual(pc.DEAL_TYPE_MARK[v], "元付を探す")
        self.assertNotIn("未記載", pc.DEAL_TYPE_MARK)

    def test_free_text_only_clear_words(self) -> None:
        self.assertEqual(pc.deal_type_free("本物件は当社売主です。"), "売主")
        self.assertEqual(pc.deal_type_free("専任媒介にて預かっております"), "専任媒介")
        self.assertEqual(pc.deal_type_free("専属専任媒介の物件"), "専属専任媒介")
        self.assertEqual(pc.deal_type_free("売主との直接交渉は禁止。売主による測量なし。仲介手数料"), "")


class PrecheckTest(unittest.TestCase):
    def test_mail_label_space(self) -> None:
        pre = run(mail("◆その他\n取引態様 一般媒介"))
        dt = pre["deal_type"]
        self.assertEqual(dt["value"], "一般媒介")
        self.assertEqual(dt["mark"], "元付を探す")
        self.assertEqual(dt["source"], "元メールの本文")

    def test_mail_label_colon_senzoku(self) -> None:
        dt = run(mail("取引態様：専属専任媒介"))["deal_type"]
        self.assertEqual((dt["value"], dt["mark"]), ("専属専任媒介", "元付（確度高）"))

    def test_raw_kept_when_differs(self) -> None:
        dt = run(mail("取引態様：媒介（専任）"))["deal_type"]
        self.assertEqual(dt["value"], "専任媒介")
        self.assertEqual(dt["raw"], "媒介(専任)")
        line = [x for x in pc.card_sections(run(mail("取引態様：媒介（専任）"))) if x.startswith("• 取引態様")][0]
        self.assertIn("表記「媒介(専任)」", line)

    def test_portal_table_on_page(self) -> None:
        pre = run(mail(), getter=getter_of(PAGE_TABLE))
        dt = pre["deal_type"]
        self.assertEqual((dt["value"], dt["mark"], dt["source"]), ("仲介（区分不明）", "元付を探す", "掲載ページ（公開）"))

    def test_mail_wins_over_page(self) -> None:
        dt = run(mail("取引態様：専任媒介"), getter=getter_of(PAGE_TABLE))["deal_type"]
        self.assertEqual(dt["value"], "専任媒介")

    def test_free_text_seller(self) -> None:
        dt = run(mail("本物件は弊社売主のため仲介手数料不要です。"))["deal_type"]
        self.assertEqual((dt["value"], dt["mark"]), ("売主", "元付（確度高）"))
        self.assertIn("見出しなし", dt["source"])

    def test_not_seller_from_noise(self) -> None:
        dt = run(mail(), getter=getter_of(PAGE_NONE))["deal_type"]
        self.assertEqual(dt["value"], "未記載")
        self.assertNotIn("mark", dt)
        self.assertIn("元メールの本文", dt["note"])
        self.assertIn("掲載ページ", dt["note"])

    def test_missing_says_what_was_seen(self) -> None:
        dt = run(mail(url=False))["deal_type"]
        self.assertEqual(dt["value"], "未記載")
        self.assertIn("掲載URLが無い", dt["note"])
        dt = run(mail(), getter=getter_of("", 403))["deal_type"]
        self.assertIn("掲載ページは読めなかった", dt["note"])
        dt = run(None)["deal_type"]  # 全文が読めない（通信なし）
        self.assertIn("冒頭500字", dt["note"])


class CardTest(unittest.TestCase):
    def test_card_header_and_section(self) -> None:
        pre = run(mail("取引態様：専任媒介"))
        text = lib.format_b_card(deal(), {"reason": "見本", "listen": ""}, include_action_links=False, pre=pre)
        lines = text.split("\n")
        i = lines.index("*取引態様*　専任媒介 → 元付（確度高）")
        self.assertTrue(lines[i - 1].startswith("*ハザード*"))  # 判断軸・ハザードの下に1行
        self.assertIn("• 取引態様：専任媒介 → 元付（確度高）〔元メールの本文〕", lines)

    def test_card_missing_short_header(self) -> None:
        pre = run(mail(url=False))
        text = lib.format_b_card(deal(), {"reason": "見本", "listen": ""}, include_action_links=False, pre=pre)
        self.assertIn("*取引態様*　未記載（見た所は下の調べ欄）", text)
        self.assertTrue(any(x.startswith("• 取引態様：未記載（元メールの本文") for x in text.split("\n")))

    def test_card_shape_kept(self) -> None:
        """前の直し（#1110/#1125/#1116）の形：見出し・判断軸・ハザード・調べ欄・判断の節の順は変えない。"""
        pre = run(mail("取引態様：一般媒介"))
        text = lib.format_b_card(deal(), {"reason": "見本", "listen": ""}, include_action_links=False, pre=pre)
        order = ["【114・物件一次判定】", "*判断軸*", "*ハザード*", "*取引態様*", "*■ 最低限の調べ", "*■ 判断*"]
        pos = [text.index(x) for x in order]
        self.assertEqual(pos, sorted(pos))

    def test_no_pre_no_line(self) -> None:
        text = lib.format_b_card(deal(), {"reason": "見本", "listen": ""}, include_action_links=False)
        self.assertNotIn("取引態様", text)

    def test_page_view(self) -> None:
        v = pc.compact(run(mail("取引態様 売主")))["view"]
        self.assertEqual(
            (v["deal_type"], v["deal_type_mark"], v["deal_type_source"]), ("売主", "元付（確度高）", "元メールの本文")
        )
        v = pc.compact(run(mail(url=False)))["view"]
        self.assertEqual(v["deal_type"], "未記載")
        self.assertIn("掲載URLが無い", v["deal_type_note"])
        self.assertNotIn("deal_type_mark", v)


if __name__ == "__main__":
    unittest.main()
