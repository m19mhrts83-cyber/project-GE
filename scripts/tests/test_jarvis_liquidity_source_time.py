"""流動性: 残高の「取れた時刻」（アイテム827 段5）。ブラウザ・ネット・DB なし。口座名・金額はすべて架空。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(sys.modules, {"zaim_budget_apply": types.ModuleType("zaim_budget_apply")}):
    import jarvis_zaim_mhi_balance as accounts
import jarvis_liquidity_weekly as lw

JST = lw.JST
DAY = date(2026, 1, 7)  # 水曜


def t(day: int, hour: int = 13, minute: int = 58) -> datetime:
    return datetime(2026, 1, day, hour, minute, 0, tzinfo=JST)


class DecideWriteTests(unittest.TestCase):
    def decide(self, **kw):
        base = dict(balance=5000, fetched=t(6), processing=False, prev=None, same_day=None, today=DAY)
        base.update(kw)
        return lw.decide_write(**base)

    @staticmethod
    def row(as_of, balance=5000, fetched=None):
        return {"as_of": as_of, "balance_jpy": balance, "source_fetched_at": fetched}

    def test_known_time_newer_than_before_writes_on_the_fetched_day(self):
        got = self.decide(prev=self.row("2026-01-04", fetched=t(4)))
        self.assertEqual((got["action"], got["write"], got["as_of"]), ("write", "written_source", "2026-01-06"))

    def test_first_ever_row_with_a_known_time_writes(self):
        self.assertEqual(self.decide()["write"], "written_source")

    def test_same_time_as_before_does_not_write(self):
        got = self.decide(prev=self.row("2026-01-06", fetched=t(6)), same_day=self.row("2026-01-06", fetched=t(6)))
        self.assertEqual((got["action"], got["write"]), ("skip", "unchanged_source"))

    def test_an_older_time_than_a_row_already_there_does_not_overwrite(self):
        got = self.decide(fetched=t(6, 9, 0), same_day=self.row("2026-01-06", fetched=t(6, 13, 58)),
                          prev=self.row("2026-01-06", fetched=t(6, 13, 58)))
        self.assertEqual((got["action"], got["write"]), ("skip", "newer_exists"))

    def test_unknown_time_same_balance_does_not_write(self):
        got = self.decide(fetched=None, prev=self.row("2026-01-04", 5000))
        self.assertEqual((got["action"], got["write"]), ("skip", "unchanged_value"))

    def test_unknown_time_changed_balance_writes_on_the_run_day_without_a_time(self):
        got = self.decide(fetched=None, balance=7000, prev=self.row("2026-01-04", 5000))
        self.assertEqual((got["action"], got["write"], got["as_of"]), ("write", "written_unknown_time", "2026-01-07"))

    def test_unknown_time_never_overwrites_a_row_that_has_a_time(self):
        got = self.decide(fetched=None, balance=7000, prev=self.row("2026-01-07", 5000, t(7)),
                          same_day=self.row("2026-01-07", 5000, t(7)))
        self.assertEqual((got["action"], got["write"]), ("skip", "newer_exists"))

    def test_processing_account_is_not_written_this_time(self):
        got = self.decide(processing=True)
        self.assertEqual((got["action"], got["write"]), ("skip", "skipped_processing"))

    def test_old_row_without_a_time_dated_later_with_same_balance_is_kept(self):
        got = self.decide(fetched=t(5), prev=self.row("2026-01-07", 5000, None))
        self.assertEqual((got["action"], got["write"]), ("skip", "unchanged_value"))


ONLINE_CLASS = "OnlineAccountSummary-module__"


def online_html(rows):
    """rows: [(サービス名, 口座名, 最終更新の文字 or None, 更新中か)]。本物の部品のクラス名をまねた偽の連携設定ページ。"""
    body = ""
    for site, acct, updated, processing in rows:
        muted = f'<div class="{ONLINE_CLASS}textMuted___a">最終更新：{updated}</div>' if updated else ""
        proc = f'<div class="{ONLINE_CLASS}textMuted___a">更新中...</div>' if processing else ""
        body += (f'<table><tr><td class="{ONLINE_CLASS}name___a"><div><div class="{ONLINE_CLASS}websiteName___a">{site}</div>'
                 f'<div class="{ONLINE_CLASS}accountName___a">{acct}</div>{muted}{proc}</div></td></tr></table>')
    return f"<html><body>{body}</body></html>"


class SourceTimesTests(unittest.TestCase):
    WATCH = {"w_a": {"online_match": ["見本銀行A"]}, "w_b": {"online_match": ["見本銀行B"]}, "w_dup": {"match": "見本共通"}}

    def times(self, rows, html_rows):
        return lw.source_times(rows, online_html(html_rows), self.WATCH)

    def test_one_row_gives_the_time_and_the_processing_flag(self):
        got = self.times(
            [{"id": "a", "watch_id": "w_a"}, {"id": "b", "watch_id": "w_b"}],
            [("見本銀行A", "普通", "2026年01月06日 13:58:00", False), ("見本銀行B", "普通", "2026年01月05日 09:00:00", True)],
        )
        self.assertEqual(got["a"]["fetched"], t(6))
        self.assertEqual((got["b"]["fetched"], got["b"]["processing"]), (t(5, 9, 0), True))

    def test_unknown_when_no_watch_id_no_row_two_rows_or_no_time(self):
        got = self.times(
            [{"id": "n"}, {"id": "x", "watch_id": "w_missing"}, {"id": "d", "watch_id": "w_dup"}, {"id": "a", "watch_id": "w_a"}],
            [("見本共通", "1", "2026年01月06日 10:00:00", False), ("見本共通", "2", "2026年01月06日 11:00:00", False),
             ("見本銀行A", "普通", None, False)],
        )
        self.assertEqual({k: (v["fetched"], v["why"]) for k, v in got.items()},
                         {"n": (None, "no_watch_id"), "x": (None, "not_in_watch"), "d": (None, "shared_row"), "a": (None, "no_time")})

    def test_no_page_means_unknown(self):
        got = lw.source_times([{"id": "a", "watch_id": "w_a"}], "", self.WATCH)
        self.assertEqual((got["a"]["fetched"], got["a"]["why"]), (None, "no_online_page"))


class SourceDb:
    """表ごとに行を持つ Supabase の代わり（order・limit・eq・upsert が効く）。過去の行は書き換えられたら分かる。"""

    def __init__(self, accounts, snapshots=()):
        self.rows = {"liquidity_accounts": accounts, "liquidity_snapshots": [dict(r) for r in snapshots]}
        self.upserts = []

    def table(self, name):
        return SourceQuery(self, name)


class SourceQuery:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.new, self.desc, self.n = db, name, {}, None, False, None

    def select(self, *_):
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def order(self, key, desc=False):
        self.key, self.desc = key, desc
        return self

    def limit(self, n):
        self.n = n
        return self

    def upsert(self, row, on_conflict):
        self.new = dict(row)
        return self

    def execute(self):
        rows = self.db.rows.setdefault(self.name, [])
        if self.new is not None:
            self.db.upserts.append(dict(self.new))
            keys = ("account_id", "as_of") if self.name == "liquidity_snapshots" else None
            for r in rows:
                if keys and all(r.get(k) == self.new.get(k) for k in keys):
                    r.update(self.new)
                    break
            else:
                rows.append(self.new)
            return types.SimpleNamespace(data=[self.new])
        data = [dict(r) for r in rows if all(r.get(k) == v for k, v in self.filters.items())]
        if self.desc:
            data.sort(key=lambda r: r.get(self.key) or "", reverse=True)
        return types.SimpleNamespace(data=data[: self.n] if self.n else data)


ACCOUNTS = [
    {"id": "a", "name": "A", "kind": "bank", "zaim_match": "見本銀行A", "active": True, "watch_id": "w_a",
     "stale_after_hours": 72, "count_in_assets": True},
    {"id": "n", "name": "N", "kind": "bank", "zaim_match": "見本銀行N", "active": True, "watch_id": None,
     "stale_after_hours": 72, "count_in_assets": True},
]
WATCH = {"w_a": {"online_match": ["見本銀行A"]}}
SCREEN_PAGES = ["見本銀行A\n¥5,000\n見本銀行N\n¥800"]


class MainSourceTests(unittest.TestCase):
    def setUp(self):
        self.conf = {}
        self.fetched_args = []
        for p in (
            patch.object(lw, "personal_value", lambda key: self.conf.get(key, "")),
            patch.object(lw, "today_jst", lambda: DAY),
            patch.object(lw, "watch_accounts", lambda: WATCH),
            patch.object(lw, "_now_utc", lambda: datetime(2026, 1, 7, 12, 0, tzinfo=timezone.utc)),
            patch.dict(sys.modules, {"jarvis_zaim_mhi_balance": accounts}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, db, updated, *, processing=False, balance_a=5000):
        def fetch(settings, day, *, headless, want_online=False):
            self.fetched_args.append(want_online)
            pages = [f"見本銀行A\n¥{balance_a:,}\n見本銀行N\n¥800"]
            return {"pages": pages, "cashflow": "収入 ¥1", "online_html": online_html([("見本銀行A", "普通", updated, processing)])}

        out, err = io.StringIO(), io.StringIO()
        with patch.object(lw, "sb_client", lambda: db), patch.object(lw, "fetch_screens", fetch), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lw.main(["--json"])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue())

    def snaps(self, db):
        return sorted((r["account_id"], r["as_of"], r["balance_jpy"], r.get("source_fetched_at")) for r in db.rows["liquidity_snapshots"])

    def test_known_time_is_written_with_its_own_day_and_read_back(self):
        db = SourceDb(ACCOUNTS)
        got = self.run_main(db, "2026年01月05日 13:58:00")
        self.assertEqual(self.fetched_args, [True])  # 新しい列がある時だけ、連携設定ページも読む
        self.assertEqual(self.snaps(db), [("a", "2026-01-05", 5000, "2026-01-05T13:58:00+09:00"), ("n", "2026-01-07", 800, None)])
        by = {b["account_id"]: b for b in got["balances"]}
        self.assertEqual((by["a"]["write"], by["a"]["source_fetched_at"]), ("written_source", "2026-01-05T13:58:00+09:00"))
        self.assertEqual((by["n"]["write"], by["n"]["source_fetched_at"]), ("written_unknown_time", None))
        self.assertEqual({k: v["status"] for k, v in got["numeric_readbacks"].items()}, {"a": "verified", "n": "verified"})
        self.assertTrue(got["source_time_columns"])
        self.assertEqual((got["unknown_time_n"], got["stale_n"]), (1, 0))  # N は時刻不明、A は約55時間前＝72時間以内なので古くない

    def test_a_second_run_with_the_same_time_adds_no_row_and_still_reads_back(self):
        db = SourceDb(ACCOUNTS)
        self.run_main(db, "2026年01月05日 13:58:00")
        before = self.snaps(db)
        got = self.run_main(db, "2026年01月05日 13:58:00")
        self.assertEqual(self.snaps(db), before)  # 連携が止まっていれば、新しい日付の行は増えない
        by = {b["account_id"]: b for b in got["balances"]}
        self.assertEqual((by["a"]["write"], by["n"]["write"]), ("unchanged_source", "unchanged_value"))
        self.assertEqual({k: (v["status"], v["write"]) for k, v in got["numeric_readbacks"].items()},
                         {"a": ("verified", "unchanged_source"), "n": ("verified", "unchanged_value")})  # 未取得とは別に報告

    def test_a_later_time_adds_a_new_day_and_old_rows_are_not_rewritten(self):
        db = SourceDb(ACCOUNTS)
        self.run_main(db, "2026年01月05日 13:58:00")
        self.run_main(db, "2026年01月06日 09:00:00", balance_a=5100)
        self.assertEqual([r for r in self.snaps(db) if r[0] == "a"],
                         [("a", "2026-01-05", 5000, "2026-01-05T13:58:00+09:00"), ("a", "2026-01-06", 5100, "2026-01-06T09:00:00+09:00")])

    def test_unknown_time_with_a_changed_balance_writes_the_run_day_without_a_time(self):
        db = SourceDb(ACCOUNTS)
        self.run_main(db, None)  # 最終更新が読めない
        self.assertEqual([r for r in self.snaps(db) if r[0] == "a"], [("a", "2026-01-07", 5000, None)])
        got = self.run_main(db, None, balance_a=5200)
        self.assertEqual([r[1:] for r in self.snaps(db) if r[0] == "a"], [("2026-01-07", 5200, None)])  # 同じ日の再実行は上書き
        self.assertEqual({b["account_id"]: b["write"] for b in got["balances"]}["a"], "written_unknown_time")

    def test_an_account_being_updated_is_not_written(self):
        db = SourceDb(ACCOUNTS)
        got = self.run_main(db, "2026年01月05日 13:58:00", processing=True)
        self.assertEqual([r for r in self.snaps(db) if r[0] == "a"], [])
        self.assertEqual({b["account_id"]: b["write"] for b in got["balances"]}["a"], "skipped_processing")
        self.assertEqual(got["numeric_readbacks"]["a"]["status"], "not_collected")  # 前の行が無ければ未取得のまま

    def test_the_old_column_less_database_keeps_the_old_behaviour(self):
        old = [{k: v for k, v in a.items() if k not in ("watch_id", "stale_after_hours", "count_in_assets")} for a in ACCOUNTS]
        db = SourceDb(old)
        got = self.run_main(db, "2026年01月05日 13:58:00")
        self.assertEqual(self.fetched_args, [False])  # 連携設定ページは読まない
        self.assertEqual(self.snaps(db), [("a", "2026-01-07", 5000, None), ("n", "2026-01-07", 800, None)])
        self.assertNotIn("source_time_columns", got)
        self.assertNotIn("write", got["balances"][0])

    def test_stale_n_counts_only_known_times_older_than_the_account_hours(self):
        db = SourceDb(ACCOUNTS)
        got = self.run_main(db, "2026年01月02日 13:58:00")  # 5日前＝72時間より古い
        self.assertEqual((got["stale_n"], got["unknown_time_n"]), (1, 1))
        db2 = SourceDb(ACCOUNTS)
        got2 = self.run_main(db2, "2026年01月06日 13:58:00")  # 約22時間前
        self.assertEqual((got2["stale_n"], got2["unknown_time_n"]), (0, 1))

    def test_the_example_output_has_no_account_names_in_the_new_fields(self):
        db = SourceDb(ACCOUNTS)
        got = self.run_main(db, "2026年01月05日 13:58:00")
        for key in ("stale_n", "unknown_time_n", "source_time_columns"):
            self.assertNotIn("見本", json.dumps(got[key], ensure_ascii=False))


class FetchOnlineTests(unittest.TestCase):
    def test_online_page_is_read_only_when_asked_and_a_failure_leaves_it_empty(self):
        seen = {"urls": []}

        class Page:
            def goto(self, url, wait_until, timeout):
                seen["urls"].append(url)
                self.url = url
                if url == lw.ONLINE_URL and seen.get("boom"):
                    raise RuntimeError("boom")

            def wait_for_timeout(self, ms):
                pass

            def inner_text(self, _):
                return ""

            def content(self):
                return "<html>online</html>"

        zaim = types.ModuleType("zaim_budget_apply")
        zaim.STORAGE_STATE = Path("/nonexistent")
        zaim.DEFAULT_LOGIN_EMAIL, zaim.DEFAULT_LOGIN_PASSWORD = "d@example.com", ""
        zaim.open_browser_context = lambda pw, **kw: (None, "ctx", None)
        zaim.get_work_page = lambda ctx: Page()
        zaim.ensure_logged_in = lambda page, **kw: None
        zaim.save_storage_state = lambda ctx: None
        api = types.ModuleType("playwright.sync_api")
        api.sync_playwright = contextlib.nullcontext

        def fetch(**kw):
            with patch.dict(sys.modules, {"zaim_budget_apply": zaim, "playwright": types.ModuleType("playwright"),
                                          "playwright.sync_api": api}), patch.object(lw, "personal_value", lambda k: ""):
                return lw.fetch_screens(lw.Settings(page_timeout_ms=7, accounts_wait_ms=1, list_wait_ms=2), DAY, headless=True, **kw)

        self.assertNotIn("online_html", fetch())
        self.assertNotIn(lw.ONLINE_URL, seen["urls"])
        self.assertEqual(fetch(want_online=True)["online_html"], "<html>online</html>")
        seen["boom"] = True
        self.assertEqual(fetch(want_online=True)["online_html"], "")  # 読めなければ空（その口座の時刻は不明）


if __name__ == "__main__":
    unittest.main()
