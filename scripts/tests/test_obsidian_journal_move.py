import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_obsidian_journal_move as mv  # noqa: E402

J = mv.JOURNAL


class FakeDrive:
    def __init__(self, vault):
        self.vault, self.files, self.n = vault, {}, 0

    def put(self, path, md5):
        self.n += 1
        self.files[f"id{self.n}"] = (path, md5)
        return f"id{self.n}"

    def find(self, path):
        return [{"id": i, "md5": m} for i, (p, m) in self.files.items() if p == path]

    def upload(self, local, path):
        return self.put(path, mv.digest(local, "md5"))

    def md5(self, fid):
        return self.files.get(fid, (None, None))[1]

    def delete(self, fid):
        self.files.pop(fid, None)


class MoveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v = Path(tmp.name)
        self.drive = FakeDrive(self.v)
        for rel, body in {"2026-09-07.md": "a", f"{J}/2026-10-9.md": "b", f"{J}/2026-12-01.md": "iphone",
                          f"{J}/2026-12/2026-12-01.md": "review", f"{J}/メモ.md": "m",
                          f"{J}/日次レビュー/2026-11-10_x_生ログ.md": "old"}.items():
            p = self.v / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)
            self.drive.put(rel, mv.digest(p, "md5"))
        data = self.v / mv.OGD_DATA
        data.parent.mkdir(parents=True)
        data.write_text(json.dumps({"driveIdToPath": {i: p for i, (p, _) in self.drive.files.items()}}))
        self.before = mv.tree(self.v / "01_Journaling")

    def apply(self, rows, back=False):
        for r in rows:
            mv.move_one(self.v, self.drive, r, *((r["dst"], r["src"]) if back else (r["src"], r["dst"])))
            r["state"] = "planned" if back else "moved"

    def test_plan_moves_only_dated_notes_and_never_collides(self):
        self.assertEqual({r["src"]: r["dst"] for r in mv.plan(self.v)}, {
            "2026-09-07.md": f"{J}/2026-09/2026-09-07.md",
            f"{J}/2026-10-9.md": f"{J}/2026-10/2026-10-09.md",
            f"{J}/2026-12-01.md": f"{J}/2026-12/2026-12-01_2.md"})

    def test_apply_verify_and_undo(self):
        rows = mv.plan(self.v)
        self.apply(rows)
        self.assertEqual(mv.verify(self.v, self.drive, rows), {"moved": 3, "planned": 0, "bad": [], "stray": 0})
        self.assertEqual((self.v / f"{J}/2026-12/2026-12-01.md").read_text(), "review")
        table = json.loads((self.v / mv.OGD_DATA).read_text())["driveIdToPath"]
        self.assertEqual(table, {i: p for i, (p, _) in self.drive.files.items()})
        self.apply(rows, back=True)
        self.assertEqual(mv.tree(self.v / "01_Journaling"), self.before)

    def test_stops_before_any_change_when_drive_differs(self):
        rows = [r for r in mv.plan(self.v) if r["src"] == "2026-09-07.md"]
        fid = self.drive.find("2026-09-07.md")[0]["id"]
        self.drive.files[fid] = ("2026-09-07.md", "iphone側で編集")
        with self.assertRaises(mv.MoveError):
            self.apply(rows)
        self.assertTrue((self.v / "2026-09-07.md").is_file())
        self.assertIn(fid, self.drive.files)

    def test_never_overwrites_a_note_that_appeared_after_the_plan(self):
        rows = [r for r in mv.plan(self.v) if r["src"] == "2026-09-07.md"]
        dst = self.v / rows[0]["dst"]
        dst.parent.mkdir(parents=True)
        dst.write_text("別")
        with self.assertRaises(mv.MoveError):
            self.apply(rows)
        self.assertEqual(dst.read_text(), "別")

    def test_bad_upload_keeps_the_old_copy_and_resume_after_partial_run(self):
        rows = [r for r in mv.plan(self.v) if r["src"] == "2026-09-07.md"]
        good, self.drive.upload = self.drive.upload, lambda local, path: self.drive.put("broken", "x")
        with self.assertRaises(mv.MoveError):
            self.apply(rows)
        self.assertTrue(self.drive.find("2026-09-07.md"))
        self.drive.upload = good
        delete, self.drive.delete = self.drive.delete, lambda fid: None  # 消えない → 止まる
        with self.assertRaises(mv.MoveError):
            self.apply(rows)
        self.drive.delete = delete
        self.apply(rows)
        self.assertEqual(mv.verify(self.v, self.drive, rows)["bad"], [])


if __name__ == "__main__":
    unittest.main()
