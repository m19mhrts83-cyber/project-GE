"""S9 管理会社開拓リスト（jarvis_kurashift_mgmt_vendor_list）の単体テスト。

ネットワーク・ブラウザ・Supabase・OneDrive には触れない。台帳は一時フォルダの YAML、
Excel は一時フォルダに作る偽の表、個人の値は環境変数の差し替えで渡す（値はすべてダミー）。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_mgmt_vendor_list as ml  # noqa: E402

DUMMY_OWNER = "テスト"
DUMMY_PHONE = "000-0000-0000"


def _vendor(vid: str, **kw):
    row = {
        "id": vid,
        "name": f"架空管理{vid}",
        "status": "pending",
        "channel": "email",
        "property_lane": "kita_shiga",
        "contact_email": "",
        "url": "",
    }
    row.update(kw)
    return row


class _TempLedger(unittest.TestCase):
    """一時 YAML を台帳にし、Supabase・共有フォルダ設定・非公開設定を切り離す。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ledger = self.dir / "ledger.yaml"
        env = {
            "JARVIS_VENDOR_LEDGER_BACKEND": "",
            "OWNER_NAME": DUMMY_OWNER,
            "MGMT_SHARE_URL_COMMON": "https://example.com/common",
            "MGMT_SHARE_URL_KITA": "https://example.com/kita",
            "MGMT_SHARE_URL_MIDORI": "https://example.com/midori",
            ml.LANE_TEXT_ENV: "",
        }
        patches = [
            mock.patch.dict(os.environ, env),
            mock.patch.object(ml, "LIST_PATH", self.ledger),
            mock.patch.object(ml, "SHARE_CFG_PATH", self.dir / "no_share.yaml"),
            mock.patch.object(ml, "EXAMPLE_PATH", self.dir / "no_example.yaml"),
            mock.patch.object(ml.private_config, "owner_mobile", return_value=DUMMY_PHONE),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def write_ledger(self, vendors):
        self.ledger.write_text(
            yaml.safe_dump({"settings": {}, "vendors": vendors}, allow_unicode=True),
            encoding="utf-8",
        )

    def read_ledger(self):
        return yaml.safe_load(self.ledger.read_text(encoding="utf-8"))


class DefaultXlsxTest(unittest.TestCase):
    def test_env_path_wins(self):
        env = {ml.XLSX_ENV: "/tmp/dummy/list.xlsx", ml.ONEDRIVE_ROOT_ENV: "/tmp/od"}
        self.assertEqual(ml.default_xlsx(env, home=Path("/h")), Path("/tmp/dummy/list.xlsx"))

    def test_onedrive_root_then_home(self):
        self.assertEqual(
            ml.default_xlsx({ml.ONEDRIVE_ROOT_ENV: "/tmp/od"}, home=Path("/h")),
            Path("/tmp/od") / ml.XLSX_REL_DEFAULT,
        )
        self.assertEqual(
            ml.default_xlsx({}, home=Path("/h")),
            Path("/h") / ml.ONEDRIVE_ROOT_DEFAULT / ml.XLSX_REL_DEFAULT,
        )

    def test_blank_env_is_ignored(self):
        got = ml.default_xlsx({ml.XLSX_ENV: "  ", ml.ONEDRIVE_ROOT_ENV: ""}, home=Path("/h"))
        self.assertEqual(got, Path("/h") / ml.ONEDRIVE_ROOT_DEFAULT / ml.XLSX_REL_DEFAULT)

    def test_no_home_literal_in_source(self):
        src = Path(ml.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(src, r"/(?:Users|home)/[^/\s\"']+")


class LaneTextTest(unittest.TestCase):
    def test_defaults(self):
        t = ml.lane_texts({})
        self.assertEqual(set(t), set(ml.AREA_PHRASE))
        for lane in ml.AREA_PHRASE:
            self.assertEqual(t[lane]["area_phrase"], ml.AREA_PHRASE[lane])
            self.assertEqual(t[lane]["subject_area"], ml.SUBJECT_AREA[lane])

    def test_override_partial(self):
        raw = json.dumps(
            {"kita_shiga": {"area_phrase": "架空市東区", "subject_area": "架空市"},
             "unknown_lane": {"area_phrase": "x"}},
            ensure_ascii=False,
        )
        t = ml.lane_texts({ml.LANE_TEXT_ENV: raw})
        self.assertEqual(t["kita_shiga"], {"area_phrase": "架空市東区", "subject_area": "架空市"})
        self.assertEqual(t["midori_caramel"]["area_phrase"], ml.AREA_PHRASE["midori_caramel"])
        self.assertNotIn("unknown_lane", t)

    def test_broken_json_falls_back_without_echo(self):
        err = io.StringIO()
        with redirect_stderr(err):
            t = ml.lane_texts({ml.LANE_TEXT_ENV: "{not json SECRET-ish"})
        self.assertEqual(t["kita_shiga"]["area_phrase"], ml.AREA_PHRASE["kita_shiga"])
        self.assertNotIn("SECRET-ish", err.getvalue())

    def test_subject(self):
        t = ml.lane_texts({})
        s = ml.precheck_subject("midori_caramel", "仮名", t)
        self.assertTrue(s.startswith("【空室対策のご相談】" + ml.SUBJECT_AREA["midori_caramel"]))
        self.assertTrue(s.endswith("所有している仮名です"))
        # 未知のレーンは北区側の既定
        self.assertIn(ml.SUBJECT_AREA["kita_shiga"], ml.precheck_subject("x", "仮名", t))


class OwnerNameTest(unittest.TestCase):
    def test_from_personal_value(self):
        with mock.patch.object(ml, "personal_value", return_value=" 仮名 "):
            self.assertEqual(ml.owner_name(), "仮名")

    def test_fallback(self):
        err = io.StringIO()
        with mock.patch.object(ml, "personal_value", return_value=""), redirect_stderr(err):
            self.assertEqual(ml.owner_name(), ml.OWNER_NAME_FALLBACK)
        self.assertIn("OWNER_NAME", err.getvalue())


class PureLogicTest(unittest.TestCase):
    def test_infer_property_lane(self):
        self.assertEqual(ml.infer_property_lane(explicit="both"), "both")
        self.assertEqual(ml.infer_property_lane(explicit="緑区"), "midori_caramel")
        self.assertEqual(ml.infer_property_lane(city="名古屋市北区"), "kita_shiga")
        self.assertEqual(ml.infer_property_lane(notes="緑区の物件"), "midori_caramel")
        self.assertEqual(ml.infer_property_lane(), "kita_shiga")

    def test_status_from_excel(self):
        f = ml._status_from_excel_contact
        base = dict(notes="", method="", date_cell="", flyer="", photo="", reply="", result="", memo="")
        self.assertEqual(f(**base), "pending")
        self.assertEqual(f(**{**base, "method": "メール"}), "contacted")
        self.assertEqual(f(**{**base, "result": "一般仲介で募集する"}), "replied")
        self.assertEqual(f(**{**base, "notes": "戸別管理不可"}), "skip")

    def test_email_domain_ignores_free_mail(self):
        self.assertEqual(ml.email_domain({"contact_email": "a@Example.CO.JP"}), "example.co.jp")
        self.assertEqual(ml.email_domain({"contact_email": "a@gmail.com"}), "")  # public-ok: フリーメールの判定の見本（架空の宛先）
        self.assertEqual(ml.email_domain({"contact_email": "no-at"}), "")

    def test_duplicate_contact_reason(self):
        a = _vendor("a", contact_email="x@example.com", status="contacted")
        b = _vendor("b", contact_email="y@example.com")
        c = _vendor("c", contact_email="z@example.org")
        self.assertIn("同一メールドメイン", ml.duplicate_contact_reason(b, [a], contacted_only=True))
        self.assertEqual(ml.duplicate_contact_reason(c, [a], contacted_only=True), "")

    def test_slug_id_is_stable(self):
        self.assertEqual(ml.slug_id("Dummy Co", "x"), ml.slug_id("Dummy Co", "x"))
        self.assertTrue(ml.slug_id("株", "").startswith("mgmt-"))


class NextPendingTest(_TempLedger):
    def test_enrich_uses_settings(self):
        self.write_ledger([
            _vendor("k1", contact_email="k1@example.com"),
            _vendor("m1", property_lane="midori_caramel", contact_email="m1@example.net"),
            _vendor("done", status="contacted", contact_email="d@example.org"),
        ])
        items = ml.next_pending(limit=2, balanced=True)
        self.assertEqual([v["id"] for v in items], ["k1", "m1"])
        k, m = items
        self.assertEqual(k["precheck"]["owner_phone"], DUMMY_PHONE)
        self.assertEqual(k["precheck"]["property_folder_url"], "https://example.com/kita")
        self.assertEqual(m["precheck"]["property_folder_url"], "https://example.com/midori")
        self.assertEqual(k["precheck"]["common_folder_url"], "https://example.com/common")
        self.assertTrue(k["precheck"]["subject"].endswith(f"{DUMMY_OWNER}です"))
        self.assertIn(ml.SUBJECT_AREA["midori_caramel"], m["precheck"]["subject"])

    def test_lane_text_env_reaches_output(self):
        self.write_ledger([_vendor("k1")])
        raw = json.dumps({"kita_shiga": {"area_phrase": "架空市", "subject_area": "架空市"}},
                         ensure_ascii=False)
        with mock.patch.dict(os.environ, {ml.LANE_TEXT_ENV: raw}):
            (item,) = ml.next_pending(limit=1)
        self.assertEqual(item["precheck"]["area_phrase"], "架空市")
        self.assertIn("架空市にアパート", item["precheck"]["subject"])

    def test_skips_same_domain_as_contacted(self):
        self.write_ledger([
            _vendor("done", status="contacted", contact_email="a@example.com"),
            _vendor("dup", contact_email="b@example.com"),
            _vendor("ok", contact_email="c@example.net"),
        ])
        stats: dict = {}
        items = ml.next_pending(limit=5, stats=stats)
        self.assertEqual([v["id"] for v in items], ["ok"])
        self.assertIn("dup", stats["skipped_duplicates"])

    def test_owner_phone_missing_does_not_stop(self):
        self.write_ledger([_vendor("k1")])
        err = io.StringIO()
        with mock.patch.object(
            ml.private_config, "owner_mobile",
            side_effect=ml.private_config.PrivateConfigError("missing"),
        ), redirect_stderr(err):
            (item,) = ml.next_pending(limit=1)
        self.assertEqual(item["precheck"]["owner_phone"], "")


class MarkTest(_TempLedger):
    def test_mark_dry_run_does_not_write(self):
        self.write_ledger([_vendor("k1")])
        before = self.ledger.read_bytes()
        out = ml.mark_vendor("k1", status="contacted", at="2026-01-02", dry_run=True)
        self.assertTrue(out["ok"])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_mark_writes_status_and_date(self):
        self.write_ledger([_vendor("k1")])
        out = ml.mark_vendor("k1", status="contacted", note="テスト", at="2026-01-02", dry_run=False)
        self.assertTrue(out["ok"])
        row = self.read_ledger()["vendors"][0]
        self.assertEqual(row["status"], "contacted")
        self.assertEqual(row["contacted_at"], "2026-01-02")

    def test_mark_rejects_bad_input(self):
        self.write_ledger([_vendor("k1")])
        self.assertFalse(ml.mark_vendor("k1", status="nope", dry_run=True)["ok"])
        self.assertFalse(ml.mark_vendor("k1", status="contacted", at="2026/1/2", dry_run=True)["ok"])
        self.assertFalse(ml.mark_vendor("missing", status="contacted", dry_run=True)["ok"])


class ImportXlsxTest(_TempLedger):
    def setUp(self):
        super().setUp()
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl なし")

    def _book(self) -> Path:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "G2"
        ws.append(["No.", "県", "市", "会社名", "URL", "備考", "mail", "方法", "物件レーン"])
        ws.append(["", "", "", "記入例", "", "", "", "", ""])
        ws.append([1, "架空県", "架空市北区", "架空管理A", "example.com", "", "a@example.com", "", "北区"])
        ws.append([2, "架空県", "架空市緑区", "架空管理B", "https://example.net", "", "", "メール", "緑区"])
        path = self.dir / "dummy.xlsx"
        wb.save(path)
        return path

    def test_import_dry_run(self):
        self.write_ledger([])
        before = self.ledger.read_bytes()
        out = ml.import_mgmt_xlsx(self._book(), dry_run=True)
        self.assertEqual((out["sheet"], out["added"], out["total"]), ("G2", 2, 2))
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_import_writes_rows(self):
        self.write_ledger([])
        ml.import_mgmt_xlsx(self._book(), dry_run=False)
        rows = {v["name"]: v for v in self.read_ledger()["vendors"]}
        self.assertEqual(set(rows), {"架空管理A", "架空管理B"})
        self.assertEqual(rows["架空管理A"]["url"], "https://example.com")
        self.assertEqual(rows["架空管理A"]["property_lane"], "kita_shiga")
        self.assertEqual(rows["架空管理B"]["property_lane"], "midori_caramel")
        self.assertEqual(rows["架空管理B"]["status"], "contacted")


class CliTest(_TempLedger):
    def _run(self, *argv):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["prog", *argv]), redirect_stdout(out):
            code = ml.main()
        return code, out.getvalue()

    def test_summary_json(self):
        self.write_ledger([_vendor("k1"), _vendor("m1", property_lane="midori_caramel")])
        code, out = self._run("--summary")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_next_does_not_print_env_names_values(self):
        self.write_ledger([_vendor("k1")])
        with mock.patch.dict(os.environ, {"JARVIS_SUPABASE_SERVICE_ROLE_KEY": "dummy-secret-value"}):
            code, out = self._run("--next", "1")
        self.assertEqual(code, 0)
        self.assertNotIn("dummy-secret-value", out)

    def test_import_default_path_follows_env(self):
        with mock.patch.dict(os.environ, {ml.XLSX_ENV: str(self.dir / "x.xlsx")}):
            self.assertEqual(ml.default_xlsx(), self.dir / "x.xlsx")


if __name__ == "__main__":
    unittest.main()
