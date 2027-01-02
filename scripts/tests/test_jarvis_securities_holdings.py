"""証券の保有内訳: 表の読取・控え・引数の流れ（ネット・画面・ログインなし）。値はすべて架空。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_securities_holdings as sh  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SHOW = "https://moneyforward.com/accounts/show/EXAMPLE"
OWN_KEYS = ("MONEYFORWARD_", "ZAIM_", "JARVIS_SECURITIES_", "JARVIS_SUPABASE_")
ZAIM_BODY = "\n".join([
    "銘柄\t数量\t取得単価\t基準価額\t評価額\t損益",
    "架空ファンドA\t1,000\t¥10\t¥12\t¥12,000\t+¥2,000",
    "架空ファンドB\t2,000\t¥10\t¥9\t¥18,000\t−¥2,000",
    "架空ファンドA\t500\t¥11\t¥12\t¥6,000\t-¥500",
    "SBI証券口座分\t0\t¥0\t¥0\t¥0\t¥0",
    "合計 ¥36,000",
])
MF_BODY = "\n".join([
    "証券口座 50,000円",
    "コード\t銘柄名\t保有数\t現在値\t評価額\t前日比",
    "EXA\t架空ETF A\t5\t1,000\t2,000\t10,000円\t1円",
    "EXB\t架空ETF B\t1,200\t10\t20\t24,000円\t1円",
])


class Base(unittest.TestCase):
    """実物の .env.jarvis_private・環境変数・控えに触らせない。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.snap = self.tmp / "state" / "snap.json"
        self.set_env({k: v for k, v in os.environ.items() if not k.startswith(OWN_KEYS)}, clear=True)
        self.set_env({"JARVIS_SECURITIES_HOLDINGS_SNAP": str(self.snap)})
        self.patch(sh, "personal_value", lambda key: os.environ.get(key, ""))

    def patch(self, target, name: str, new):
        patcher = mock.patch.object(target, name, new)
        patcher.start()
        self.addCleanup(patcher.stop)
        return new

    def set_env(self, values: dict, clear: bool = False) -> None:
        patcher = mock.patch.dict(os.environ, values, clear=clear)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_modules(self, **modules) -> None:
        patcher = mock.patch.dict(sys.modules, {k.replace("__", "."): v for k, v in modules.items()})
        patcher.start()
        self.addCleanup(patcher.stop)


class Settings(Base):
    def test_defaults_unchanged(self) -> None:
        self.set_env({"JARVIS_SECURITIES_HOLDINGS_SNAP": " "})
        self.assertEqual(sh.snap_path(), REPO / ".jarvis_state" / "securities_holdings_snap.json")
        self.assertEqual(sh.mf_profile_path(), REPO / ".jarvis_state" / "mf_me_browser_profile")
        self.assertFalse(sh.resolve_headless(None, "ZAIM_SBI_HEADLESS"))

    def test_home_is_expanded(self) -> None:
        self.set_env({"JARVIS_SECURITIES_HOLDINGS_SNAP": "~/x/snap.json"})
        self.assertEqual(sh.snap_path(), Path.home() / "x" / "snap.json")

    def test_flag_beats_setting(self) -> None:
        self.set_env({"ZAIM_SBI_HEADLESS": "1"})
        self.assertTrue(sh.resolve_headless(None, "ZAIM_SBI_HEADLESS"))
        self.assertFalse(sh.resolve_headless(False, "ZAIM_SBI_HEADLESS"))

    def test_every_setting_is_documented(self) -> None:
        source = Path(sh.__file__).read_text(encoding="utf-8")
        keys = set(re.findall(r'"((?:JARVIS_SECURITIES|ZAIM|MONEYFORWARD)_[A-Z_]+)"', source))
        self.assertEqual(len(keys), 8)
        example = (REPO / "config" / "jarvis_securities_holdings.example.env").read_text(encoding="utf-8")
        for key in keys:
            self.assertIn(key, sh.__doc__)
            self.assertIn(key, example)


