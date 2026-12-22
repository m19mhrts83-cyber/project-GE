"""jarvis_chuden_miraiz_card_register.py の単体テスト（アイテム570）。

本番サイト・ネットワーク・本物の個人値は使わない（値はすべて架空）。
- 設定の読込・名前の分け方・引数・入力の組み立て・--dry-run は Python だけで確かめる。
- Playwright が入っていれば、手元の見本 HTML に headless で入れて「確認画面の手前で止まる」までを確かめる。
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "jarvis_chuden_miraiz_card_register.py"
EXAMPLE = ROOT / ".jarvis_state" / "chuden_miraiz_contracts.example.json"
FIXTURE = ROOT / "scripts" / "tests" / "fixtures" / "chuden_miraiz_form_dummy.html"

FAKE_ENV = {
    "PERSONAL_NAME": "山田太郎",
    "PERSONAL_NAME_FAMILY": "山田",
    "PERSONAL_NAME_KANA_FAMILY": "ヤマダ",
    "PERSONAL_NAME_KANA_GIVEN": "タロウ",
    "PERSONAL_PHONE": "00000000000",
    "CHUDEN_MIRAIZ_BILLING_POSTAL": "000-0002",
    "HOME_ADDRESS_BANTI": "３",
    "CHUDEN_MIRAIZ_NOTIFY_EMAIL": "owner@example.com",
    "OLIVE_FLEXIBLE_PAY_CREDIT_NUMBER": "9000 1111 2222 1234",
    "OLIVE_FLEXIBLE_PAY_CREDIT_EXPIRY": "01/30",
    "OLIVE_FLEXIBLE_PAY_CREDIT_CVC": "987",
    "OLIVE_FLEXIBLE_PAY_CREDIT_HOLDER": "TARO YAMADA",
}
_ENV_PREFIXES = ("PERSONAL_", "CHUDEN_MIRAIZ_", "OLIVE_FLEXIBLE_PAY_", "HOME_")


def clean_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(_ENV_PREFIXES)}
    env.update(extra or {})
    return env


def load_module():
    spec = importlib.util.spec_from_file_location("chuden_card_register_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def example_state() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class StaticTest(unittest.TestCase):
    def setUp(self):
        self.body = SCRIPT.read_text(encoding="utf-8")

    def test_no_hardcoded_home_or_mail(self):
        self.assertIsNone(re.search(r"/Users/[^/\s\"']+", self.body))
        self.assertIsNone(re.search(r"/home/[^/\s\"']+", self.body))
        self.assertIsNone(re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", self.body))

    def test_no_fixed_contract_ids_or_card_digits(self):
        # 契約 id・カード下4桁・番地は state / 環境変数へ。コードに4桁以上の数字の決め打ちを置かない
        self.assertNotIn("_common\"", self.body)
        code = "\n".join(l for l in self.body.splitlines() if not l.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"[\"'][0-9０-９]{3,4}[\"']", code))

    def test_import_has_no_side_effect(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        out = tmp / "out"
        with mock.patch.dict(os.environ, {"CHUDEN_MIRAIZ_OUT_DIR": str(out)}):
            load_module()
        self.assertFalse(out.exists())

    def test_usage_in_docstring(self):
        doc = load_module().__doc__
        for key in ["目的", "前提", "設定の置き場", "実行例", "--dry-run", "--submit", "--headed",
                    "CHUDEN_MIRAIZ_STATE", "CHUDEN_MIRAIZ_OUT_DIR", "headless", "テスト"]:
            self.assertIn(key, doc)

    def test_example_state_is_fake(self):
        st = example_state()
        self.assertGreaterEqual(len(st["contracts"]), 2)
        for c in st["contracts"]:
            self.assertTrue(set(c["customer_no"]) <= {"0", "1"})


class NameSplitTest(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.env = clean_env(FAKE_ENV)

    def test_family_from_env(self):
        self.assertEqual(self.m.split_person_name("山田太郎", self.env), ("山田", "太郎"))
        self.assertEqual(self.m.split_kana_name("ヤマダ タロウ", self.env), ("ヤマダ", "タロウ"))

    def test_long_family_from_env(self):
        env = clean_env({"PERSONAL_NAME_FAMILY": "長谷川", "PERSONAL_NAME_KANA_FAMILY": "ハセガワ"})
        self.assertEqual(self.m.split_person_name("長谷川花子", env), ("長谷川", "花子"))
        self.assertEqual(self.m.split_kana_name("ハセガワハナコ", env), ("ハセガワ", "ハナコ"))

    def test_corp(self):
        self.assertEqual(self.m.split_person_name("株式会社見本", self.env), ("株式会社", "見本"))
        self.assertEqual(self.m.split_kana_name("カブシキガイシャミホン", self.env), ("カブシキガイシャ", "ミホン"))

    def test_fallback_without_env(self):
        env = clean_env()
        self.assertEqual(self.m.split_person_name("佐藤次郎", env), ("佐藤", "次郎"))
        # 従来どおり先頭4文字で切る
        self.assertEqual(self.m.split_kana_name("サトウジロウ", env), ("サトウジ", "ロウ"))
        self.assertEqual(self.m.split_person_name("あ", env), ("あ", ""))

    def test_family_only_is_not_split_to_empty(self):
        self.assertEqual(self.m.split_person_name("山田", self.env), ("山田", ""))


class HelpersTest(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_customer_no(self):
        self.assertEqual(self.m.split_customer_no("000-0000-00-00-0-1"), ["000", "0000", "00", "00", "0", "1"])
        self.assertEqual(self.m.split_customer_no("12"), ["12"])

    def test_card_exp(self):
        self.assertEqual(self.m.split_card_exp("01/30"), ("01", "30"))
        self.assertEqual(self.m.split_card_exp("01/2030"), ("01", "30"))
        self.assertEqual(self.m.split_card_exp("0130"), ("01", "30"))

    def test_mask_tail(self):
        self.assertEqual(self.m.mask_tail("0000000000001"), "*********0001")
        self.assertEqual(self.m.mask_tail("12"), "**")
        self.assertEqual(self.m.mask_tail(""), "")

    def test_is_corporate(self):
        st = example_state()["contracts"]
        self.assertFalse(self.m.is_corporate(st[0]))
        self.assertTrue(self.m.is_corporate(st[1]))
        self.assertTrue(self.m.is_corporate({"contract_holder": "株式会社見本"}))
        self.assertFalse(self.m.is_corporate({"contract_holder": "株式会社見本", "is_corporate": False}))

    def test_contract_ids(self):
        st = example_state()
        self.assertEqual(self.m.contract_ids(st, None), ["sample_a_common"])
        self.assertEqual(self.m.contract_ids(st, "all"), ["sample_a_common", "sample_b_common"])
        self.assertEqual(self.m.contract_ids(st, "x"), ["x"])
        self.assertEqual(self.m.contract_ids({"contracts": []}, None), [])

    def test_parse_args_defaults(self):
        a = self.m.parse_args([])
        self.assertIsNone(a.contract)
        self.assertFalse(a.dry_run or a.submit or a.headed)
        a = self.m.parse_args(["--contract", "all", "--dry-run", "--state", "s.json", "--out-dir", "o"])
        self.assertEqual((a.contract, a.dry_run, a.state, a.out_dir), ("all", True, "s.json", "o"))

    def test_messages_db_env(self):
        with mock.patch.dict(os.environ, {"CHUDEN_MIRAIZ_MESSAGES_DB": "/nonexistent/chat.db"}):
            self.assertEqual(str(self.m.messages_db_path()), "/nonexistent/chat.db")
            self.assertIsNone(self.m.sms_otp())


class BuildInputsTest(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.c = example_state()["contracts"][0]

    def test_values_come_from_env_and_state(self):
        inp = self.m.build_inputs(self.c, clean_env(FAKE_ENV))
        self.assertFalse(inp["is_corp"])
        self.assertEqual(inp["holder_split"], ("山田", "太郎"))
        self.assertEqual(inp["applicant_kana_split"], ("ヤマダ", "タロウ"))
        self.assertEqual(inp["supply_zip"], ("000", "0000"))
        self.assertEqual(inp["billing_zip"], ("000", "0002"))
        self.assertEqual(inp["supply_banti"], "１")
        self.assertEqual(inp["supply_build"], "見本アパートA")
        self.assertEqual(inp["phone"], "00000000000")
        self.assertEqual(inp["notify_email"], "owner@example.com")
        self.assertEqual(inp["card_no"], "9000111122221234")

    def test_web_number_and_postal_fallback(self):
        env = clean_env(dict(FAKE_ENV, OLIVE_FLEXIBLE_PAY_CREDIT_NUMBER_WEB="9999", HOME_POSTAL_CODE="000-0003"))
        del env["CHUDEN_MIRAIZ_BILLING_POSTAL"]
        inp = self.m.build_inputs(self.c, env)
        self.assertEqual(inp["card_no"], "9999")
        self.assertEqual(inp["billing_postal"], "000-0003")

    def test_banti_env_fallback(self):
        c = json.loads(json.dumps(self.c))
        del c["supply_location"]["banti"]
        env = clean_env(dict(FAKE_ENV, CHUDEN_MIRAIZ_SUPPLY_BANTI="９"))
        self.assertEqual(self.m.build_inputs(c, env)["supply_banti"], "９")

    def test_no_personal_default_without_env(self):
        inp = self.m.build_inputs({"id": "x"}, clean_env())
        self.assertEqual(inp["applicant_name"], "")
        self.assertEqual(inp["notify_email"], "")
        self.assertEqual(inp["supply_banti"], "")


class _StateDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = self.tmp / "contracts.json"
        self.state.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        self.out = self.tmp / "out"
        p = mock.patch.dict(os.environ, clean_env(FAKE_ENV), clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.m = load_module()


class DryRunTest(_StateDir):
    def run_main(self, *args):
        buf = StringIO()
        with redirect_stdout(buf):
            rc = self.m.main(["--state", str(self.state), "--out-dir", str(self.out), *args])
        return rc, buf.getvalue()

    def test_dry_run_default_contract(self):
        rc, out = self.run_main("--dry-run")
        self.assertEqual(rc, 0)
        res = json.loads((self.out / "register_results.json").read_text(encoding="utf-8"))["results"]
        self.assertEqual([r["contract_id"] for r in res], ["sample_a_common"])
        dr = res[0]["dry_run"]
        self.assertEqual(dr["card_last4"], "1234")
        self.assertEqual(dr["supply_banti"], "１")
        # カード番号・CVC・契約番号の全桁は出さない
        for secret in ("9000111122221234", "987", "0000000000000"):
            self.assertNotIn(secret, out)
        self.assertIn("*********0000", out)
        st = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertIn("card_register_attempt", st["jarvis_actions_done"])

    def test_all_skips_cancelled(self):
        rc, _ = self.run_main("--dry-run", "--contract", "all")
        self.assertEqual(rc, 0)
        res = json.loads((self.out / "register_results.json").read_text(encoding="utf-8"))["results"]
        self.assertEqual(res[1]["status"], "skipped_cancelled")

    def test_unknown_contract(self):
        rc, _ = self.run_main("--dry-run", "--contract", "nope")
        self.assertEqual(rc, 1)

    def test_missing_card_stops_before_browser(self):
        os.environ.pop("OLIVE_FLEXIBLE_PAY_CREDIT_CVC")
        rc, _ = self.run_main()
        self.assertEqual(rc, 2)
        res = json.loads((self.out / "register_results.json").read_text(encoding="utf-8"))["results"]
        self.assertIn("カード env 未設定", res[0]["errors"])
        self.assertEqual(res[0]["screenshots"], [])

    def test_missing_banti_stops_before_browser(self):
        st = json.loads(self.state.read_text(encoding="utf-8"))
        del st["contracts"][0]["supply_location"]["banti"]
        self.state.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        rc, _ = self.run_main()
        self.assertEqual(rc, 2)
        res = json.loads((self.out / "register_results.json").read_text(encoding="utf-8"))["results"]
        self.assertTrue(any("番地" in e for e in res[0]["errors"]))


def _has_chromium() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return True
    except Exception:
        return False


@unittest.skipUnless(_has_chromium(), "Playwright chromium が無い環境では飛ばす")
class HeadlessFixtureTest(_StateDir):
    """本番の代わりに見本 HTML へ headless で入れる。--submit なしなので次へは押さない。"""

    def test_unlock_and_fill_helpers(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            page = b.new_page()
            page.goto(FIXTURE.as_uri())
            self.m.unlock_form(page)
            self.assertTrue(page.locator("#riyoKiyakuFlg").is_checked())
            self.assertTrue(page.locator("#keiyakuLastName").is_enabled())
            self.m.fill_customer_fields(page, "0000000000001")
            self.assertEqual(page.locator('input[name="keiyakuKid1"]').input_value(), "000")
            self.assertEqual(page.locator('input[name="keiyakuKid6"]').input_value(), "1")
            b.close()

    def test_preview_stops_before_next(self):
        self.m.FORM_URL = FIXTURE.as_uri()
        self.m.OUT = self.out
        c = example_state()["contracts"][0]
        with redirect_stdout(StringIO()):
            r = self.m.register_contract(c, dry_run=False, submit=False, headless=True)
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["status"], "preview_stopped")
        self.assertTrue(Path(r["screenshots"][0]).is_file())


if __name__ == "__main__":
    unittest.main()
