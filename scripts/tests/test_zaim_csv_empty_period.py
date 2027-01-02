#!/usr/bin/env python3
"""アイテム880: 年明けの Zaim CSV。0 件（正常）と失敗を分ける。ブラウザは起動しない。

- 0 件の期間では Zaim がダウンロードを始めず「データがありません」を返す（実機確認 2027-01-02）。
- それを 180 秒待った TimeoutError → network_transient と誤分類していた。
- 1 月は前年分（前年 1/1〜12/31）も取り直す。
"""
import importlib.util
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
ZAIM_DIR = REPO / "215_kamiooya/C1_cursor/finance/zaim_budget_sync"
RUNNER_PATH = REPO / "launchd" / "zaim_csv_weekly_runner.sh"
RUNNER = RUNNER_PATH.read_text(encoding="utf-8")


def load_export():
    pw_sync = types.ModuleType("playwright.sync_api")
    pw_sync.Browser = pw_sync.BrowserContext = pw_sync.Page = object
    pw_sync.sync_playwright = None
    fakes = {"playwright": types.ModuleType("playwright"), "playwright.sync_api": pw_sync}
    spec = importlib.util.spec_from_file_location("zaim_csv_export_880_test", ZAIM_DIR / "zaim_csv_export.py")
    mod = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, fakes), mock.patch.object(sys, "path", [str(ZAIM_DIR), *sys.path]):
        spec.loader.exec_module(mod)
    return mod


EX = load_export()
DL_URL = "https://content.zaim.net/home/money/download"


class NoDataPageTests(unittest.TestCase):
    def test_no_data_page_is_recognised(self):
        self.assertTrue(EX.is_no_data_page(DL_URL, "ダウンロード\n\nデータがありません\n"))
        self.assertTrue(EX.is_no_data_page(DL_URL + "/?x=1", "データがありません"))

    def test_other_pages_are_not_no_data(self):
        # 同じ文言でも、ダウンロードの結果ページでなければ 0 件とは見ない
        self.assertFalse(EX.is_no_data_page("https://content.zaim.net/home/money", "データがありません"))
        self.assertFalse(EX.is_no_data_page(DL_URL, "ログイン"))
        self.assertFalse(EX.is_no_data_page("", ""))


class AwaitDownloadTests(unittest.TestCase):
    def run_await(self, *, download_at=None, no_data_at=None, timeout_sec=3.0):
        ticks = {"n": 0}

        def get_download():
            return "DL" if download_at is not None and ticks["n"] >= download_at else None

        def is_no_data():
            return no_data_at is not None and ticks["n"] >= no_data_at

        def sleep_ms(ms):
            ticks["n"] += 1

        return EX.await_download(get_download, is_no_data, sleep_ms, timeout_sec=timeout_sec, poll_ms=1000)

    def test_download_wins(self):
        self.assertEqual(self.run_await(download_at=1), "DL")

    def test_zero_rows_is_not_a_failure_type(self):
        with self.assertRaises(EX.ZaimNoData):
            self.run_await(no_data_at=1)
        self.assertFalse(issubclass(EX.ZaimNoData, EX.DownloadNotStarted))

    def test_neither_is_download_not_started_with_marker(self):
        with self.assertRaises(EX.DownloadNotStarted) as cm:
            self.run_await()
        self.assertIn("ZAIM_DOWNLOAD_NOT_STARTED", str(cm.exception))

    def test_exit_code_for_empty_is_3(self):
        self.assertEqual(EX.EXIT_NO_DATA, 3)


class RunnerTests(unittest.TestCase):
    def classify(self, log_text: str) -> str:
        start = RUNNER.index("classify_export_error() {")
        end = RUNNER.index("\n}\n", start) + 3
        func = RUNNER[start:end]
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "x.log"
            log.write_text(log_text, encoding="utf-8")
            out = subprocess.run(
                ["zsh", "-c", f'LOG="{log}"\n{func}\nclassify_export_error'],
                capture_output=True, text=True, check=True,
            )
        return out.stdout.strip()

    def test_not_started_is_not_network_transient(self):
        # 旧: TimeoutError の文字列だけで network_transient になっていた
        log = (
            "playwright._impl._errors.TimeoutError: Page.expect_download: Timeout 180000ms exceeded\n"
            "RuntimeError: ZAIM_DOWNLOAD_NOT_STARTED: 180秒待っても…\n"
        )
        self.assertEqual(self.classify(log), "download_not_started")

    def test_real_network_errors_keep_their_kind(self):
        self.assertEqual(self.classify("net::ERR_NETWORK_CHANGED at https://zaim.net\n"), "network_transient")
        self.assertEqual(self.classify("先に zaim_budget_apply.py --login を実行してください\n"), "session_expired")

    def test_exit_3_is_empty_not_failure(self):
        i = RUNNER.index('"$EXP_RC" -eq 3')
        j = RUNNER.index('"$EXP_RC" -ne 0')
        self.assertLess(i, j)  # 失敗判定より前に 0 件を外す
        self.assertIn("EMPTY_YEAR=1", RUNNER[i:j])
        self.assertIn("EXP_RC=0", RUNNER[i:j])

    def test_empty_year_does_not_stop_downstream(self):
        # 0 件の年は CSV 不在を失敗にせず、finance_metrics だけ飛ばす。KPI 書込み等は EMPTY_YEAR で囲わない
        self.assertIn('if [[ "$EMPTY_YEAR" -eq 0 ]]; then\n    if [[ ! -f "$CSV_OUT" ]]', RUNNER)
        for name in ("jarvis_energy_cf_collect.py", "jarvis_zaim_link_kpi.py\" --push",
                     "jarvis_zaim_watch_runner.py", "jarvis_dashboard_push.py"):
            k = RUNNER.index(name)
            self.assertNotIn("EMPTY_YEAR", RUNNER[max(0, k - 120):k], name)

    def test_prev_year_runs_in_january_and_is_independent(self):
        self.assertIn('PREV_YEAR=$((YEAR - 1))', RUNNER)
        self.assertIn('"$(date +%m)" == "01"', RUNNER)
        self.assertIn("ZAIM_CSV_PREV_YEAR", RUNNER)
        # 前年分は終了日なし（=12/31）で取る
        i = RUNNER.index('--year "$PREV_YEAR"')
        self.assertNotIn("--end-date", RUNNER[i:i + 120])
        # 前年分の失敗は今年分の取込みを止めない（exit しない）
        block = RUNNER[RUNNER.index("prev-year export: "):RUNNER.index('if [[ "$EMPTY_YEAR" -eq 0 ]]; then\n    if [[ ! -f')]
        self.assertNotIn("exit ", block)
        self.assertIn("PREV_FAIL_KIND", block)

    def test_prev_year_metrics_follow_the_refresh(self):
        self.assertIn('"$HEAVY" -eq 1 || "$PREV_REFRESHED" -eq 1', RUNNER)

    def test_runner_is_valid_zsh(self):
        subprocess.run(["zsh", "-n", str(RUNNER_PATH)], check=True)


if __name__ == "__main__":
    unittest.main()
