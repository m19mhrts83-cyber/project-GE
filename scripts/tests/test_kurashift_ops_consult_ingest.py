"""scripts/jarvis_kurashift_ops_consult_ingest.py のテスト。

Supabase には繋がない（sb_client は偽物か呼ばれないことを確かめる）。
やり取り md は一時フォルダに作る架空のものだけ。ブラウザ・画面・ログイン・launchd も使わない。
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
import jarvis_kurashift_ops_consult_ingest as s  # noqa: E402

_ENV_KEYS = (
    s.YORITOORI_ENV,
    s.PARTNER_ENV,
    s.EXTRA_KEYWORDS_ENV,
    s.ONEDRIVE_ROOT_ENV,
    "JARVIS_SUPABASE_URL",
    "JARVIS_SUPABASE_SERVICE_ROLE_KEY",
)

_SAMPLE = """# やり取り（架空）

## 2026/01/05 返信
買い進めの相談です。
CF の見方を確認したい。

### 2026-02-10 返信
天気の話だけ。

#### 2026/3/7 返信
講師Xさんの話。

## 見出しに日付なし
買い進め
"""


class _FakeQuery:
    def __init__(self, log: list, table: str) -> None:
        self.log = log
        self.table = table

    def delete(self):
        self.log.append(("delete", self.table))
        return self

    def insert(self, rows):
        self.log.append(("insert", self.table, len(rows)))
        return self

    def eq(self, col, val):
        self.log.append(("eq", col, val))
        return self

    def execute(self):
        return None


class _FakeSb:
    def __init__(self) -> None:
        self.log: list = []

    def table(self, name):
        return _FakeQuery(self.log, name)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {k: os.environ.pop(k, None) for k in _ENV_KEYS}
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # 実在の .env.jarvis_private を読まないよう、環境変数だけを見る偽物に差し替える
        self._p_pv = mock.patch.object(s, "personal_value", side_effect=lambda k: os.environ.get(k, ""))
        self._p_pv.start()

    def tearDown(self) -> None:
        self._p_pv.stop()
        self.tmp.cleanup()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestPaths(Base):
    def test_default_path_under_home_onedrive(self) -> None:
        home = Path("/h")
        p = s.yoritoori_path(env={}, home=home)
        self.assertEqual(
            p, home / s.ONEDRIVE_REL_DEFAULT / s.RELATIVE_DIR / s.PARTNER_DEFAULT / s.MD_NAME
        )

    def test_onedrive_root_env(self) -> None:
        p = s.yoritoori_path(env={s.ONEDRIVE_ROOT_ENV: "/od"})
        self.assertEqual(p, Path("/od") / s.RELATIVE_DIR / s.PARTNER_DEFAULT / s.MD_NAME)

    def test_direct_path_wins(self) -> None:
        p = s.yoritoori_path(env={s.YORITOORI_ENV: "/x/a.md", s.ONEDRIVE_ROOT_ENV: "/od"})
        self.assertEqual(p, Path("/x/a.md"))

    def test_partner_override_changes_path(self) -> None:
        p = s.yoritoori_path(env={s.ONEDRIVE_ROOT_ENV: "/od", s.PARTNER_ENV: "999_dummy"})
        self.assertEqual(p, Path("/od") / s.RELATIVE_DIR / "999_dummy" / s.MD_NAME)

    def test_renamed_p_folder_used_only_when_primary_missing(self) -> None:
        base = self.root / "od" / s.RELATIVE_DIR
        renamed = base / f"P{s.PARTNER_DEFAULT}" / s.MD_NAME
        renamed.parent.mkdir(parents=True)
        renamed.write_text("x", encoding="utf-8")
        env = {s.ONEDRIVE_ROOT_ENV: str(self.root / "od")}
        self.assertEqual(s.yoritoori_path(env=env), renamed)
        primary = base / s.PARTNER_DEFAULT / s.MD_NAME
        primary.parent.mkdir(parents=True)
        primary.write_text("x", encoding="utf-8")
        self.assertEqual(s.yoritoori_path(env=env), primary)
        # Supabase に入る名前は元のまま
        self.assertEqual(s.partner_folder(env), s.PARTNER_DEFAULT)

    def test_no_home_absolute_path_in_source(self) -> None:
        src = (REPO / "scripts" / "jarvis_kurashift_ops_consult_ingest.py").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", src)


class TestKeywords(Base):
    def test_default_keywords(self) -> None:
        self.assertEqual(s.keywords(env={}), s.KEYWORDS)

    def test_extra_keywords_appended_without_dup(self) -> None:
        kws = s.keywords(env={s.EXTRA_KEYWORDS_ENV: " 講師X , CF ,,"})
        self.assertEqual(kws, s.KEYWORDS + ("講師X",))


class TestParse(Base):
    def test_parse_matches_only_dated_sections_with_keywords(self) -> None:
        ev = s.parse_events(_SAMPLE, partner="999_dummy")
        self.assertEqual(len(ev), 1)
        e = ev[0]
        self.assertEqual(e["occurred_at"][:10], "2026-01-05")
        self.assertEqual(e["tags"], ["買い進め", "CF"])
        self.assertEqual(e["partner_folder"], "999_dummy")
        self.assertEqual(e["source_ref"], "999_dummy/5.やり取り.md#2026-01-05")
        self.assertEqual(e["subject"], "買い進めの相談です。")
        self.assertEqual(e["channel"], "yoritoori")

    def test_extra_keyword_picks_more(self) -> None:
        ev = s.parse_events(_SAMPLE, kws=s.KEYWORDS + ("講師X",))
        self.assertEqual([e["occurred_at"][:10] for e in ev], ["2026-01-05", "2026-03-07"])
        self.assertEqual(ev[1]["partner_folder"], s.PARTNER_DEFAULT)


class TestMain(Base):
    def _md(self) -> Path:
        p = self.root / "a.md"
        p.write_text(_SAMPLE, encoding="utf-8")
        return p

    def test_dry_run_does_not_touch_supabase(self) -> None:
        p = self._md()
        out = io.StringIO()
        with mock.patch.object(s, "sb_client", side_effect=AssertionError("no")), redirect_stdout(out):
            rc = s.main(["--dry-run", "--file", str(p)])
        self.assertEqual(rc, 0)
        self.assertIn("# matched events: 1", out.getvalue())

    def test_env_path_used(self) -> None:
        p = self._md()
        os.environ[s.YORITOORI_ENV] = str(p)
        os.environ[s.EXTRA_KEYWORDS_ENV] = "講師X"
        out = io.StringIO()
        with redirect_stdout(out):
            rc = s.main(["--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("# matched events: 2", out.getvalue())

    def test_missing_file_exits(self) -> None:
        with self.assertRaises(SystemExit) as cm:
            s.main(["--dry-run", "--file", str(self.root / "none.md")])
        self.assertIn("missing", str(cm.exception.code))

    def test_write_deletes_then_inserts_with_partner(self) -> None:
        p = self._md()
        os.environ[s.PARTNER_ENV] = "999_dummy"
        fake = _FakeSb()
        with mock.patch.object(s, "sb_client", return_value=fake), redirect_stdout(io.StringIO()):
            rc = s.main(["--file", str(p)])
        self.assertEqual(rc, 0)
        self.assertEqual(fake.log[0], ("delete", "kurashift_ops_consult_events"))
        self.assertIn(("eq", "partner_folder", "999_dummy"), fake.log)
        self.assertEqual(fake.log[-1], ("insert", "kurashift_ops_consult_events", 1))

    def test_sb_client_requires_env(self) -> None:
        with self.assertRaises(SystemExit):
            s.sb_client()


if __name__ == "__main__":
    unittest.main()
