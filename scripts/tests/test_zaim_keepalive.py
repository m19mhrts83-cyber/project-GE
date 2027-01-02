#!/usr/bin/env python3
"""Zaim 先回りの更新（アイテム822 段2）のテスト。架空の口座だけ。ネット・ブラウザ・Zaim・銀行には出ない。

- select_keepalive の全部の理由・上限・古い順・非公開の上書き（match・label・private_only）
- 続けて進まなかった回数と、3回で止める（再ログイン台帳の stop＋依頼の行）
- --keepalive の流れ（偽の画面の写しと偽の押す操作で、押す・押さない・--list・止めスイッチ）
- 本物の名簿 YAML の約束（12口座・人名なし・既定は無効）
"""
from __future__ import annotations

import importlib
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_zaim_bank_sync_check as chk  # noqa: E402
import jarvis_zaim_online_accounts as zo  # noqa: E402

JST = zo.JST


def private_person_names() -> list[str]:
    """名前が載っていないことを確かめるための、非公開の上書きファイルから読んだ名前（口座R1〜R3の表示名のかっこの中）。
    この名前をテストのソースに書かない。ファイルが無い環境（GHA など）では空（その確認は飛ばす）。"""
    for base in (REPO, Path.home() / "git-repos"):
        p = base / ".jarvis_state" / "zaim_bank_sync_watch.private.json"
        try:
            labels = json.loads(p.read_text(encoding="utf-8")).get("label") or {}
        except (OSError, ValueError, AttributeError):
            continue
        names = []
        for aid, text in labels.items():
            m = re.search(r"[（(]([^）)]+)[）)]", str(text))
            if str(aid).startswith("bank_r") and m:
                names.append(m.group(1))
        if names:
            return names
    return []


NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=JST)
OLD = "2026-12-20T10:00:00+0900"  # 11日前
FRESH = "2026-12-30T10:00:00+0900"  # 1日前


def row(website, account="", last=OLD, **kw):
    base = {
        "website": website, "account": account, "last_updated": last, "auto_unsupported": False, "notice": None,
        "group": "3日以内に更新予定", "periodic_only": False, "link_broken": False, "processing": False,
    }
    base.update(kw)
    return base


def acc(aid, match, **kw):
    base = {"id": aid, "label": aid.upper(), "match": match, "keepalive_days": 3, "link_method": "api"}
    base.update(kw)
    return base


def cfg(*accounts, **kw):
    return {"auto_update_cooldown_hours": 20, "keepalive": {"enabled": True}, "accounts": list(accounts), **kw}


def pick(accounts, c, auto=None, gate=None, now=NOW):
    press, held = zo.select_keepalive(accounts, c, now, auto or {}, gate=gate)
    return [p["id"] for p in press], {h["id"]: h["reason"] for h in held}


