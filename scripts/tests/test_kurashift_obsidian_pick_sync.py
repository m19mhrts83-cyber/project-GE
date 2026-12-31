"""jarvis_kurashift_obsidian_pick_sync の単体テスト（アイテム570）。

一時フォルダ・ダミーのノート・偽の Supabase だけを使う。本物の Supabase・Drive・ネットワーク・
ブラウザには触れない。値はすべて例（実在の物件・人・アカウントではない）。
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import jarvis_kurashift_obsidian_pick_sync as pick  # noqa: E402

PICK_REL = Path("01_Journaling/☆Real_Estate_Pick")

NOTE = """---
type: s3_supply
verdict: go
address: 例県例市見本町1丁目
city: 例市
deal_id: 未取得
s5_line: 年代=30代 / 間取り=3DK / 家賃帯=5.0-6.0万 / 駐車場=要 / 層=ファミリー
updated: 2026-01-01
rent_conservative_man: 5.2
---
## 判定
- 判定: **GO**
- 理由1行: 例の理由
## 物件
- 物件: 木造2階建 3DK
- 家賃: 5.0–6.0万
- 本線リスク: 例のリスク
- URL: https://example.com/listing/1
## ヒアリング確認リスト
1. 例の質問A
2. 例の質問B
## 内見で確かめること
1. 例の確認
"""


class FakeQuery:
    """supabase の table(...).select(...).eq(...).execute() の形だけ真似る。"""

    def __init__(self, sb: "FakeSB", table: str):
        self.sb = sb
        self.table = table
        self.op = "select"
        self.payload = None
        self.single = False

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def in_(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def maybe_single(self):
        self.single = True
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def upsert(self, payload, **_k):
        self.op, self.payload = "upsert", payload
        return self

    def execute(self):
        self.sb.calls.append((self.table, self.op, self.payload))
        if self.single:
            return None  # 0 件（maybe_single）
        if self.table == "kurashift_re_deals" and self.op == "select":
            return mock.Mock(data=list(self.sb.deals))
        return mock.Mock(data=[])


class FakeSB:
    def __init__(self, deals):
        self.deals = deals
        self.calls: list = []

    def table(self, name):
        return FakeQuery(self, name)


class PathsTest(unittest.TestCase):
    def test_default_pick_dir_order(self):
        home = Path("/home/example")
        self.assertEqual(
            pick.default_pick_dir({}, home), home / "Documents/500_Obsidian_r1" / PICK_REL
        )
        self.assertEqual(
            pick.default_pick_dir({"JARVIS_OBSIDIAN_VAULT": "/v"}, home), Path("/v") / PICK_REL
        )
        self.assertEqual(
            pick.default_pick_dir(
                {"JARVIS_OBSIDIAN_VAULT": "/v", "KURASHIFT_PICK_DIR": "/p"}, home
            ),
            Path("/p"),
        )
        # 空白だけは未設定扱い
        self.assertEqual(
            pick.default_pick_dir({"KURASHIFT_PICK_DIR": "  "}, home),
            home / "Documents/500_Obsidian_r1" / PICK_REL,
        )

    def test_drive_candidates_explicit(self):
        env = {"KURASHIFT_PICK_DRIVE_DIRS": os.pathsep.join(["/a", " /b ", ""])}
        self.assertEqual(pick.drive_candidates(env), [Path("/a"), Path("/b")])

    def test_drive_candidates_account(self):
        home = Path("/home/example")
        got = pick.drive_candidates({}, home, account="user@example.com")
        base = home / "Library/CloudStorage/GoogleDrive-user@example.com"
        self.assertEqual(
            got,
            [
                base / "マイドライブ/500_Obsidian_r1" / PICK_REL,
                base / "マイドライブ/999_Obsidian_旧退避_202608" / PICK_REL,
            ],
        )

    def test_drive_candidates_account_from_personal_value(self):
        def fake(key):
            return {"GMAIL_ADMIN_EMAIL": "admin@example.com"}.get(key, "")

        with mock.patch.object(pick, "personal_value", side_effect=fake):
            got = pick.drive_candidates({}, Path("/h"))
        self.assertTrue(all("GoogleDrive-admin@example.com" in str(p) for p in got))

        def fake2(key):
            return {
                "KURASHIFT_PICK_GDRIVE_ACCOUNT": "pick@example.com",
                "GMAIL_ADMIN_EMAIL": "admin@example.com",
            }.get(key, "")

        with mock.patch.object(pick, "personal_value", side_effect=fake2):
            got = pick.drive_candidates({}, Path("/h"))
        self.assertTrue(all("GoogleDrive-pick@example.com" in str(p) for p in got))

    def test_drive_candidates_glob_when_no_account(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            for name in ("GoogleDrive-b@example.com", "GoogleDrive-a@example.com", "OneDrive-x"):
                (home / "Library/CloudStorage" / name).mkdir(parents=True)
            got = pick.drive_candidates({}, home, account="")
            self.assertEqual(len(got), 4)
            self.assertIn("GoogleDrive-a@example.com", str(got[0]))
            self.assertIn("GoogleDrive-b@example.com", str(got[2]))
            # CloudStorage が無ければ空
            self.assertEqual(pick.drive_candidates({}, home / "none", account=""), [])

    def test_mask_account(self):
        p = "/h/Library/CloudStorage/GoogleDrive-user@example.com/マイドライブ/x"
        self.assertEqual(pick.mask_account(p), "/h/Library/CloudStorage/GoogleDrive-…/マイドライブ/x")


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.src_dir = root / "drive"
        self.dst_dir = root / "local"
        self.src_dir.mkdir()
        self.dst_dir.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def _run(self):
        with mock.patch.object(pick.subprocess, "run") as run, contextlib.redirect_stdout(io.StringIO()):
            got = pick.import_from_google_drive(self.dst_dir, [self.src_dir, self.src_dir / "none"])
        return got, run

    def test_copy_reason(self):
        src = self.src_dir / "a_S3.md"
        dst = self.dst_dir / "a_S3.md"
        src.write_text(NOTE, encoding="utf-8")
        self.assertEqual(pick.copy_reason(src, dst), "missing")
        dst.write_text("", encoding="utf-8")
        self.assertEqual(pick.copy_reason(src, dst), "empty-stub override")
        dst.write_text("短い本文のみ", encoding="utf-8")
        self.assertEqual(pick.copy_reason(src, dst), "empty-stub override")
        dst.write_text(NOTE, encoding="utf-8")
        now = time.time()
        os.utime(dst, (now, now))
        os.utime(src, (now - 100, now - 100))
        self.assertEqual(pick.copy_reason(src, dst), "")
        os.utime(src, (now + 100, now + 100))
        self.assertEqual(pick.copy_reason(src, dst), "newer")

    def test_import_copies_and_skips_old(self):
        (self.src_dir / "2026-01-01_見本_S3.md").write_text(NOTE, encoding="utf-8")
        (self.src_dir / "2026-01-01_旧_S3.md").write_text(NOTE, encoding="utf-8")
        (self.src_dir / "memo.md").write_text(NOTE, encoding="utf-8")
        got, run = self._run()
        self.assertEqual([p.name for p in got], ["2026-01-01_見本_S3.md"])
        self.assertTrue((self.dst_dir / "2026-01-01_見本_S3.md").is_file())
        self.assertFalse((self.dst_dir / "2026-01-01_旧_S3.md").exists())
        self.assertEqual(run.call_count, 1)
        self.assertTrue(run.call_args[0][0][-1].startswith(PICK_REL.as_posix() + "/"))
        # 2回目は同じなので写さない
        got2, _ = self._run()
        self.assertEqual(got2, [])

    def test_import_skips_failed_copy(self):
        (self.src_dir / "x_S3.md").write_text(NOTE, encoding="utf-8")
        with mock.patch.object(pick, "copy_cloud", return_value=False):
            got, run = self._run()
        self.assertEqual(got, [])
        run.assert_not_called()


class ParseTest(unittest.TestCase):
    def test_parse_s5_line(self):
        got = pick.parse_s5_line("年代=30代 / 間取り=3DK / 家賃帯=5.0-6.0万 / 駐車場=要 / 層=ファミリー")
        self.assertEqual(
            got,
            {"age": "30代", "layout": "3DK", "rent_range": "5.0-6.0万", "parking": "要", "target_class": "ファミリー"},
        )
        self.assertEqual(pick.parse_s5_line(""), {})

    def test_parse_s3_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "2026-01-01_見本町_S3.md"
            p.write_text(NOTE, encoding="utf-8")
            d = pick.parse_s3_file(p)
            self.assertEqual(d["verdict"], "go")
            self.assertEqual(d["obsidian_path"], f"{PICK_REL.as_posix()}/{p.name}")
            self.assertEqual(d["verdict_reason"], "例の理由")
            self.assertEqual(d["hearing_questions"], ["例の質問A", "例の質問B"])
            self.assertEqual(d["viewing_checks"], ["例の確認"])
            self.assertEqual(d["expected_rent"], "5.0–6.0万")
            self.assertEqual(d["portal_url"], "https://example.com/listing/1")
            self.assertEqual(d["structure"], "木造2階建 3DK")
            self.assertEqual(d["rent_conservative_man"], 5.2)
            self.assertEqual(d["persona"]["layout"], "3DK")

            p.write_text(NOTE.replace("type: s3_supply", "type: other"), encoding="utf-8")
            self.assertIsNone(pick.parse_s3_file(p))
            p.write_text("frontmatter なし", encoding="utf-8")
            self.assertIsNone(pick.parse_s3_file(p))

    def test_hearing_heading_variants(self):
        items = "\n1. 例の質問A\n\n2. 例の質問B\n"
        cases = {
            "## ヒアリング確認リスト": "## 次の節\n1. 別の番号\n",
            "## ヒアリング確認リスト（仲介向け）": "## 次の節\n1. 別の番号\n",
            "-[ヒアリング確認リスト]": "-[次の節]\n1. 別の番号\n",
            "## -[ヒアリング確認リスト]": "判定: hold\n1. 別の番号\n",
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "2026-01-01_見本町_S3.md"
            for head, tail in cases.items():
                with self.subTest(head=head):
                    p.write_text(f"---\ntype: s3_supply\n---\n本文でヒアリング確認リストに触れる\n{head}{items}{tail}",
                                 encoding="utf-8")
                    self.assertEqual(pick.parse_s3_file(p)["hearing_questions"], ["例の質問A", "例の質問B"])


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        (self.dir / "2026-01-01_見本町_S3.md").write_text(NOTE, encoding="utf-8")
        self.deal = {
            "id": "11111111-1111-1111-1111-111111111111",
            "title": "例市 見本町 戸建",
            "status": "info",
            "inquiry_status": "awaiting_grok",
            "price_man": 500,
            "yield_pct": None,
            "summary_json": {},
        }

    def tearDown(self):
        self.td.cleanup()

    def _sync(self, apply):
        sb = FakeSB([self.deal])
        with mock.patch.object(pick, "sb_client", return_value=sb), mock.patch.object(
            pick, "import_from_google_drive"
        ) as imp, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            res = pick.sync_obsidian_picks(apply=apply, drive_import=False, local_dir=self.dir)
        imp.assert_not_called()
        return res, sb

    def test_dry_run_builds_updates_without_writes(self):
        res, sb = self._sync(apply=False)
        self.assertEqual(len(res), 1)
        up = res[0]["updates"]
        self.assertEqual(up["status"], "viewing")
        self.assertEqual(up["inquiry_status"], "has_reply")
        yi = up["summary_json"]["yield_info"]
        self.assertEqual(yi["type"], "estimated")
        self.assertEqual(yi["yield_range"], "12.0%〜14.4%")
        self.assertEqual(up["summary_json"]["s3_investigation"]["source_file"], "2026-01-01_見本町_S3.md")
        self.assertFalse([c for c in sb.calls if c[1] in ("update", "upsert")])
        # ノートは書き換えない
        self.assertIn("deal_id: 未取得", (self.dir / "2026-01-01_見本町_S3.md").read_text(encoding="utf-8"))

    def test_after_grok_timeout_keeps_inquiry_status(self):
        self.deal["inquiry_status"] = "awaiting_first_inquiry"
        self.deal["summary_json"] = {"grok_timeout_at": "2027-01-10T00:00:00+00:00"}
        res, _ = self._sync(apply=False)
        up = res[0]["updates"]
        self.assertNotIn("inquiry_status", up)
        self.assertIn("s3_investigation", up["summary_json"])
        self.assertEqual(up["summary_json"]["grok_timeout_at"], "2027-01-10T00:00:00+00:00")

    def test_timed_out_flag_blocks_has_reply_even_if_status_is_grok(self):
        self.deal["summary_json"] = {"grok_timeout_at": "2027-01-10T00:00:00+00:00"}
        res, _ = self._sync(apply=False)
        self.assertNotIn("inquiry_status", res[0]["updates"])

    def test_apply_writes_deal_meta_and_note(self):
        with mock.patch.dict(sys.modules, {"jarvis_deal_stage": mock.Mock()}):
            res, sb = self._sync(apply=True)
        self.assertEqual(len(res), 1)
        writes = [(t, op) for t, op, _ in sb.calls if op in ("update", "upsert")]
        self.assertIn(("kurashift_re_deals", "update"), writes)
        self.assertIn(("sync_meta", "upsert"), writes)
        # deal_id が uuid でない（未取得）→ parse では残るので書き戻さない（従来の動き）
        text = (self.dir / "2026-01-01_見本町_S3.md").read_text(encoding="utf-8")
        self.assertIn("deal_id: 未取得", text)

    def test_apply_writes_back_missing_deal_id(self):
        p = self.dir / "2026-01-01_見本町_S3.md"
        p.write_text(NOTE.replace("deal_id: 未取得\n", ""), encoding="utf-8")
        with mock.patch.dict(sys.modules, {"jarvis_deal_stage": mock.Mock()}):
            self._sync(apply=True)
        self.assertIn(f"deal_id: {self.deal['id']}", p.read_text(encoding="utf-8"))

    def test_no_match_is_skipped(self):
        self.deal["title"] = "まったく別の物件"
        res, _ = self._sync(apply=False)
        self.assertEqual(res, [])


class MainTest(unittest.TestCase):
    def test_print_paths_masks_account_and_touches_nothing(self):
        out = io.StringIO()
        with mock.patch.object(
            pick, "drive_candidates",
            return_value=[Path("/h/Library/CloudStorage/GoogleDrive-user@example.com/x")],
        ), mock.patch.object(pick, "sb_client") as sbc, contextlib.redirect_stdout(out):
            rc = pick.main(["--print-paths"])
        self.assertEqual(rc, 0)
        sbc.assert_not_called()
        self.assertIn("GoogleDrive-…", out.getvalue())
        self.assertNotIn("user@example.com", out.getvalue())

    def test_no_home_absolute_path_or_account_in_source(self):
        src = (SCRIPTS / "jarvis_kurashift_obsidian_pick_sync.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotRegex(src, r"GoogleDrive-[^*{\s\"']+@")


if __name__ == "__main__":
    unittest.main()
