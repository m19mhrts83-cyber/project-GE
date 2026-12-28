"""運営相談フォームの転記: 設定・値の組み立て・画面の進め方（ブラウザ・ネット・DB なし）。値はすべて架空。

Playwright は偽物に差し替え、何を入れたか・送信につながる操作をしていないかを見る。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_re_ops_form_fill as ff  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
URL = "http://127.0.0.1:8000/"
SECRET = "example-service-role"
DRAFT = {
    "form_url": URL,
    "filled": [
        {"id": "name", "label": "姓名", "value": "架空太郎"},
        {"id": "gas", "label": "現状のガス状況", "value": "都市ガスひみつ"},
    ],
}


class FakeLocator:
    def __init__(self, page, key, found):
        self.page, self.key, self.found = page, key, found

    @property
    def first(self):
        return self

    def count(self):
        return int(self.found)

    def evaluate(self, _js):
        return "TEXTAREA"

    def fill(self, value):
        self.page.filled[self.key] = value

    # click・press は持たない。呼べば AttributeError になる


class FakePage:
    def __init__(self, labels=("ガス状況",), ids=("#seimei1", "#seimei2"), fail_goto=False):
        self.labels, self.ids, self.fail_goto = labels, ids, fail_goto
        self.filled, self.waits, self.opened = {}, [], []

    def goto(self, url, wait_until=None, timeout=None):
        if self.fail_goto:
            raise RuntimeError("boom")
        self.opened.append((url, timeout))

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def locator(self, sel):
        return FakeLocator(self, sel, sel in self.ids)

    def get_by_label(self, pattern, exact=False):
        hit = next((x for x in self.labels if pattern.search(x)), None)
        return FakeLocator(self, hit, hit is not None)

    def evaluate(self, _js, _args):
        return False


class FakePlaywright:
    def __init__(self, page):
        self.page, self.headless, self.routes, self.closed, self.stopped = page, None, [], 0, 0
        self.chromium = self

    def start(self):
        return self

    def launch(self, headless):
        self.headless = headless
        return self

    def new_context(self, locale):
        return self

    def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    def new_page(self):
        return self.page

    def close(self):
        self.closed += 1

    def stop(self):
        self.stopped += 1

    def installed(self):
        mod = types.ModuleType("playwright.sync_api")
        mod.sync_playwright = lambda: self
        return mock.patch.dict(sys.modules, {"playwright": types.ModuleType("playwright"), "playwright.sync_api": mod})


class Base(unittest.TestCase):
    """本物の .env.jarvis_private を読まないよう、設定の読み先を架空の辞書に替える。"""

    def setUp(self):
        self.env = {}
        p = mock.patch.object(ff, "personal_value", side_effect=lambda k: self.env.get(k, ""))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, ff, "_KEEP_BROWSER", None)
        self.addCleanup(setattr, ff, "_KEEP_PW", None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.draft = Path(tmp.name) / "draft.json"
        self.draft.write_text(json.dumps(DRAFT), encoding="utf-8")

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ff.main(list(argv))
        return code, out.getvalue()


class SettingsTest(Base):
    def test_defaults(self):
        self.assertEqual(ff.load_settings(), ff.Settings("", 90000, 1500, 2000))

    def test_override(self):
        self.env.update(KURASHIFT_FORM_FILL_URL=URL, KURASHIFT_FORM_FILL_PAGE_TIMEOUT_MS="5000",
                        KURASHIFT_FORM_FILL_LOAD_WAIT_MS="0")
        self.assertEqual(ff.load_settings(), ff.Settings(URL, 5000, 0, 2000))

    def test_bad_values_name_the_key_only(self):
        for key, value in (("KURASHIFT_FORM_FILL_PAGE_TIMEOUT_MS", "0"), ("KURASHIFT_FORM_FILL_LOAD_WAIT_MS", "1.5s"),
                           ("KURASHIFT_FORM_FILL_URL", "https://evil.example/f/1"),
                           ("KURASHIFT_FORM_FILL_URL", "https://form.os7.biz.example/f/1")):
            with self.subTest(key=key, value=value):
                self.env.clear()
                self.env[key] = value
                with self.assertRaises(ff.ConfigError) as cm:
                    ff.load_settings()
                self.assertIn(key, str(cm.exception))
                self.assertNotIn(value, str(cm.exception).replace("0 ", ""))

    def test_reads_env_file(self):
        env_file = self.draft.with_name("env")
        env_file.write_text("export KURASHIFT_FORM_FILL_CLOSE_WAIT_MS=7\n", encoding="utf-8")
        import jarvis_personal_config as personal

        with mock.patch.object(ff, "personal_value", personal.personal_value), \
                mock.patch.dict(os.environ, {"JARVIS_ENV_FILE": str(env_file)}, clear=True), \
                mock.patch.object(Path, "home", return_value=self.draft.parent):
            self.assertEqual(ff.setting("KURASHIFT_FORM_FILL_CLOSE_WAIT_MS"), "7")

    def test_form_url_order(self):
        yaml_url = ff.yaml_form_url()
        self.assertRegex(yaml_url, r"^https://form\.os7\.biz/")
        self.assertEqual(ff.resolve_form_url({}, ff.Settings()), yaml_url)
        self.assertEqual(ff.resolve_form_url({"form_url": URL}, ff.Settings()), URL)
        self.assertEqual(ff.resolve_form_url({"form_url": yaml_url}, ff.Settings(form_url=URL)), URL)
        with self.assertRaises(ff.ConfigError):
            ff.resolve_form_url({"form_url": "https://evil.example/"}, ff.Settings())

    def test_check_config_hides_secrets(self):
        self.env.update(JARVIS_SUPABASE_SERVICE_ROLE_KEY=SECRET, PERSONAL_NAME_FAMILY="架空")
        code, out = self.run_main("--check-config")
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET, out)
        self.assertNotIn("架空", out)
        report = json.loads(out)
        self.assertEqual(report["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], "設定あり")
        self.assertEqual(report["JARVIS_SUPABASE_URL"], "未設定")

    def test_example_env_lists_every_setting_without_values(self):
        text = (REPO / "config" / "jarvis_kurashift_re_ops_form_fill.example.env").read_text(encoding="utf-8")
        for key in ff.SECRET_KEYS + ff.NAME_KEYS:
            self.assertIn(f"\n{key}=\n", text)
        for name in ("PAGE_TIMEOUT_MS", "LOAD_WAIT_MS", "CLOSE_WAIT_MS"):
            self.assertIn(f"# KURASHIFT_FORM_FILL_{name}={getattr(ff.Settings(), name.lower())}\n", text)

    def test_no_home_path_in_source(self):
        self.assertNotIn("/Users/", Path(ff.__file__).read_text(encoding="utf-8"))


class ValuesTest(Base):
    def test_filled_skips_blank_and_uses_id_as_label(self):
        got = ff.load_filled({"filled": [{"id": "gas", "value": " 都市ガス "}, {"id": "x", "label": "空", "value": ""}, "壊れた行"]})
        self.assertEqual(got, [{"id": "gas", "label": "gas", "value": "都市ガス"}])

    def test_markdown_fallback(self):
        got = ff.load_filled({"filled": [], "markdown": "見出し\n· [auto] 築年数: 築30年\n· 駐車場: 2台\n"})
        self.assertEqual([(x["label"], x["value"]) for x in got], [("築年数", "築30年"), ("駐車場", "2台")])

    def test_missing_draft(self):
        for draft in (None, {}, {"filled": []}):
            with self.subTest(draft=draft), self.assertRaises(ff.ConfigError):
                ff.load_filled(draft)

    def test_split_name(self):
        for full, want in (("架空 太郎", ("架空", "太郎")), ("架空　太郎", ("架空", "太郎")), ("架空太郎", ("架空", "太郎")),
                           ("佐々木花子", ("佐々木", "花子")), ("架空", ("架空", "")), ("", ("", ""))):
            with self.subTest(full=full):
                self.assertEqual(ff._split_name(full), want)

    def test_split_name_uses_settings(self):
        self.env["PERSONAL_NAME_FAMILY"] = "長谷川"
        self.assertEqual(ff._split_name("長谷川花子"), ("長谷川", "花子"))
        self.env["PERSONAL_NAME_GIVEN"] = "次郎"
        self.assertEqual(ff._split_name("架空太郎"), ("長谷川", "次郎"))

    def test_label_needles(self):
        self.assertEqual(ff._label_needles("至急度（練習か、本番か）", "urgency"), ["至急度（練習か、本番か）", "至急度"])
        self.assertIn("メールアドレス", ff._label_needles("連絡先", "email"))

    def test_build_result_status(self):
        self.assertEqual(ff.build_result(2, [], [])["status"], "filled_pending_submit")
        partial = ff.build_result(1, [f"欄{i}" for i in range(9)], ["n"])
        self.assertEqual((partial["status"], partial["failed_count"]), ("partial_pending_submit", 9))
        self.assertTrue(partial["note"].endswith("欄7…"))
        self.assertEqual(ff.build_result(0, ["欄"], [])["status"], "failed")


class BrowserTest(Base):
    def go(self, page, *argv):
        pw = FakePlaywright(page)
        with pw.installed():
            code, out = self.run_main("--draft-json", str(self.draft), *argv)
        return pw, code, out

    def test_default_is_headless_and_closes(self):
        page = FakePage()
        pw, code, out = self.go(page)
        self.assertEqual(code, 0)
        self.assertIs(pw.headless, True)
        self.assertEqual((pw.closed, pw.stopped), (1, 1))
        self.assertEqual(page.filled, {"#seimei1": "架空", "#seimei2": "太郎", "ガス状況": "都市ガスひみつ"})
        self.assertEqual((page.opened, page.waits), ([(URL, 90000)], [1500, 2000]))
        result = json.loads(out.split("KURASHIFT_RESULT:")[1])
        self.assertEqual((result["status"], result["filled_count"]), ("filled_pending_submit", 3))

    def test_headless_blocks_anything_but_reading(self):
        pw, _, _ = self.go(FakePage())
        ((pattern, handler),) = pw.routes
        self.assertEqual(pattern, "**/*")
        for method, want in (("GET", "continue_"), ("HEAD", "continue_"), ("POST", "abort"), ("PUT", "abort")):
            route = mock.Mock()
            route.request.method = method
            handler(route)
            self.assertEqual([c[0] for c in route.method_calls], [want])

    def test_headed_does_not_block(self):
        # 本人が見直して送信する画面なので、通信は止めない
        pw, _, _ = self.go(FakePage(), "--headed", "--keep-open-sec", "0")
        self.assertIs(pw.headless, False)
        self.assertEqual((pw.routes, pw.closed), ([], 1))

    def test_leave_open_prints_result_before_waiting(self):
        with mock.patch.object(ff.time, "sleep", side_effect=KeyboardInterrupt) as sleep:
            pw, code, out = self.go(FakePage(), "--headed", "--leave-open")
        self.assertEqual((code, sleep.call_count, pw.closed, pw.stopped), (0, 1, 1, 1))
        self.assertLess(out.index("KURASHIFT_RESULT:"), out.index("# leave-open: keeping"))

    def test_browser_closed_on_error(self):
        pw = FakePlaywright(FakePage(fail_goto=True))
        with pw.installed(), self.assertRaises(RuntimeError):
            self.run_main("--draft-json", str(self.draft), "--headed", "--leave-open")
        self.assertEqual((pw.closed, pw.stopped), (1, 1))

    def test_missing_fields_are_reported(self):
        _, code, out = self.go(FakePage(labels=()))
        self.assertEqual(code, 0)
        result = json.loads(out.split("KURASHIFT_RESULT:")[1])
        self.assertEqual((result["status"], result["failed"]), ("partial_pending_submit", ["現状のガス状況"]))
        _, code, _ = self.go(FakePage(labels=(), ids=()))
        self.assertEqual(code, 1)

    def test_log_hides_values_unless_asked(self):
        _, _, out = self.go(FakePage())
        self.assertIn("現状のガス状況: 7文字", out)
        self.assertNotIn("ひみつ", out)
        self.assertNotIn("架空", out)
        _, out = self.run_main("--draft-json", str(self.draft), "--dry-run", "--show-values")
        self.assertIn("都市ガスひみつ", out)


class CliTest(Base):
    def test_dry_run_never_starts_browser(self):
        with mock.patch.object(ff, "fill_form", side_effect=AssertionError):
            code, out = self.run_main("--draft-json", str(self.draft), "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("dry-run", out)

    def test_bad_arguments(self):
        for argv in ([], ["--draft-json", str(self.draft), "--apply"], ["--deal-id", "d", "--headed", "--headless"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                ff.main(argv)
            self.assertEqual(cm.exception.code, 2)

    def test_config_errors_are_short_messages(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_main("--deal-id", "d-1")
        self.assertIn("JARVIS_SUPABASE_URL", str(cm.exception))
        self.draft.write_text("{", encoding="utf-8")
        with self.assertRaises(SystemExit) as cm:
            self.run_main("--draft-json", str(self.draft))
        self.assertIn("--draft-json", str(cm.exception))

    def test_deal_apply_saves_counts_only(self):
        deal = {"id": "d-1", "summary_json": {"ops_form_draft": DRAFT, "other": 1}}
        sb = mock.MagicMock()
        table = sb.table.return_value
        table.select.return_value.eq.return_value.maybe_single.return_value.execute.return_value.data = deal
        inquiry = types.ModuleType("jarvis_kurashift_re_inquiry")
        inquiry.get_deal = lambda _sb, _id: deal
        pw = FakePlaywright(FakePage())
        with pw.installed(), mock.patch.object(ff, "sb_client", return_value=sb), \
                mock.patch.dict(sys.modules, {"jarvis_kurashift_re_inquiry": inquiry}):
            code, _ = self.run_main("--deal-id", "d-1", "--apply")
        self.assertEqual(code, 0)
        saved = table.update.call_args[0][0]["summary_json"]
        self.assertEqual(saved["other"], 1)
        self.assertEqual(saved["ops_form_fill"]["filled_count"], 3)
        self.assertNotIn("ひみつ", json.dumps(saved["ops_form_fill"], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