class SelectTests(unittest.TestCase):
    def test_old_clear_row_is_pressed(self):
        ids, held = pick([row("甲銀行", "甲 本店")], cfg(acc("a1", "甲銀行")))
        self.assertEqual((ids, held), (["a1"], {}))

    def test_age_threshold(self):
        c = cfg(acc("a1", "甲銀行"))
        self.assertEqual(pick([row("甲銀行", last=FRESH)], c), ([], {"a1": "fresh"}))
        two_days = (NOW - timedelta(days=2, hours=23)).strftime("%Y-%m-%dT%H:%M:%S%z")
        self.assertEqual(pick([row("甲銀行", last=two_days)], c), ([], {"a1": "fresh"}))
        three_days = (NOW - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S%z")
        self.assertEqual(pick([row("甲銀行", last=three_days)], c)[0], ["a1"])

    def test_accounts_without_keepalive_days_are_not_evaluated(self):
        c = cfg({"id": "n1", "match": "甲銀行"}, acc("a1", "乙銀行"))
        ids, held = pick([row("甲銀行"), row("乙銀行")], c)
        self.assertEqual((ids, held), (["a1"], {}))

    def test_not_target(self):
        c = cfg(
            acc("off", "甲銀行", automation=False),
            acc("off2", "乙銀行", automation="off"),
            acc("unl", "丙銀行", unlinkable=True),
            acc("zero", "丁銀行", keepalive_days=0),
            acc("bad", "戊銀行", keepalive_days="abc"),
        )
        rows = [row(n) for n in ("甲銀行", "乙銀行", "丙銀行", "丁銀行", "戊銀行")]
        self.assertEqual(pick(rows, c), ([], {k: "not_target" for k in ("off", "off2", "unl", "zero", "bad")}))

    def test_question_site_is_left_to_its_own_flow(self):
        c = cfg(acc("card", "カードQ"), question_auto=[{"id": "card", "website": "カードQ"}])
        self.assertEqual(pick([row("カードQ")], c), ([], {"card": "question_site"}))

    def test_row_must_be_exactly_one(self):
        c = cfg(acc("a1", "甲銀行"))
        self.assertEqual(pick([], c), ([], {"a1": "row_not_single"}))
        two = [row("甲銀行", "甲 本店"), row("甲銀行", "甲 支店")]
        self.assertEqual(pick(two, c), ([], {"a1": "row_not_single"}))  # match_online_account なら新しい方を選んでしまう形

    def test_private_only_without_override_has_no_needle(self):
        c = cfg({"id": "bank_x", "label": "API銀行（口座X）", "private_only": True, "keepalive_days": 3})
        self.assertEqual(pick([row("甲銀行")], c), ([], {"bank_x": "row_not_single"}))

    def test_online_match_wins_over_match(self):
        c = cfg(acc("a1", "甲銀行", online_match=["乙銀行"]))
        self.assertEqual(pick([row("乙銀行")], c)[0], ["a1"])
        self.assertEqual(pick([row("甲銀行")], c), ([], {"a1": "row_not_single"}))

    def test_same_row_is_not_pressed_twice(self):
        c = cfg(acc("a1", "甲銀行"), acc("a2", "甲銀行"))
        self.assertEqual(pick([row("甲銀行")], c), (["a1"], {"a2": "row_shared"}))

    def test_row_states(self):
        c = cfg(*(acc(f"a{i}", n) for i, n in enumerate(("甲", "乙", "丙", "丁", "戊", "己", "庚"))))
        rows = [
            row("甲", processing=True), row("乙", periodic_only=True), row("丙", auto_unsupported=True),
            row("丁", notice="ログインの有効期限が切れました"), row("戊", link_broken=True),
            row("己", group="更新再開の操作待ち"), row("庚", last=None),
        ]
        self.assertEqual(
            pick(rows, c),
            ([], {"a0": "in_progress", "a1": "no_button", "a2": "manual_only", "a3": "notice", "a4": "notice",
                  "a5": "notice", "a6": "no_last_updated"}),
        )

    def test_cooldown_shared_with_from_stale(self):
        c = cfg(acc("a1", "★甲銀行"), acc("a2", "乙銀行"))
        recent = (NOW - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%S%z")
        long_ago = (NOW - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%S%z")
        auto = {"attempts": {"★甲銀行": {"at": recent}, "a2": {"at": long_ago}}}  # --from-stale は match の名前で残す
        self.assertEqual(pick([row("甲銀行"), row("乙銀行")], c, auto), (["a2"], {"a1": "cooldown"}))
        self.assertEqual(pick([row("甲銀行")], cfg(acc("a1", "★甲銀行")), {"attempts": {"a1": {"at": recent}}})[1], {"a1": "cooldown"})

    def test_ledger_gate_reasons(self):
        c = cfg(acc("a1", "甲銀行"), acc("a2", "乙銀行"), acc("a3", "丙銀行"))
        why = {"a1": "night", "a2": "stopped", "a3": ""}
        got = pick([row("甲銀行"), row("乙銀行"), row("丙銀行")], c, gate=lambda sid: why[sid])
        self.assertEqual(got, (["a3"], {"a1": "night", "a2": "stopped"}))

    def test_limit_and_oldest_first(self):
        accounts = [row(f"銀行{n}", last=f"2026-12-{day:02d}T10:00:00+0900") for n, day in zip("ABCD", (25, 20, 22, 18))]
        c = cfg(*(acc(f"x{n}", f"銀行{n}") for n in "ABCD"), keepalive={"enabled": True, "max_press_per_run": 2})
        ids, held = pick(accounts, c)
        self.assertEqual(ids, ["xD", "xB"])  # 古い順に2件
        self.assertEqual(held, {"xC": "over_limit", "xA": "over_limit"})

    def test_private_hold_is_not_pressed(self):
        c = cfg(acc("a1", "甲銀行", _private_hold="pending_reconsent"), acc("a2", "乙銀行"))
        self.assertEqual(pick([row("甲銀行"), row("乙銀行")], c), (["a2"], {"a1": "pending_reconsent"}))

    def test_only_ids(self):
        c = cfg(acc("a1", "甲銀行"), acc("a2", "乙銀行"), keepalive={"enabled": True, "only_ids": ["a2"]})
        self.assertEqual(pick([row("甲銀行"), row("乙銀行")], c), (["a2"], {"a1": "not_allowed"}))

    def test_night_hours_via_the_real_ledger(self):
        night = datetime(2026, 12, 31, 23, 0, tzinfo=JST)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": tmp}):
            gate = lambda sid: (lambda d: "" if d.ok else d.reason)(ledger.check(sid, now=night, daily_limit=1))  # noqa: E731
            self.assertEqual(pick([row("甲銀行")], cfg(acc("a1", "甲銀行")), gate=gate, now=night), ([], {"a1": "night"}))

    def test_settings_defaults_and_bad_types(self):
        self.assertEqual(zo.keepalive_settings({})["enabled"], False)
        self.assertEqual(zo.keepalive_settings({"keepalive": "yes"})["max_press_per_run"], 6)
        st = zo.keepalive_settings({"keepalive": {"enabled": "true", "max_press_per_run": 0, "stop_after_no_progress": True}})
        self.assertEqual((st["enabled"], st["max_press_per_run"], st["stop_after_no_progress"]), (False, 6, 3))
        self.assertEqual(zo.keepalive_settings({"keepalive": {"enabled": True, "only_ids": ["a", "", 3]}})["only_ids"], ["a", "3"])


class ProgressTests(unittest.TestCase):
    def run_days(self, states):
        auto: dict = {}
        stops_by_day = []
        for i, st in enumerate(states):
            auto, stops = zo.keepalive_progress(auto, {"a1": st}, day=f"2026-12-{10 + i:02d}", stop_after=3)
            stops_by_day.append(stops)
        return auto, stops_by_day

    def test_three_in_a_row_stops_and_resets(self):
        auto, stops = self.run_days(["pending", "pending", "pending", "pending"])
        self.assertEqual(stops, [[], [], ["a1"], []])
        self.assertEqual(auto["keepalive"]["a1"]["no_progress"], 1)  # 止めた後は数え直し

    def test_updated_resets(self):
        auto, stops = self.run_days(["pending", "pending", "updated", "pending", "pending"])
        self.assertEqual(stops, [[]] * 5)
        self.assertEqual(auto["keepalive"]["a1"]["no_progress"], 2)

    def test_same_day_counts_once_and_no_menu_counts(self):
        auto, _ = zo.keepalive_progress({}, {"a1": "pending"}, day="2026-12-10", stop_after=3)
        auto, _ = zo.keepalive_progress(auto, {"a1": "pending"}, day="2026-12-10", stop_after=3)
        self.assertEqual(auto["keepalive"]["a1"]["no_progress"], 1)
        auto, _ = zo.keepalive_progress(auto, {"a1": "no_menu"}, day="2026-12-11", stop_after=3)
        self.assertEqual(auto["keepalive"]["a1"]["no_progress"], 2)

    def test_needs_human_is_not_counted(self):
        auto, stops = self.run_days(["needs_human"] * 5)
        self.assertEqual(stops, [[]] * 5)
        self.assertEqual(auto["keepalive"]["a1"]["no_progress"], 0)

    def test_other_keys_are_kept(self):
        auto, _ = zo.keepalive_progress({"attempts": {"x": {"at": "t"}}}, {"a1": "updated"}, day="2026-12-10", stop_after=3)
        self.assertEqual(auto["attempts"], {"x": {"at": "t"}})


# ---------------------------------------------------------------- 非公開の上書き・判定の外し方


class PrivateOverrideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def cfg(self):
        return {
            "keepalive": {"enabled": False, "max_press_per_run": 6},
            "accounts": [
                {"id": "bank_x", "label": "API銀行（口座X）", "private_only": True, "keepalive_days": 3},
                {"id": "pub", "label": "公開の銀行", "match": "★公開銀行", "keepalive_days": 3},
            ],
        }

    def write(self, data):
        p = self.dir / "private.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def test_match_label_online_match_and_keepalive_are_layered(self):
        c = chk.apply_private_matches(
            self.cfg(),
            self.write({
                "online_match": {"bank_x": ["架空の画面名"], "nope": ["x"]},
                "match": {"bank_x": "★架空のCSV名"},
                "label": {"bank_x": "架空の表示名", "pub": "別の表示名"},
                "keepalive": {"enabled": True, "only_ids": ["bank_x"]},
            }),
        )
        x, pub = c["accounts"]
        self.assertEqual((x["online_match"], x["match"], x["label"]), (["架空の画面名"], "★架空のCSV名", "架空の表示名"))
        self.assertTrue(x["_private_applied"])
        self.assertEqual(pub["label"], "別の表示名")
        self.assertNotIn("_private_applied", pub)  # label だけでは「名前の結び付け」とは数えない
        self.assertEqual(c["keepalive"], {"enabled": True, "max_press_per_run": 6, "only_ids": ["bank_x"]})
        self.assertFalse(chk.is_private_unresolved(x))

    def test_hold_marks_the_account_with_a_safe_reason_word(self):
        c = chk.apply_private_matches(
            self.cfg(), self.write({"hold": {"bank_x": "pending_reconsent", "pub": "自由な文は受けない", "nope": "x"}})
        )
        x, pub = c["accounts"]
        self.assertEqual(x["_private_hold"], "pending_reconsent")
        self.assertEqual(pub["_private_hold"], "pending_reconsent")  # 語でなければ既定の語に直す
        self.assertEqual(chk.hold_reason("Re_Consent"), "re_consent")
        self.assertEqual(chk.hold_reason(None), "pending_reconsent")

    def test_held_account_is_out_of_stale_and_notifications_but_listed(self):
        """同意し直し待ちの口座は stale・missing に出さない（Todoist の知らせの材料にならない）。理由つきで別に控える。"""
        csv_dir = self.dir / "csv"
        (csv_dir / "2026年度").mkdir(parents=True)
        (csv_dir / "2026年度" / "Zaim.2026年度.csv").write_text("日付,支払元,入金先\n2026-12-30,★公開銀行,-\n", encoding="utf-8")
        online = ([row("架空の画面名", "架空の口座", last="2026-12-01T10:00:00+0900")], NOW, {"status": "ok"})
        data = {"online_match": {"bank_x": ["架空の画面名"]}}
        c = chk.apply_private_matches(self.cfg(), self.write(data))
        c["csv_base_dir"] = str(csv_dir)
        self.assertEqual([r["id"] for r in chk.evaluate(c, 2026, online)["stale"]], ["bank_x"])  # 印が無ければ stale
        data["hold"] = {"bank_x": "pending_reconsent"}
        c = chk.apply_private_matches(self.cfg(), self.write(data))
        c["csv_base_dir"] = str(csv_dir)
        res = chk.evaluate(c, 2026, online)
        self.assertEqual((res["stale"], res["missing"], res["reconsent_wait"]), ([], [], ["bank_x"]))
        self.assertEqual([r["id"] for r in res["ok"]], ["pub"])

    def test_unreadable_override_changes_nothing(self):
        before = self.cfg()
        for text in ("{", "[]", '{"online_match": 5}'):
            (self.dir / "p.json").write_text(text, encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                got = chk.apply_private_matches(self.cfg(), self.dir / "p.json")
            self.assertEqual(got, before)
        self.assertEqual(chk.apply_private_matches(self.cfg(), self.dir / "none.json"), before)
        self.assertTrue(chk.is_private_unresolved(before["accounts"][0]))
        self.assertFalse(chk.is_private_unresolved(before["accounts"][1]))

    def test_private_only_without_override_is_not_judged(self):
        """GHA のように上書きが読めない環境で、名前の無い口座を「未検出」にしない。重なれば普通に判定する。"""
        csv_dir = self.dir / "csv"
        (csv_dir / "2026年度").mkdir(parents=True)
        (csv_dir / "2026年度" / "Zaim.2026年度.csv").write_text(
            "日付,支払元,入金先\n2026-12-30,★公開銀行,-\n", encoding="utf-8"
        )
        online = ([row("架空の画面名", "架空の口座", last="2026-12-30T10:00:00+0900")], NOW, {"status": "ok"})

        def run(c):
            c["csv_base_dir"] = str(csv_dir)
            return chk.evaluate(c, 2026, online)

        res = run(self.cfg())
        self.assertEqual(res["private_skipped"], ["bank_x"])
        self.assertEqual([r["id"] for r in res["missing"]], [])
        self.assertEqual([r["id"] for r in res["ok"]], ["pub"])
        c = chk.apply_private_matches(self.cfg(), self.write({"online_match": {"bank_x": ["架空の画面名"]}}))
        res = run(c)
        self.assertEqual(res["private_skipped"], [])
        self.assertEqual(sorted(r["id"] for r in res["ok"]), ["bank_x", "pub"])


# ---------------------------------------------------------------- 本物の名簿 YAML の約束


class ShippedConfigTests(unittest.TestCase):
    CFG = yaml.safe_load((REPO / "config" / "zaim_bank_sync_watch.yaml").read_text(encoding="utf-8"))
    SRC = (REPO / "config" / "zaim_bank_sync_watch.yaml").read_text(encoding="utf-8")

    def targets(self):
        return [a for a in self.CFG["accounts"] if a.get("keepalive_days")]

    def test_twelve_targets_and_defaults(self):
        self.assertEqual(len(self.targets()), 12)
        self.assertTrue(all(a["keepalive_days"] == 3 for a in self.targets()))
        ids = [a["id"] for a in self.CFG["accounts"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_disabled_until_approved(self):
        self.assertEqual(self.CFG["keepalive"], {"enabled": False, "max_press_per_run": 6, "stop_after_no_progress": 3, "only_ids": []})
        self.assertEqual(zo.keepalive_settings(self.CFG)["enabled"], False)

    def test_targets_are_clean(self):
        q_ids = {q["id"] for q in self.CFG["question_auto"]}
        for a in self.targets():
            self.assertEqual(a["link_method"], "api", a["id"])
            self.assertFalse(a.get("unlinkable") or zo.is_automation_off(a), a["id"])
            self.assertNotIn(a["id"], q_ids)
        no_button = {"kyoto", "sbi", "sbi_hybrid"}  # 更新ボタンが無い・銀行側の停止中
        self.assertFalse(no_button & {a["id"] for a in self.targets()})

    def test_every_account_has_a_method(self):
        self.assertTrue(all(a.get("link_method") in ("api", "idpw", "apikey", "none") for a in self.CFG["accounts"]))

    def test_new_accounts_carry_no_names(self):
        new = [a for a in self.CFG["accounts"] if a["id"].startswith("bank_")]
        self.assertEqual(sorted(a["id"] for a in new), ["bank_j", "bank_m2", "bank_r1", "bank_r2", "bank_r3"])
        for a in new:
            self.assertTrue(a["private_only"])
            self.assertNotIn("match", a)
            self.assertNotIn("online_match", a)
            self.assertRegex(a["label"], r"^API銀行（口座[A-Z0-9]+）$")
        for r in ("bank_r1", "bank_r2", "bank_r3"):
            a = next(x for x in new if x["id"] == r)
            self.assertEqual((a["consent_days"], a["consent_rolling"]), (7, True))
        names = private_person_names()
        if not names:
            self.skipTest("非公開の上書きが無い環境（名前そのものを照らす確認は Mac だけで走る）")
        for name in names:
            self.assertNotIn(name, self.SRC)


# ---------------------------------------------------------------- --keepalive の流れ（偽の画面・偽の押す操作）


def fake_modules(storage_state: Path):
    pw = types.ModuleType("playwright")
    sync = types.ModuleType("playwright.sync_api")

    class _Ctx:
        def __enter__(self):
            return object()

        def __exit__(self, *a):
            return False

    sync.sync_playwright = lambda: _Ctx()
    pw.sync_api = sync
    zaim = types.ModuleType("zaim_budget_apply")
    zaim.STORAGE_STATE = storage_state
    zaim.is_login_page = lambda page: False
    zaim.save_storage_state = lambda ctx: None
    return {"playwright": pw, "playwright.sync_api": sync, "zaim_budget_apply": zaim}


def html_of(rows):
    S = "OnlineAccountSummary-module__"
    out = ['<html><body><div class="OnlineAccountStatusBar-module__title___k">3日以内に更新予定</div><table>']
    for r in rows:
        out.append(f'<tr><td class="{S}name___a"><div>')
        if r.get("notice"):
            out.append(f'<div class="{S}textNotice___d">{r["notice"]}</div>')
        out.append(f'<div class="{S}websiteName___e">{r["website"]}</div>')
        if r.get("account"):
            out.append(f'<div class="{S}accountName___f">{r["account"]}</div>')
        at = datetime.fromisoformat(r["last_updated"].replace("+0900", "+09:00"))
        out.append(f'<div class="{S}textMuted___h">最終更新：{at.year}年{at.month}月{at.day}日 {at:%H:%M:%S}</div>')
        out.append("</div></td></tr>")
    out.append("</table></body></html>")
    return "".join(out)


class FakeZaimPage:
    """行の一覧を返す偽の画面。押されると（press_update の代わり）、progress=True の口座だけ最終更新を進める。"""

    def __init__(self, rows, progress):
        self.rows, self.progress = rows, set(progress)
        self.pressed: list[str] = []

    def content(self):
        return html_of(self.rows)

    def wait_for_timeout(self, ms):
        pass

    def press(self, page, row, before_click=None):
        if before_click:
            before_click()
        self.pressed.append(row["website"])
        if row["website"] in self.progress:
            for r in self.rows:
                if r["website"] == row["website"]:
                    r["last_updated"] = (datetime.now(JST) + timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%S%z")
        return True


class FlowBase(unittest.TestCase):
    YAML = {
        "version": 1,
        "auto_update_cooldown_hours": 20,
        "keepalive": {"enabled": True, "max_press_per_run": 6, "stop_after_no_progress": 3, "only_ids": []},
        "accounts": [
            {"id": "k1", "label": "表示名K1", "match": "★甲銀行", "keepalive_days": 3, "link_method": "api"},
            {"id": "k2", "label": "表示名K2", "match": "★乙銀行", "keepalive_days": 3, "link_method": "api"},
            {"id": "k3", "label": "表示名K3", "match": "★丙銀行", "keepalive_days": 3, "link_method": "api"},
            {"id": "n1", "label": "押さない口座", "match": "★丁銀行", "link_method": "api"},
        ],
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        (self.dir / "cfg.yaml").write_text(yaml.safe_dump(self.YAML, allow_unicode=True), encoding="utf-8")
        (self.dir / "st").mkdir()
        self.storage = self.dir / "storage.json"
        self.storage.write_text("{}", encoding="utf-8")
        env = {
            "JARVIS_ZAIM_STATE_DIR": str(self.dir / "st"),
            "JARVIS_RELOGIN_STATE_DIR": str(self.dir / "st"),
            "JARVIS_ZAIM_LINK_LOG": str(self.dir / "st" / "actions.jsonl"),
            "JARVIS_ZAIM_BANK_SYNC_CFG": str(self.dir / "cfg.yaml"),
            "JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG": str(self.dir / "private.json"),
            "JARVIS_ZAIM_LOG_DIR": str(self.dir / "logs"),
        }
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("JARVIS_ZAIM_KEEPALIVE_DISABLE", None)
        os.environ.pop("JARVIS_RELOGIN_DISABLE", None)
        with mock.patch.dict(sys.modules, fake_modules(self.storage)):
            sys.modules.pop("jarvis_zaim_bank_sync_manual", None)
            self.m = importlib.import_module("jarvis_zaim_bank_sync_manual")
        sys.modules.pop("jarvis_zaim_bank_sync_manual", None)
        n = mock.patch.object(ledger, "is_night", lambda now: False)
        n.start()
        self.addCleanup(n.stop)

    def run_flow(self, argv, rows, progress=("甲銀行", "乙銀行", "丙銀行"), *, request_store=None):
        page = FakeZaimPage(rows, progress)
        m = self.m
        out = io.StringIO()
        opened = []

        def open_session(pw, *, headless):
            opened.append(1)
            return types.SimpleNamespace(close=lambda: None), types.SimpleNamespace(), page

        with mock.patch.multiple(
            m, open_session=open_session, open_online=lambda page: None, press_update=page.press,
            save_snapshot=lambda snap: None, sync_playwright=lambda: mock.MagicMock(),
            LOG_DIR=self.dir / "logs", PLAYWRIGHT_LOCK=self.dir / "logs" / "zaim_playwright.lock",
        ), mock.patch.object(m.zaim, "STORAGE_STATE", self.storage), mock.patch.object(
            m.zaim, "save_storage_state", lambda ctx: None
        ), mock.patch.object(
            m, "open_keepalive_stop_requests",
            side_effect=lambda ids, cfg, **kw: request_store.extend(ids) if request_store is not None else None,
        ), mock.patch.object(m.question, "load_rules", lambda cfg, environ=None: []), redirect_stdout(out), redirect_stderr(out):
            rc = m.main(argv + ["--headless", "--wait-sec", "0"])
        return rc, out.getvalue(), page, bool(opened)

    @staticmethod
    def rows(now=None):
        """最終更新は「今」からの相対で作る（実行日に依存しない）。既定は実時刻、日付を差し替えるテストは now を渡す。"""
        base = now or datetime.now(JST)

        def ago(days):
            return (base - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S%z")

        return [
            row("甲銀行", "甲 本店", last=ago(11)), row("乙銀行", "乙 本店", last=ago(13)),
            row("丙銀行", "丙 本店", last=ago(1)), row("丁銀行", "丁 本店", last=ago(11)),
        ]

    def links(self):
        p = self.dir / "st" / "actions.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


class FlowTests(FlowBase):
    def test_list_shows_ids_only_and_presses_nothing(self):
        rc, out, page, _ = self.run_flow(["--keepalive", "--list"], self.rows())
        self.assertEqual((rc, page.pressed), (0, []))
        got = json.loads(out)["keepalive"]
        self.assertEqual([c["id"] for c in got["press"]], ["k2", "k1"])  # 古い順
        self.assertEqual(got["held"], [{"id": "k3", "reason": "fresh"}])
        self.assertEqual(got["blocked"], "")
        for name in ("甲銀行", "乙銀行", "丙銀行", "丁銀行", "表示名K1"):
            self.assertNotIn(name, out)

    def test_list_works_while_disabled_and_says_so(self):
        y = json.loads(json.dumps(self.YAML))
        y["keepalive"]["enabled"] = False
        (self.dir / "cfg.yaml").write_text(yaml.safe_dump(y, allow_unicode=True), encoding="utf-8")
        rc, out, page, _ = self.run_flow(["--keepalive", "--list"], self.rows())
        got = json.loads(out)["keepalive"]
        self.assertEqual((got["enabled"], got["blocked"]), (False, "disabled"))
        self.assertEqual([c["id"] for c in got["would_press"]], ["k2", "k1"])
        self.assertNotIn("press", got)
        self.assertEqual(page.pressed, [])

    def test_disabled_does_not_even_open_the_screen(self):
        y = json.loads(json.dumps(self.YAML))
        y["keepalive"]["enabled"] = False
        (self.dir / "cfg.yaml").write_text(yaml.safe_dump(y, allow_unicode=True), encoding="utf-8")
        rc, out, page, opened = self.run_flow(["--question-only", "--keepalive"], self.rows())
        self.assertEqual((rc, opened, page.pressed), (0, False, []))
        self.assertEqual(json.loads(out)["skipped"]["keepalive"], "disabled")

    def test_kill_switch_env(self):
        with mock.patch.dict(os.environ, {"JARVIS_ZAIM_KEEPALIVE_DISABLE": "1"}):
            rc, out, page, opened = self.run_flow(["--keepalive"], self.rows())
        self.assertEqual((rc, opened, page.pressed), (0, False, []))
        self.assertEqual(json.loads(out)["skipped"]["keepalive"], "disabled_env")

    def test_night_does_not_press(self):
        with mock.patch.object(ledger, "is_night", lambda now: True):
            rc, out, page, opened = self.run_flow(["--keepalive"], self.rows())
        self.assertEqual((rc, opened, page.pressed), (0, False, []))
        self.assertEqual(json.loads(out)["skipped"]["keepalive"], "night")

    def test_presses_only_the_selected_and_records_everything_without_names(self):
        rc, out, page, _ = self.run_flow(["--keepalive"], self.rows())
        self.assertEqual((rc, sorted(page.pressed)), (0, ["乙銀行", "甲銀行"]))
        res = json.loads(out)
        self.assertEqual(sorted((r["id"], r["trigger"], r["result"]) for r in res["results"]),
                         [("k1", "keepalive", "updated"), ("k2", "keepalive", "updated")])
        for name in ("甲銀行", "乙銀行", "丙銀行", "丁銀行", "表示名K1"):
            self.assertNotIn(name, out)
        # 行動の記録: id・update_press・keepalive・updated
        self.assertEqual(sorted((l["key"], l["action"], l["trigger"], l["result"]) for l in self.links()),
                         [("k1", "update_press", "keepalive", "updated"), ("k2", "update_press", "keepalive", "updated")])
        # 押す前に台帳へ（1日1回）。冷却は --from-stale と同じ名前（match）で残る
        for sid in ("k1", "k2"):
            self.assertFalse(ledger.check(sid, daily_limit=1).ok)
        auto = json.loads((self.dir / "st" / "zaim_bank_auto.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(auto["attempts"]), ["★乙銀行", "★甲銀行"])
        # 同じ日の2回目は何も押さない（台帳・冷却）
        rc, out, page, _ = self.run_flow(["--keepalive"], self.rows())
        self.assertEqual((rc, page.pressed), (0, []))

    def test_from_stale_cooldown_blocks_keepalive_and_vice_versa(self):
        recent = (datetime.now(JST) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S%z")
        (self.dir / "st" / "zaim_bank_auto.json").write_text(json.dumps({"attempts": {"★甲銀行": {"at": recent}}}), encoding="utf-8")
        rc, out, page, _ = self.run_flow(["--keepalive", "--list"], self.rows())
        got = json.loads(out)["keepalive"]
        self.assertIn({"id": "k1", "reason": "cooldown"}, got["held"])

    def test_no_progress_three_days_stops_the_account_and_asks_a_person(self):
        made: list[str] = []
        days = ["2026-12-28", "2026-12-29", "2026-12-30"]
        for i, day in enumerate(days):
            with mock.patch.object(self.m, "datetime") as dt:
                dt.now.side_effect = lambda tz=None, d=day: datetime.fromisoformat(d + "T12:00:00").replace(tzinfo=JST)
                dt.fromisoformat = datetime.fromisoformat
                dt.strptime = datetime.strptime
                # 台帳の「1日1回」を日ごとに空ける（テスト内の日付を進める代わり）
                (self.dir / "st" / "relogin_ledger.json").unlink(missing_ok=True)
                (self.dir / "st" / "zaim_bank_auto.json").unlink(missing_ok=True) if i == 0 else None
                auto_p = self.dir / "st" / "zaim_bank_auto.json"
                if auto_p.is_file():  # 冷却だけ外す（回数の記録は残す）
                    a = json.loads(auto_p.read_text(encoding="utf-8"))
                    a["attempts"] = {}
                    auto_p.write_text(json.dumps(a), encoding="utf-8")
                day_now = datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=JST)
                rc, out, page, _ = self.run_flow(["--keepalive"], self.rows(day_now), progress=("乙銀行",), request_store=made)
            self.assertEqual(sorted(page.pressed), ["乙銀行", "甲銀行"], (i, out))
        self.assertEqual(made, ["k1"])  # 進んだ k2 は止めない
        self.assertFalse(ledger.check("k1", daily_limit=9).ok)
        self.assertEqual(ledger.check("k1", daily_limit=9).reason, "stopped")
        self.assertTrue(ledger.check("k2", daily_limit=9).ok or ledger.check("k2", daily_limit=9).reason != "stopped")
        # 止まった口座は、次の回の選び方で stopped と出る
        rc, out, page, _ = self.run_flow(["--keepalive", "--list"], self.rows())
        self.assertIn({"id": "k1", "reason": "stopped"}, json.loads(out)["keepalive"]["held"])

    def test_stop_request_builder(self):
        made = []

        class Store:
            def list(self, states):
                return []

            def insert(self, row):
                made.append(row)

        c = {"accounts": [{"id": "k1", "label": "表示名K1"}]}
        with mock.patch("jarvis_relogin_requests.SupabaseStore", create=True):
            rows = self.m.open_keepalive_stop_requests(["k1"], c, run_id="r1", store=Store())
        self.assertEqual([(r["site"], r["kind"]) for r in rows], [("k1", "unknown_screen")])
        self.assertEqual(self.m.open_keepalive_stop_requests([], c, run_id="r1"), [])

    def test_press_update_matches_the_account_name_exactly(self):
        src = (REPO / "scripts" / "jarvis_zaim_bank_sync_manual.py").read_text(encoding="utf-8")
        i = src.index("def press_update")
        body = src[i:src.index("def keepalive_block_reason")]
        self.assertIn("re.escape(row['account'])", body)
        self.assertNotIn('has_text=row["account"]', body)

    def test_manual_and_question_flags_unchanged_when_keepalive_off(self):
        calls = []
        with mock.patch.object(self.m, "run_manual_only", side_effect=lambda **kw: calls.append(kw) or 0):
            self.m.main(["--question-only"])
            self.m.main(["--manual-only"])
            self.m.main(["--keepalive"])
            self.m.main(["--question-only", "--keepalive"])
        got = [(k["question_only"], k["keepalive"], k["keepalive_only"]) for k in calls]
        self.assertEqual(got, [(True, False, False), (False, False, False), (False, True, True), (True, True, False)])


class SourceSafetyTests(unittest.TestCase):
    def test_no_names_or_values_in_new_code(self):
        for f in ("scripts/jarvis_zaim_bank_sync_manual.py", "scripts/jarvis_zaim_online_accounts.py"):
            src = (REPO / f).read_text(encoding="utf-8")
            self.assertNotIn("/Users/", src)
            for name in private_person_names():  # 非公開の上書きから読む（無い環境では何も照らさない）
                self.assertNotIn(name, src)

    def test_this_test_file_and_the_roster_carry_no_private_names(self):
        names = private_person_names()
        if not names:
            self.skipTest("非公開の上書きが無い環境（Mac だけで走る）")
        for f in (Path(__file__), REPO / "config" / "zaim_bank_sync_watch.yaml"):
            text = f.read_text(encoding="utf-8")
            for name in names:
                self.assertNotIn(name, text, f.name)


if __name__ == "__main__":
    unittest.main()
