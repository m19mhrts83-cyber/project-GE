import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import jarvis_obsidian_vault_reader as reader  # noqa: E402
import jarvis_obsidian_review_inbox as inbox  # noqa: E402

RID = "745b07d2-9a30-4cc7-b7cf-9110c14f8e64"
REL = "01_Journaling/★Journal/2099-12/2099-12-31.md"


class ReadExcerptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name)
        for module in (reader, inbox):
            p = patch.object(module, "VAULT", self.vault)
            p.start()
            self.addCleanup(p.stop)

    def save(self, raw, tactical):
        inbox.write_review({"review_id": RID, "review_date": "2099-12-31", "raw_log": raw, "tactical_review": tactical})

    def read(self, **kw):
        return reader.read_excerpt({"source_path": REL, **kw})

    def read_all(self, **kw):
        out, offset = "", 0
        while True:
            r = self.read(offset=offset, **kw)
            out += r["excerpt"]
            if not r["truncated"]:
                return out, r
            offset = r["next_offset"]

    def test_sections_keep_headings_inside_the_body(self):
        raw = "# 記録\n\n## 朝\n\nあ\n\n### 小\n\nい"
        tactical = "## 結論\n\nう\n\n# 次の一手\n\nえ"
        self.save(raw, tactical)
        self.assertEqual(self.read(heading="生ログ")["excerpt"], "## 生ログ\n\n" + raw)
        self.assertEqual(self.read(heading="## 戦術レビュー")["excerpt"], "## 戦術レビュー\n\n" + tactical)
        self.assertFalse(self.read(heading="生ログ")["truncated"])

    def test_heading_inside_the_body_is_still_readable(self):
        self.save("## 朝\n\nあ\n\n## 夜\n\nい", "う")
        self.assertEqual(self.read(heading="朝")["excerpt"], "## 朝\n\nあ")

    def test_long_text_is_paged_without_loss(self):
        raw = "## 朝\n\n" + "あいうえお" * 4000
        self.save(raw, "## 結論\n\n終わり")
        first = self.read(heading="生ログ")
        self.assertTrue(first["truncated"])
        self.assertEqual(first["next_offset"], reader.MAX_EXCERPT_CHARS)
        self.assertIn("続きがあります", first["notice"])
        self.assertEqual(self.read_all(heading="生ログ")[0], "## 生ログ\n\n" + raw)
        whole, last = self.read_all()
        self.assertEqual(whole, (self.vault / REL).read_text(encoding="utf-8").strip())
        self.assertIsNone(last["next_offset"])
        self.assertTrue(whole.endswith("終わり"))

    def test_bad_offset_is_rejected(self):
        self.save("あ", "い")
        for bad in (-1, "3", 10**6, True):
            with self.assertRaises(reader.VaultReadError):
                self.read(offset=bad)

    def test_other_notes_keep_the_level_rule(self):
        path = self.vault / "04_Permanent Note/メモ.md"
        path.parent.mkdir(parents=True)
        path.write_text("# 題\n\n## 生ログ\n\nあ\n\n## 次\n\nい\n", encoding="utf-8")
        r = reader.read_excerpt({"source_path": "04_Permanent Note/メモ.md", "heading": "生ログ"})
        self.assertEqual(r["excerpt"], "## 生ログ\n\nあ")
        with self.assertRaises(reader.VaultReadError):
            reader.read_excerpt({"source_path": "04_Permanent Note/メモ.md", "heading": "無い"})


if __name__ == "__main__":
    unittest.main()