class Parse(Base):
    def test_zaim_rows(self) -> None:
        funds = sh.parse_zaim_funds(ZAIM_BODY)
        # 同じ名前は合算し、評価額の大きい順（同額は出てきた順）
        self.assertEqual([f["name"] for f in funds], ["架空ファンドA", "架空ファンドB"])
        self.assertEqual(funds[0], {
            "name": "架空ファンドA", "units": 1500, "cost_unit": 10, "nav": 12,
            "value_jpy": 18000, "pnl_jpy": 1500, "asset_class": "stock",
        })
        self.assertEqual(funds[1]["pnl_jpy"], -2000)  # 全角のマイナス

    def test_fund_and_stock_are_told_apart_without_names(self) -> None:
        body = "架空投信\t20,000\t¥10,000\t¥12,345\t¥24,690\t+¥1\n架空会社\t100\t¥400\t¥500\t¥50,000\t+¥1"
        self.assertEqual({f["name"]: f["asset_class"] for f in sh.parse_zaim_funds(body)},
                         {"架空投信": "fund", "架空会社": "stock"})

    def test_mf_rows(self) -> None:
        self.assertEqual(sh.parse_mf_etfs(MF_BODY), [
            {"code": "EXB", "name": "架空ETF B", "units": 1200, "value_jpy": 24000},
            {"code": "EXA", "name": "架空ETF A", "units": 5, "value_jpy": 10000},
        ])

    def test_other_text_is_ignored(self) -> None:
        for body in ("", "ログイン\nメールアドレス", "架空ファンドA 1,000 ¥10"):
            self.assertEqual(sh.parse_zaim_funds(body), [])
            self.assertEqual(sh.parse_mf_etfs(body), [])

    def test_summary(self) -> None:
        self.assertEqual(sh.fund_summary([]), "—")
        funds = [{"code": "EXA", "name": "架空A", "value_jpy": 1000}, {"name": "架空B", "value_jpy": 5}]
        self.assertEqual(sh.fund_summary(funds, limit=1), "EXA 架空A 1,000円 / 他1件")


class Snap(Base):
    def test_round_trip(self) -> None:
        self.assertEqual(sh.load_snap(), {"accounts": {}, "updated_at": None})
        sh.save_snap({"accounts": {"bloomo": {"value_jpy": 1}}})
        loaded = sh.load_snap()
        self.assertEqual(loaded["accounts"], {"bloomo": {"value_jpy": 1}})
        self.assertRegex(loaded["updated_at"], r"^\d{4}-\d\d-\d\d$")

    def test_broken_file_is_empty(self) -> None:
        self.snap.parent.mkdir()
        self.snap.write_text("{", encoding="utf-8")
        self.assertEqual(sh.load_snap()["accounts"], {})


class Push(Base):
    def test_rows_and_skipped_errors(self) -> None:
        sb = mock.Mock()
        self.set_modules(jarvis_trade_common=types.SimpleNamespace(sb_client=lambda: sb))
        n = sh.push_supabase({"accounts": {
            "sbi_index": {"error": "x"},
            "bloomo": {"as_of": "2026-01-02", "value_jpy": 10, "source": "moneyforward",
                       "url": SHOW, "funds": [{"code": "EXA"}], "error": "前回分は残す"},
        }})
        self.assertEqual(n, 1)
        sb.table.assert_called_once_with("securities_holdings")
        sb.table.return_value.upsert.assert_called_once_with(
            {"account_id": "bloomo", "as_of": "2026-01-02", "value_jpy": 10, "source": "moneyforward",
             "payload": {"funds": [{"code": "EXA"}], "url": SHOW}},
            on_conflict="account_id,as_of",
        )


    def test_sbi_payload_has_fund_and_stock_subtotals(self) -> None:
        sb = mock.Mock()
        self.set_modules(jarvis_trade_common=types.SimpleNamespace(sb_client=lambda: sb))
        funds = [{"asset_class": "fund", "value_jpy": 30}, {"asset_class": "stock", "value_jpy": 5}]
        sh.push_supabase({"accounts": {"sbi_index": {"as_of": "2026-01-02", "value_jpy": 35, "funds": funds}}})
        row = sb.table.return_value.upsert.call_args.args[0]
        self.assertEqual(row["payload"]["breakdown"], {"fund_jpy": 30, "stock_jpy": 5, "unknown_jpy": 0})


