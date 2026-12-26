"""scripts/jarvis_kurashift_deal_advice.py のテスト。

本物の Supabase・Google Drive には触れない（偽のクライアント・一時フォルダ）。
ブラウザ・画面・ログインも使わない。値はすべて仮のもの。
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_kurashift_deal_advice as da  # noqa: E402

LONG = "これは仮のナレッジ本文です。融資の相談と戸建の利回りについての一般的な話題を書いています。"


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    """supabase の table(...).select(...).eq(...).execute() の代わり。呼ばれた操作を記録する。"""

    def __init__(self, fake: "_FakeSb", table: str):
        self.fake = fake
        self.table = table
        self.op = "select"
        self.payload = None
        self.filters: list[tuple] = []

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.filters.append(("eq", k, v))
        return self

    def neq(self, k, v):
        self.filters.append(("neq", k, v))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, n):
        self.filters.append(("limit", n))
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def execute(self):
        self.fake.calls.append((self.table, self.op, self.payload, list(self.filters)))
        if self.op != "select":
            return _Res([])
        return _Res(self.fake.data.get(self.table, []))


class _FakeSb:
    def __init__(self, data):
        self.data = data
        self.calls: list[tuple] = []

    def table(self, name):
        return _Query(self, name)

    def writes(self):
        return [c for c in self.calls if c[1] != "select"]


def _write_csv(path: Path, header: str, rows: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")


class TestPaths(unittest.TestCase):
    def test_no_absolute_home_or_account_in_source(self):
        src = (REPO / "scripts" / "jarvis_kurashift_deal_advice.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)
        self.assertNotRegex(src, r"GoogleDrive-[^*\s\"]+@")

    def test_cli_wins(self):
        got = da.resolve_westudy_dir("/tmp/cli", env={da.WESTUDY_DIR_ENV: "/tmp/env"})
        self.assertEqual(got, Path("/tmp/cli"))

    def test_env_used(self):
        got = da.resolve_westudy_dir(None, env={da.WESTUDY_DIR_ENV: "~/ws"})
        self.assertEqual(got, Path.home() / "ws")

    def test_default_finds_gdrive_folder_under_home(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            target = home / da.CLOUD_STORAGE_REL / "GoogleDrive-b@example.com" / da.WESTUDY_REL
            target.mkdir(parents=True)
            (home / da.CLOUD_STORAGE_REL / "GoogleDrive-a@example.com").mkdir()
            got = da.resolve_westudy_dir("  ", env={da.WESTUDY_DIR_ENV: " "}, home=home)
            self.assertEqual(got, target)

    def test_default_none_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(da.resolve_westudy_dir(None, env={}, home=Path(td)))


class TestSettings(unittest.TestCase):
    def test_areas_default(self):
        self.assertEqual(da.resolve_areas({}), da.AREAS_DEFAULT)

    def test_areas_env(self):
        self.assertEqual(da.resolve_areas({da.AREAS_ENV: "地域A, 地域B ,"}), ("地域A", "地域B"))

    def test_base_query_keeps_legacy_shape(self):
        self.assertEqual(da.base_query("条件", ("X", "Y")), "戸建 融資 利回り X Y 条件")

    def test_parse_env_text(self):
        got = da.parse_env_text("# c\n\nexport A='1'\nB=\"2\"\nC=3=4\nnoeq\n")
        self.assertEqual(got, {"A": "1", "B": "2", "C": "3=4"})

    def test_load_supabase_env_fills_missing_only(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / ".env"
            f.write_text("JARVIS_SUPABASE_URL=https://dummy.invalid\nJARVIS_SUPABASE_SERVICE_ROLE_KEY=dummy\n")
            env = {"JARVIS_SUPABASE_URL": "https://keep.invalid"}
            self.assertTrue(da.load_supabase_env(f, env))
            self.assertEqual(env["JARVIS_SUPABASE_URL"], "https://keep.invalid")
            self.assertEqual(env["JARVIS_SUPABASE_SERVICE_ROLE_KEY"], "dummy")

    def test_load_supabase_env_skips_when_present(self):
        env = {k: "x" for k in da.SUPABASE_KEYS}
        self.assertFalse(da.load_supabase_env(Path("/nonexistent"), env))

    def test_load_supabase_env_missing_file(self):
        self.assertFalse(da.load_supabase_env(Path("/nonexistent/.env"), {}))


class TestKnowledge(unittest.TestCase):
    def test_westudy_preferred_and_short_rows_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_csv(
                d / "最新融資情報" / "a.csv",
                "comment_id,author,body,topic_title",
                [f"c1,仮名,{LONG},話題1", "c2,仮名,短い,話題2"],
            )
            kcsv = d / "knowledge.csv"
            _write_csv(kcsv, "コメントID,投稿者名,コメント内容", ["k1,仮名,別の本文"])
            rows, src = da.load_knowledge_rows(d, kcsv)
            self.assertEqual(src, "westudy_scrape")
            self.assertEqual([r["id"] for r in rows], ["c1"])
            self.assertEqual(rows[0]["topic"], "話題1")

    def test_fallback_to_knowledge_csv_skips_comment_lines(self):
        with tempfile.TemporaryDirectory() as td:
            kcsv = Path(td) / "knowledge.csv"
            kcsv.write_text(
                "# メモ行\nコメントID,投稿者名,コメント内容\nk1,仮名,本文あり\nk2,仮名,\n", encoding="utf-8"
            )
            rows, src = da.load_knowledge_rows(None, kcsv)
            self.assertEqual(src, "knowledge.csv")
            self.assertEqual(rows, [{"id": "k1", "author": "仮名", "content": "本文あり"}])

    def test_nothing(self):
        rows, src = da.load_knowledge_rows(Path("/nonexistent"), Path("/nonexistent/k.csv"))
        self.assertEqual((rows, src), ([], "knowledge.csv"))


class TestSearch(unittest.TestCase):
    ROWS = [
        {"id": "1", "author": "a", "content": "融資 の話"},
        {"id": "2", "author": "b", "content": "駐車場 の話"},
        {"id": "3", "author": "c", "content": "融資 と 駐車場"},
    ]

    def test_tokenize(self):
        self.assertEqual(da.tokenize("融資 a 戸建、利回り"), ["融資", "戸建", "利回り"])

    def test_finance_words_weighted(self):
        hits = da.search(self.ROWS, "融資 駐車場")
        self.assertEqual([h["id"] for h in hits], ["3", "1", "2"])
        self.assertEqual(hits[0]["score"], 3.5)

    def test_empty_query(self):
        self.assertEqual(da.search(self.ROWS, "a"), [])

    def test_build_query_uses_area_words(self):
        q = da.build_query_for_deal({"area": "某市", "title": "T"}, "地域Zで探す\n関係ない行", ("地域Z",))
        self.assertIn("某市", q)
        self.assertIn("地域Zで探す", q)
        self.assertNotIn("関係ない行", q)


class TestRun(unittest.TestCase):
    ROWS = [{"id": "1", "author": "a", "content": "融資 戸建 利回り の一般論"}]

    def _sb(self, deals):
        return _FakeSb(
            {
                "kurashift_buy_plan_versions": [{"id": "v1"}],
                "kurashift_buy_plan_criteria": [{"raw_text": "戸建 利回り"}],
                "kurashift_re_deals": deals,
            }
        )

    def test_dry_run_writes_nothing(self):
        sb = self._sb([{"id": "deal-0001-xxxx", "title": "仮", "area": "", "structure": ""}])
        with redirect_stdout(io.StringIO()):
            n = da.run(sb, self.ROWS, apply=False, limit_deals=5)
        self.assertEqual(n, 0)
        self.assertEqual(sb.writes(), [])

    def test_apply_updates_each_deal(self):
        sb = self._sb([{"id": "deal-0001-xxxx", "title": None, "area": "", "structure": ""}])
        with redirect_stdout(io.StringIO()):
            n = da.run(sb, self.ROWS, apply=True, limit_deals=5)
        self.assertEqual(n, 1)
        (table, op, payload, filters), = sb.writes()
        self.assertEqual((table, op), ("kurashift_re_deals", "update"))
        self.assertEqual(payload["advice_json"]["hits"][0]["id"], "1")
        self.assertIn(("eq", "id", "deal-0001-xxxx"), filters)

    def test_apply_seeds_card_when_no_deals(self):
        sb = self._sb([])
        with redirect_stdout(io.StringIO()):
            n = da.run(sb, self.ROWS, apply=True, limit_deals=5)
        self.assertEqual(n, 1)
        (table, op, payload, _), = sb.writes()
        self.assertEqual(op, "insert")
        self.assertEqual(payload["summary_json"], {"kind": "criteria_advice_seed"})


class TestMain(unittest.TestCase):
    def _env(self, td: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in da.SUPABASE_KEYS}
        env["JARVIS_PRIVATE_ENV_FILE"] = str(Path(td) / "none.env")
        env[da.WESTUDY_DIR_ENV] = str(Path(td) / "ws")
        return env

    def test_dry_run_without_keys_does_not_touch_supabase(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, self._env(td), clear=True):
            with mock.patch.object(da, "sb_client", side_effect=AssertionError("呼ばない")):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = da.main(["--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("📎 deal_advice: mode=dry-run updated=0", buf.getvalue())

    def test_apply_without_keys_exits(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, self._env(td), clear=True):
            with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                da.main(["--apply"])

    def test_apply_with_fake_client(self):
        sb = _FakeSb({"kurashift_re_deals": [{"id": "deal-0001-xxxx", "title": "仮"}]})
        with tempfile.TemporaryDirectory() as td:
            env = self._env(td)
            env.update({k: "dummy" for k in da.SUPABASE_KEYS})
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(da, "sb_client", return_value=sb):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = da.main(["--apply", "--limit-deals", "3"])
        self.assertEqual(rc, 0)
        self.assertIn("📎 deal_advice: mode=apply updated=1", buf.getvalue())
        self.assertNotIn("dummy", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
