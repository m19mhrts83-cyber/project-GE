"""Speakly の話者名付け（jarvis_speakly_label）。合成データだけ（実録音・人名・声紋は使わない）。"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_speakly_label as sl  # noqa: E402

try:
    import numpy as np  # noqa: F401

    HAS_NP = True
except ImportError:  # CI の最小環境
    HAS_NP = False


def unit(i: int, n: int = 8, eps: float = 0.0) -> list[float]:
    v = [eps] * n
    v[i] = 1.0
    return sl.normalize(v)


class TmpState(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.st = Path(self.td.name) / "speaker_id"
        self.env = patch.dict(os.environ, {"SPEAKER_ID_STATE": str(self.st)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()


class RosterTest(TmpState):
    def test_add_merge_forget_and_permissions(self):
        r = sl.Roster(self.st)
        r.add("話者X", unit(0), {"recording": "rec1", "segments": 10})
        r.add("話者Y", unit(1), {"recording": "rec1", "segments": 10})
        r.add("話者X", unit(2), {"recording": "rec2", "segments": 10})
        r2 = sl.Roster(self.st)
        self.assertEqual([p["name"] for p in r2.people()], ["話者X", "話者Y"])
        x = dict(r2.vectors())["話者X"]
        self.assertAlmostEqual(x[0], x[2], places=5)  # 同じ重みで平均
        self.assertEqual(r2.find("話者X")["segments"], 20)
        self.assertEqual(len(r2.find("話者X")["sources"]), 2)
        f = self.st / "voiceprints" / r2.find("話者X")["file"]
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.st / "voiceprints").stat().st_mode), 0o700)
        self.assertNotIn("話者X", f.name)  # ファイル名に人名を出さない
        self.assertTrue(r2.forget("話者X"))
        self.assertFalse(f.exists())
        self.assertEqual([p["name"] for p in sl.Roster(self.st).people()], ["話者Y"])
        self.assertFalse(sl.Roster(self.st).forget("話者X"))

    def test_broken_roster_is_not_treated_as_empty(self):
        (self.st / "voiceprints").mkdir(parents=True)
        (self.st / "voiceprints" / "roster.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            sl.Roster(self.st)


class NameCandidatesTest(unittest.TestCase):
    def test_titles(self):
        titles = ["団体A 甲山さんと個別相談（オンライン）", "乙川様 打ち合わせ", "甲山さん（団体A）と面談", "皆さんへ連絡"]
        self.assertEqual(sl.name_candidates(titles), ["甲山", "乙川"])
        self.assertEqual(sl.name_candidates(titles, exclude={"甲山"}), ["乙川"])


class CalendarTest(unittest.TestCase):
    def run_cal(self, outputs):
        it = iter(outputs)

        def runner(cmd):
            o = next(it)
            if isinstance(o, Exception):
                raise o
            return SimpleNamespace(stdout=json.dumps(o))

        st = sl.dt.datetime(2030, 1, 1, 20, 0, tzinfo=sl.JST)
        return sl.fetch_calendar(st, st + sl.dt.timedelta(hours=1), ["", "extra@example.invalid"], runner)

    def test_overlap_and_errors(self):
        ev = lambda t, s, e: {"title": t, "start": s, "end": e, "allDay": False, "status": "confirmed"}
        ok = {"ok": True, "result": {"events": [ev("甲山さん相談", "2030-01-01T20:00:00+09:00", "2030-01-01T21:00:00+09:00"),
                                                ev("遠い予定", "2030-01-01T08:00:00+09:00", "2030-01-01T09:00:00+09:00")]}}
        c = self.run_cal([ok, TimeoutError("x")])
        self.assertEqual(c["status"], "partial")
        self.assertEqual([e["title"] for e in c["events"]], ["甲山さん相談"])
        c = self.run_cal([RuntimeError("a"), {"ok": False, "error": "auth"}])
        self.assertEqual(c["status"], "error")  # 読めない＝予定なし、にしない
        self.assertEqual(len(c["errors"]), 2)
        c = self.run_cal([{"ok": True, "result": {"events": []}}] * 2)
        self.assertEqual(c["status"], "none")


class LabelTest(TmpState):
    def setUp(self):
        super().setUp()
        self.roster = [("登録者", unit(0, eps=0.05))]
        self.C = [unit(0), unit(1)]

    def test_groups_and_segments(self):
        g = sl.decide_groups(self.C + [unit(2)], [600.0, 500.0, 10.0], [50, 40, 3], self.roster)
        self.assertEqual([x["state"] for x in g], ["named", "unknown", "minor"])
        self.assertEqual([x["label"] for x in g], ["登録者", "知らない声A", "その他の声"])
        # 中間の類似度は「聞く」
        mid = sl.normalize([0.55, 0.835, 0, 0, 0, 0, 0, 0])
        g2 = sl.decide_groups([mid], [100.0], [10], [("登録者", unit(0))])
        self.assertEqual(g2[0]["state"], "ask")
        segs = [unit(0), unit(1), sl.normalize([1, 1, 0, 0, 0, 0, 0, 0])]
        lab = sl.label_segments(segs, [0, 1, 0], self.C, g, self.roster)
        self.assertEqual([x["unsure"] for x in lab], [False, False, True])  # 2群の間は迷い

    def test_mixed_named_group_uses_closer_registered_person(self):
        roster = [("登録者", unit(0)), ("登録者2", unit(3))]
        g = sl.decide_groups(self.C, [600.0, 500.0], [50, 40], roster)
        near_other = sl.normalize([0.6, 0, 0, 0.8, 0, 0, 0, 0])  # 群0の中だが登録者2に近い
        close_call = sl.normalize([0.7, 0, 0, 0.72, 0, 0, 0, 0])  # 差が小さい
        lab = sl.label_segments([unit(0), near_other, close_call], [0, 0, 0], self.C, g, roster)
        self.assertEqual([(x["label"], x["unsure"]) for x in lab], [("登録者", False), ("登録者2", False), ("登録者", True)])

    def test_questions_md_and_merge(self):
        g = sl.decide_groups(self.C, [600.0, 500.0], [50, 40], self.roster)
        rows = [{"text": "こんにちは本日はよろしくお願いします", "time": 1000}, {"text": "はい", "time": 3000},
                {"text": "よろしくお願いします、資料を見ています", "time": 5000}]
        rl = {0: {"group": 0, "label": "登録者", "unsure": False}, 2: {"group": 1, "label": "知らない声A", "unsure": False}}
        cal = {"status": "ok", "events": [{"title": "甲山さん相談", "attendees": []}], "errors": []}
        qs = sl.build_questions("recA", "2030-01-01T20:00:00+09:00", g, rows, rl, cal, {"登録者"}, set())
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0]["qid"], "recA:g1")
        self.assertEqual(qs[0]["options"][0], "甲山")
        self.assertEqual(qs[0]["samples"][0]["at"], "00:05")
        sl.merge_questions(self.st, "recA", qs)
        sl.merge_questions(self.st, "recA", qs)  # やり直しで二重にしない
        d = json.loads((self.st / "pending_questions.json").read_text(encoding="utf-8"))
        self.assertEqual(len(d["questions"]), 1)
        st = sl.stats(3, rl, g)
        self.assertEqual((st["named_pct"], st["unknown_pct"], st["none_pct"]), (33.3, 33.3, 33.3))
        self.assertEqual((st["judged"], st["unsure"]), (2, 0))
        meta = {"recording_id": "recA", "started": "2030-01-01T20:00:00+09:00", "audio_sec": 65, "processed_at": "x",
                "events": cal["events"], "calendar_status": "ok", "stats": st}
        md = sl.render_md(meta, rows, rl, g, lambda i: -1.0)
        self.assertIn("**[00:00] 登録者**: こんにちは", md)
        self.assertIn("**[00:02] ？**: はい", md)
        self.assertIn("**[00:04] 知らない声A**:", md)

    def test_recordings_in_top_and_own_folder(self):
        src = self.st / "src"
        (src / "recB").mkdir(parents=True)
        (src / "recC").mkdir()
        for f in ("recA.opus", "recA.transcript.jsonl", "recB/recB.opus", "recB/recB.transcript.jsonl", "recC/recC.opus"):
            (src / f).write_text("", encoding="utf-8")
        self.assertEqual([r[0] for r in sl.recordings(src)], ["recA", "recB"])  # 書き起こしの無い recC は拾わない

    def test_out_dir_priority(self):
        self.assertEqual(sl.out_dir(self.st), self.st / "out")
        self.st.mkdir(parents=True)
        (self.st / "config.json").write_text(json.dumps({"out_dir": str(self.st / "cfg")}), encoding="utf-8")
        self.assertEqual(sl.out_dir(self.st), self.st / "cfg")
        with patch.dict(os.environ, {"SPEAKER_ID_OUT_DIR": str(self.st / "env")}):
            self.assertEqual(sl.out_dir(self.st), self.st / "env")
            self.assertEqual(sl.out_dir(self.st, str(self.st / "cli")), self.st / "cli")


@unittest.skipUnless(HAS_NP, "numpy が無い環境では省く")
class AnswerFlowTest(TmpState):
    """cache（合成の声紋）→ 付ける → 知らない声に答える → 名簿に入り付け直される。"""

    def test_answer_adds_voiceprint_and_relabels(self):
        import numpy as np

        rng = np.random.default_rng(0)
        src = Path(self.td.name) / "rec"
        src.mkdir()
        rows, E, lab = [], [], []
        for i in range(40):
            spk = i % 2
            rows.append({"type": "transcript", "text": f"区間{i}の合成テキストです", "time": 2000 * i + 1000,
                         "startMs": 1_900_000_000_000 + 2000 * i + 1000})
            v = np.array(unit(spk)) + rng.normal(0, 0.05, 8)
            E.append(v / np.linalg.norm(v))
            lab.append(spk)
        (src / "recB.transcript.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        E = np.array(E, "float32")
        C = np.stack([E[np.array(lab) == j].mean(0) for j in (0, 1)])
        C /= np.linalg.norm(C, axis=1, keepdims=True)
        (self.st / "cache").mkdir(parents=True)
        np.savez(self.st / "cache" / "recB.npz", E=E, row=np.arange(40), start=np.arange(40) * 2.0,
                 end=np.arange(40) * 2.0 + 1.9, lab=np.array(lab), C=C, offs=np.full(40, -1.0), audio_sec=np.array(80.0))
        sl.Roster(self.st).add("登録者", unit(0), {"recording": "synthetic", "segments": 5})
        a = SimpleNamespace(out_dir=None, src=str(src))
        cal = {"status": "none", "events": [], "errors": []}
        r = sl.label_recording(self.st, "recB", src / "recB.transcript.jsonl", a, cal=cal)
        self.assertEqual([g["state"] for g in r["groups"]], ["named", "unknown"])
        self.assertEqual(r["questions"], ["recB:g1"])
        self.assertEqual(r["stats"]["named_pct"], 50.0)
        with patch.object(sl, "fetch_calendar", return_value=cal):
            sl.cmd_answer(SimpleNamespace(qid="recB:g1", name="新しい人", skip=False, out_dir=None, src=str(src)))
        self.assertEqual({p["name"] for p in sl.Roster(self.st).people()}, {"登録者", "新しい人"})
        d = json.loads((self.st / "pending_questions.json").read_text(encoding="utf-8"))
        self.assertEqual([(q["qid"], q["status"]) for q in d["questions"]], [("recB:g1", "answered")])
        md = next((self.st / "out").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("新しい人", md)
        self.assertNotIn("知らない声A", md)

    def test_choose_groups_stops_at_two_for_two_voices(self):
        import numpy as np

        rng = np.random.default_rng(1)
        E = np.stack([np.array(unit(i % 2, 16)) + rng.normal(0, 0.08, 16) for i in range(80)])
        E /= np.linalg.norm(E, axis=1, keepdims=True)
        try:
            lab, C = sl.choose_groups(E.astype("float32"), np.ones(80, "float32"))
        except ImportError:
            self.skipTest("jarvis_speaker_id_poc の依存が無い")
        self.assertEqual(len(C), 2)


class PrecheckTest(TmpState):
    """定時の前さばき: 未処理なし→1、新しい聞く事項が増えた時だけ 0。出力は件数だけ。"""

    def setUp(self):
        super().setUp()
        self.src = Path(self.td.name) / "rec"
        self.src.mkdir()
        for n in ("r1", "r2"):
            (self.src / f"{n}.opus").write_bytes(b"x")
            (self.src / f"{n}.transcript.jsonl").write_text("{}", encoding="utf-8")
            old = sl.time.time() - 3600
            for f in self.src.glob(f"{n}.*"):
                os.utime(f, (old, old))
        self.a = SimpleNamespace(src=str(self.src), out_dir=None, offset=-1.0, asr_python="")

    def write_state(self, recs):
        self.st.mkdir(parents=True, exist_ok=True)
        (self.st / "state.json").write_text(json.dumps({"recordings": recs}), encoding="utf-8")

    def done(self, n, status="done"):
        o, t = self.src / f"{n}.opus", self.src / f"{n}.transcript.jsonl"
        return {"sig": sl.sig(o, t), "status": status}

    def precheck(self, fake_run=None):
        import contextlib
        import io

        buf = io.StringIO()
        with patch.object(sl, "cmd_run", fake_run or (lambda a: self.fail("run を呼ばない"))), contextlib.redirect_stdout(buf):
            rc = sl.cmd_precheck(self.a)
        return rc, buf.getvalue()

    def test_nothing_new_returns_1_without_run(self):
        self.write_state({"r1": self.done("r1"), "r2": self.done("r2", "needs_align")})
        rc, out = self.precheck()
        self.assertEqual(rc, 1)
        self.assertIn("未処理 0", out)

    def test_new_question_returns_0_and_prints_counts_only(self):
        self.write_state({"r1": self.done("r1")})

        def fake_run(a):
            print("名前入りの行（出してはいけない）")
            sl.merge_questions(self.st, "r2", [{"qid": "r2:g1", "status": "open", "recording_id": "r2"}])
            return 0

        rc, out = self.precheck(fake_run)
        self.assertEqual(rc, 0)
        self.assertNotIn("名前入り", out)
        self.assertIn("聞く事項 新規 1", out)

    def test_run_without_new_question_returns_1(self):
        self.write_state({"r1": self.done("r1"), "r2": {"sig": "old", "status": "done"}})
        rc, out = self.precheck(lambda a: 0)
        self.assertEqual(rc, 1)
        self.assertIn("未処理 1", out)

    def test_writing_is_not_todo(self):
        self.write_state({"r1": self.done("r1")})
        now = sl.time.time()
        for f in self.src.glob("r2.*"):
            os.utime(f, (now, now))
        rc, out = self.precheck()
        self.assertEqual(rc, 1)
        self.assertIn("書き込み中 1", out)


if __name__ == "__main__":
    unittest.main()
