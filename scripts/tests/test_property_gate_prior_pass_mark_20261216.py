"""114 Bカードの「見送り済み」の印（アイテム481の続き・2026-12-16 松野さんの決定）。通信はしない。

見送り済みの同じ物件が業者の返信でまた来た時は、C のまとめ行に回さず Bカードのまま出し、
題名のすぐ下に「⚠️ 同じ物件は ○/○ に見送り済み」と、記録にある理由を1行出す。判断ページにも同じ印。
照合があいまい（町名の頭・価格だけ当たる、番地が食い違う）な時は印を付けない。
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
LOC = "見本県見本市見本町苅安字薬師10"
# 業者からの返信メール（件名は物件名を含まない）。本文に所在・価格がある
REPLY_MAIL = f"お世話になっております。\n物件名：見本町戸建て\n価格：480万円\n利回り：13.75％\n住所：{LOC}\n"

HAWK_PASS = {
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
OWNER_NO = {
    **HAWK_PASS,
    "id": "00000000-0000-0000-0000-0000000000dd",
    "title": "RE: 見本町苅安の物件（480万円）の件",
    "first_seen_at": "2026-12-04T02:37:18+00:00",
    "summary_json": {
        "location": "見本県見本市見本町苅安薬師10",
        "property_gate": {"decision": "no", "at": "2026-12-14T03:00:00+00:00"},
    },
}


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


class FakeSb:
    def __init__(self, deals):
        self.deals = deals

    def table(self, name):
        return FakeQuery(self.deals)

    def rpc(self, name, params):
        return FakeQuery([])


def reply_deal() -> dict:
    return {
        "id": "00000000-0000-0000-0000-0000000000bb",
        "title": "ホームページよりお問い合わせありがとうございます。見本不動産",
        "source": "mail_admin",
        "area": "見本",
        "structure": "戸建",
        "price_man": 480.0,
        "yield_pct": None,
        "match_score": 9.0,
        "inquiry_status": "none",
        "first_seen_at": "2026-12-15T02:00:00+00:00",
        "summary_json": {"from": "<soga@example.com>", "snippet": REPLY_MAIL, "research_source": "orca"},
    }


def precheck(rows: list[dict]) -> dict:
    with mock.patch.object(pc, "history_lines", return_value=([], [])):
        return pc.run_precheck(reply_deal(), FakeSb(rows), online=False, cfg=CFG)


def card_lines(pre: dict) -> list[str]:
    return lib.format_b_card(reply_deal(), {"reason": "x", "listen": ""}, include_action_links=False, pre=pre).split("\n")


def title_index(lines: list[str]) -> int:
    return next(n for n, ln in enumerate(lines) if ln.startswith("*ホームページより"))


class PriorPassMarkTest(unittest.TestCase):
    def test_passed_property_comes_back_marked_with_date_and_reason(self) -> None:
        pre = precheck([HAWK_PASS])
        lines = card_lines(pre)
        i = title_index(lines)
        self.assertIn("⚠️ *同じ物件は 11/30 に見送り済み*（ホークの調査）", lines[i + 1])
        self.assertIn("前の理由：市街化調整区域", lines[i + 2])
        self.assertTrue(lines[0].startswith("【114・物件一次判定】Bレーン"))
        c = pc.compact(pre)
        self.assertEqual(c["prior_flag"], "同じ物件は 11/30 に見送り済み")
        self.assertEqual(c["prior_who"], "ホークの調査")
        self.assertIn("市街化調整区域", c["prior_reason"])
        self.assertTrue(any("Bカードのまま出しています" in ln for ln in c["lines"]))

    def test_owner_no_wins_over_hawk(self) -> None:
        pre = precheck([OWNER_NO, HAWK_PASS])
        self.assertEqual(pre["prior_flag"], "同じ物件は 12/14 に見送り済み")
        self.assertEqual(pre["prior"]["who"], "本人の No")

    def test_no_prior_pass_has_no_mark(self) -> None:
        pre = precheck([])
        self.assertEqual(pre["prior_flag"], "")
        self.assertFalse(any("見送り済み" in ln for ln in card_lines(pre)))
        self.assertEqual(pc.compact(pre)["prior_reason"], "")

    def test_ambiguous_match_gets_no_mark(self) -> None:
        # 同じ町・同じ価格でも番地が違う → 別の物件かもしれないので印は付けない
        other_lot = {**HAWK_PASS, "summary_json": {"grok": {**HAWK_PASS["summary_json"]["grok"], "location": "見本県見本市見本町苅安字薬師27"}}}
        # 町名の頭だけ・価格だけで当たる（字が書かれていない）→ 印は付けない
        town_head_only = {**HAWK_PASS, "title": "[Grok調査] 見本町苅安 480万", "summary_json": {"grok": {**HAWK_PASS["summary_json"]["grok"], "location": "見本県見本市見本町苅安"}}}
        for row in (other_lot, town_head_only):
            pre = precheck([row])
            self.assertEqual(pre["prior_flag"], "", row["summary_json"])
            self.assertFalse(any("見送り済み" in ln for ln in card_lines(pre)))
            self.assertTrue(any("似た物件（同じ物件か確かめられず）" in ln for ln in pre["history"]))
        # 番地まで一致すれば価格が無くても同じ物件として印を付ける
        no_price = {**HAWK_PASS, "price_man": None}
        _, flag, _, prior = pc.same_property_history({"id": "x"}, FakeSb([no_price]), location=LOC, price_man=None)
        self.assertEqual(flag, "同じ物件は 11/30 に見送り済み")
        self.assertEqual(prior["who"], "ホークの調査")

    def test_pass_candidate_or_hold_is_not_marked(self) -> None:
        cand = {**HAWK_PASS, "summary_json": {"grok": {**HAWK_PASS["summary_json"]["grok"], "listen_value": "見送り候補"}}}
        _, flag, _, _ = pc.same_property_history({"id": "x"}, FakeSb([cand]), location=LOC, price_man=480.0)
        self.assertEqual(flag, "")

    def test_marked_card_stays_b_even_when_hold_setting_is_on(self) -> None:
        d = reply_deal()
        cfg = {**CFG, "hold_when_insufficient": True}
        real = pc.run_precheck
        with mock.patch.object(pc, "load_config", return_value=cfg), mock.patch.object(
            pc, "history_lines", return_value=([], [])
        ), mock.patch.object(gate, "heal_handoff_status", return_value=None), mock.patch.object(
            gate, "classify_lane", return_value={"lane": "B", "reason": "117代行（source=orca）は人ゲート"}
        ), mock.patch.object(gate, "prefer_url_buttons", return_value=True), mock.patch.object(
            pc, "run_precheck", side_effect=lambda deal, sb, cfg=None: real(deal, sb, online=False, cfg=cfg)
        ):
            out = gate.process_deal(
                FakeSb([HAWK_PASS]), d, st={"deals": {}}, post=False, dry_run=True, force=False,
                run_a511=False, precheck_preview=True,
            )
        self.assertEqual(out["lane"], "B")
        self.assertNotIn("_c_pair", out)
        self.assertIn("同じ物件は 11/30 に見送り済み", out["preview"])


if __name__ == "__main__":
    unittest.main()