class Fetch(Base):
    """playwright と zaim_budget_apply は偽物。ブラウザの開き方と押す相手だけ見る。"""

    def setUp(self) -> None:
        super().setUp()
        self.page = mock.Mock(url="about:blank")
        self.pw = mock.Mock()
        self.pw.chromium.launch_persistent_context.return_value = mock.Mock(pages=[self.page])
        manager = mock.MagicMock()
        manager.__enter__.return_value = self.pw
        self.zaim = mock.Mock()
        self.zaim.open_browser_context.return_value = (mock.Mock(), mock.Mock(), None)
        self.zaim.get_work_page.return_value = self.page
        self.set_modules(
            playwright=types.ModuleType("playwright"),
            playwright__sync_api=types.SimpleNamespace(sync_playwright=lambda: manager),
            zaim_budget_apply=self.zaim,
        )
        self.patch(sys, "path", list(sys.path))

    def test_zaim(self) -> None:
        self.page.inner_text.return_value = ZAIM_BODY
        rec = sh.fetch_zaim_sbi()
        self.assertEqual((rec["source"], rec["value_jpy"], len(rec["funds"])), ("zaim", 36000, 2))
        self.assertIs(self.zaim.open_browser_context.call_args.kwargs["headless"], False)
        self.page.locator.assert_called_once_with("text=SBI 証券")

    def test_zaim_settings(self) -> None:
        self.page.inner_text.return_value = ""
        self.set_env({"ZAIM_SBI_HEADLESS": "1", "ZAIM_SBI_LINK_TEXT": "証券 X"})
        sh.fetch_zaim_sbi()
        self.assertIs(self.zaim.open_browser_context.call_args.kwargs["headless"], True)
        self.page.locator.assert_called_once_with("text=証券 X")

    def test_mf_defaults(self) -> None:
        self.page.inner_text.return_value = MF_BODY
        rec = sh.fetch_mf_bloomo()
        # 合計は「証券口座」の額が正（現金分を含む）
        self.assertEqual((rec["source"], rec["value_jpy"], len(rec["funds"])), ("moneyforward", 50000, 2))
        launch = self.pw.chromium.launch_persistent_context.call_args.kwargs
        self.assertEqual((launch["headless"], launch["channel"]), (False, "chrome"))
        self.assertEqual(self.page.goto.call_args.args[0], "https://moneyforward.com/accounts")
        self.page.locator.return_value.filter.assert_called_once_with(has_text="ブルーモ証券")

    def test_mf_settings(self) -> None:
        self.page.inner_text.return_value = MF_BODY.split("\n", 1)[1]
        self.set_env({
            "MONEYFORWARD_BLOOMO_SHOW_URL": SHOW,
            "MONEYFORWARD_BROWSER_CHANNEL": "chromium",
            "MONEYFORWARD_BROWSER_PROFILE": str(self.tmp / "profile"),
        })
        rec = sh.fetch_mf_bloomo(True)
        self.assertEqual(rec["value_jpy"], 34000)  # 合計が画面に無い時は内訳の和
        launch = self.pw.chromium.launch_persistent_context.call_args.kwargs
        self.assertNotIn("channel", launch)
        self.assertEqual((launch["headless"], launch["user_data_dir"]), (True, str(self.tmp / "profile")))
        self.assertEqual(self.page.goto.call_args.args[0], SHOW)
        self.page.locator.assert_not_called()


class Main(Base):
    def setUp(self) -> None:
        super().setUp()
        rec = {"as_of": "2026-01-02", "source": "x", "value_jpy": 7, "funds": [{"name": "架空", "value_jpy": 7}]}
        self.zaim = self.patch(sh, "fetch_zaim_sbi", mock.Mock(return_value=dict(rec)))
        self.mf = self.patch(sh, "fetch_mf_bloomo", mock.Mock(return_value=dict(rec)))
        self.push = self.patch(sh, "push_supabase", mock.Mock(return_value=2))

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sh.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_skip_web_only_shows_previous(self) -> None:
        sh.save_snap({"accounts": {"bloomo": {"value_jpy": 1234, "source": "moneyforward", "as_of": "2026-01-02"}}})
        before = self.snap.read_bytes()
        code, out, _ = self.run_main("--skip-web")
        self.assertEqual(code, 0)
        self.assertIn("- bloomo: 1,234円 (moneyforward / 2026-01-02)", out)
        for fn in (self.zaim, self.mf, self.push):
            fn.assert_not_called()
        self.assertEqual(self.snap.read_bytes(), before)

    def test_skip_web_without_snap(self) -> None:
        code, out, _ = self.run_main("--skip-web", "--json")
        self.assertEqual((code, json.loads(out)), (0, {"accounts": {}, "updated_at": None}))
        self.assertFalse(self.snap.exists())

    def test_skip_web_push(self) -> None:
        self.run_main("--skip-web", "--push-db")
        self.push.assert_called_once()

    def test_default_reads_both_saves_and_pushes(self) -> None:
        code, out, _ = self.run_main("--json")
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(out)["accounts"]), {"sbi_index", "bloomo"})
        self.assertEqual(sh.load_snap()["accounts"]["bloomo"]["value_jpy"], 7)
        self.zaim.assert_called_once_with(None)
        self.push.assert_called_once()

    def test_no_push_wins(self) -> None:
        self.run_main("--push-db", "--no-push-db")
        self.push.assert_not_called()

    def test_one_side_and_display_flags(self) -> None:
        self.run_main("--sbi-only", "--headless", "--no-push-db")
        self.zaim.assert_called_once_with(True)
        self.mf.assert_not_called()
        self.run_main("--bloomo-only", "--headed", "--no-push-db")
        self.mf.assert_called_once_with(False)
        self.zaim.assert_called_once()

    def test_failure_keeps_previous_and_continues(self) -> None:
        sh.save_snap({"accounts": {"sbi_index": {"value_jpy": 5, "funds": [{"name": "前回"}]}}})
        self.zaim.side_effect = RuntimeError("画面が開けない")
        self.push.side_effect = RuntimeError("DB")
        code, _, err = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("sbi_index holdings FAIL: 画面が開けない", err)
        self.assertIn("supabase FAIL: DB", err)
        accounts = sh.load_snap()["accounts"]
        self.assertEqual((accounts["sbi_index"]["value_jpy"], accounts["sbi_index"]["error"]), (5, "画面が開けない"))
        self.assertEqual(accounts["bloomo"]["value_jpy"], 7)


if __name__ == "__main__":
    unittest.main()
