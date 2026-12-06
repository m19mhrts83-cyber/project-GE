#!/usr/bin/env python3
"""再ログイン P3（アイテム321）：画像文字（AI で 1 回 → 外れたら人）。架空の画像・偽の AI だけ。"""
from __future__ import annotations

import base64
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_captcha as cap  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_gate as gate  # noqa: E402
import jarvis_relogin_requests as rq  # noqa: E402

ANSWER = "k7Qm2"
PNG = b"\x89PNG\r\n\x1a\nFAKE-IMAGE-BYTES"
ACC = {
    "id": "kyoto",
    "match": "★京都",
    "captcha_type": "text",
    "captcha_image_selector": "#cap img",
    "captcha_input_selector": "#cap input",
    "captcha_submit_text": "認証する",
    "captcha_hint": "英数字5文字",
}


class _El:
    def __init__(self, png=PNG):
        self.png = png
        self.filled = None
        self.clicked = False

    def is_visible(self):
        return True

    def fill(self, v):
        self.filled = v

    def click(self):
        self.clicked = True

    def screenshot(self):
        return self.png


class _Loc:
    def __init__(self, els):
        self.els = els

    def count(self):
        return len(self.els)

    def nth(self, i):
        return self.els[i]


class _Page:
    def __init__(self, *, image=True, form=True, dup_image=False):
        self.img = _El()
        self.inp = _El()
        self.btn = _El()
        self.image, self.form, self.dup = image, form, dup_image

    def locator(self, sel):
        if sel == "#cap img":
            els = ([self.img] if self.image else []) + ([_El()] if self.dup else [])
            return _Loc(els)
        if sel == "#cap input":
            return _Loc([self.inp] if self.form else [])
        return _Loc([])

    def get_by_role(self, role, name="", exact=False):
        return _Loc([self.btn] if self.form and role == "button" and name == "認証する" else [])

    def screenshot(self, *a, **k):
        raise AssertionError("ページ全体は撮らない")

    def wait_for_timeout(self, ms):
        pass


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"JARVIS_RELOGIN_STATE_DIR": str(self.tmp)})
        self._env.start()
        audit.clear_secrets()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()
        audit.clear_secrets()

    def audit_text(self) -> str:
        p = self.tmp / "relogin_audit.jsonl"
        return p.read_text(encoding="utf-8") if p.is_file() else ""


class CleanAnswerTest(unittest.TestCase):
    def test_shape(self) -> None:
        self.assertEqual(cap.clean_ai_answer("k7Qm2\n"), "k7Qm2")
        self.assertEqual(cap.clean_ai_answer("答えは\n`k7Qm2`"), "k7Qm2")
        self.assertEqual(cap.clean_ai_answer(" k 7 Q m 2 "), "k7Qm2")
        for bad in (None, "", "UNREADABLE", "ab", "k7Qm2k7Qm2k7Z", "k7-Qm2", "読めません", "k7Qm2 です"):
            self.assertIsNone(cap.clean_ai_answer(bad), bad)


class ReadWithAiTest(unittest.TestCase):
    def test_unset_command_means_no_ai(self) -> None:
        self.assertIsNone(cap.read_with_ai(PNG, env={}))

    def test_only_image_path_is_given_in_an_empty_private_dir(self) -> None:
        seen: dict = {}

        def runner(cmd, **kw):
            seen["cmd"] = cmd
            seen["cwd"] = kw["cwd"]
            seen["mode"] = stat.S_IMODE(os.stat(cmd[-1]).st_mode)
            seen["files"] = sorted(os.listdir(kw["cwd"]))
            seen["bytes"] = Path(cmd[-1]).read_bytes()
            seen["env"] = kw.get("env")
            return mock.Mock(returncode=0, stdout=f"{ANSWER}\n", stderr="")

        got = cap.read_with_ai(PNG, runner=runner, env={"JARVIS_CAPTCHA_AI_CMD": "python reader.py --x"})
        self.assertEqual(got, ANSWER)
        self.assertEqual(seen["cmd"][:3], ["python", "reader.py", "--x"])
        self.assertEqual(Path(seen["cmd"][-1]).name, "captcha.png")
        self.assertEqual(seen["files"], ["captcha.png"])  # 作業フォルダには画像だけ
        self.assertEqual(seen["mode"], 0o600)
        self.assertEqual(seen["bytes"], PNG)
        self.assertEqual(Path(seen["cwd"]), Path(seen["cmd"][-1]).parent)
        self.assertFalse(Path(seen["cwd"]).exists())  # 終わったら消える
        self.assertEqual(len(seen["cmd"]), 4)  # 画像のパス以外に口座名・URL などの引数が無い

    def test_failures_and_bad_shapes_are_none(self) -> None:
        env = {"JARVIS_CAPTCHA_AI_CMD": "reader"}
        self.assertIsNone(cap.read_with_ai(PNG, runner=lambda c, **k: mock.Mock(returncode=1, stdout=ANSWER), env=env))
        self.assertIsNone(cap.read_with_ai(PNG, runner=lambda c, **k: mock.Mock(returncode=0, stdout="読めません"), env=env))

        def boom(c, **k):
            raise TimeoutError

        self.assertIsNone(cap.read_with_ai(PNG, runner=boom, env=env))
        self.assertIsNone(cap.read_with_ai(b"", runner=boom, env=env))


class CropTest(unittest.TestCase):
    def test_element_only_and_ambiguous_is_none(self) -> None:
        self.assertEqual(cap.crop_captcha(_Page(), "#cap img"), PNG)
        self.assertIsNone(cap.crop_captcha(_Page(dup_image=True), "#cap img"))
        self.assertIsNone(cap.crop_captcha(_Page(image=False), "#cap img"))
        self.assertIsNone(cap.crop_captcha(_Page(), ""))


class SolveTest(_Tmp):
    def solve(self, page, acc=ACC, **kw):
        kw.setdefault("detect_blocker", lambda p: None)
        return cap.solve_captcha_step(page, acc, site="kyoto", run_id="r1", **kw)

    def test_ai_reads_exactly_once_and_passes(self) -> None:
        calls: list[bytes] = []
        page = _Page()
        res = self.solve(page, ai_reader=lambda png: calls.append(png) or ANSWER)
        self.assertEqual(res, {"captcha": "passed", "by": "ai"})
        self.assertEqual(calls, [PNG])
        self.assertEqual((page.inp.filled, page.btn.clicked), (ANSWER, True))
        self.assertNotIn(ANSWER, json.dumps(res))
        self.assertNotIn(ANSWER, self.audit_text())
        self.assertIn('"captcha_reader": "ai"', self.audit_text())

    def test_wrong_ai_answer_is_not_retried(self) -> None:
        n = {"c": 0}

        def reader(png):
            n["c"] += 1
            return ANSWER

        res = self.solve(_Page(), ai_reader=reader, detect_blocker=lambda p: "captcha")
        self.assertEqual(res, {"captcha": "still_required", "by": "ai"})
        self.assertEqual(n["c"], 1)

    def test_ai_miss_or_unavailable_goes_to_human_without_filling(self) -> None:
        page = _Page()
        self.assertEqual(self.solve(page, ai_reader=lambda png: None), {"captcha": "ai_failed"})
        self.assertEqual(self.solve(page, ai_reader=None), {"captcha": "ai_unavailable"})
        self.assertIsNone(page.inp.filled)

    def test_puzzle_and_check_types_go_to_human_from_the_start(self) -> None:
        for t in ("puzzle", "check", "slider"):
            res = self.solve(_Page(), acc={**ACC, "captcha_type": t}, ai_reader=lambda png: self.fail("AI を呼ばない"))
            self.assertEqual(res, {"captcha": "needs_user", "detail": "unsupported_type"})

    def test_no_config_or_form_never_guesses(self) -> None:
        page = _Page()
        res = self.solve(page, acc={"id": "kyoto"}, ai_reader=lambda png: self.fail("AI を呼ばない"))
        self.assertEqual(res, {"captcha": "needs_user", "detail": "form_no_config"})
        res = self.solve(_Page(form=False), ai_reader=lambda png: self.fail("AI を呼ばない"))
        self.assertEqual(res, {"captcha": "needs_user", "detail": "form_no_input"})
        res = self.solve(_Page(image=False), ai_reader=lambda png: self.fail("AI を呼ばない"))
        self.assertEqual(res, {"captcha": "needs_user", "detail": "form_no_image"})

    def test_human_reads_the_image_and_ai_is_not_used(self) -> None:
        asked: list[dict] = []

        class Human:
            def ask(self, *, kind, image_b64=None, hint=""):
                asked.append({"kind": kind, "image": image_b64, "hint": hint})
                return ANSWER

        page = _Page()
        res = self.solve(page, human=Human(), ai_reader=lambda png: self.fail("人が読む時は AI を使わない"))
        self.assertEqual(res, {"captcha": "passed", "by": "human"})
        self.assertEqual(asked[0]["kind"], "captcha")
        self.assertEqual(base64.b64decode(asked[0]["image"]), PNG)  # 渡すのは切り抜いた画像だけ
        self.assertEqual(asked[0]["hint"], "英数字5文字")
        self.assertEqual(page.inp.filled, ANSWER)
        self.assertNotIn(ANSWER, self.audit_text())

    def test_human_timeout_does_not_fill(self) -> None:
        page = _Page()
        human = mock.Mock()
        human.ask.return_value = None
        res = self.solve(page, human=human)
        self.assertEqual(res, {"captcha": "human_timeout"})
        self.assertIsNone(page.inp.filled)


class HelpRequestKindTest(_Tmp):
    CFG = {"accounts": [ACC, {"id": "shiga", "match": "★滋賀", "label": "滋賀銀行"}, {"id": "nagoya", "match": "★名古屋"}]}

    def test_captcha_results_become_the_right_requests(self) -> None:
        results = [
            {"name": "★京都", "ok": False, "reason": "captcha", "captcha": "ai_failed"},
            {"name": "★滋賀", "ok": False, "reason": "captcha", "captcha": "needs_user", "detail": "form_no_config"},
            {"name": "★名古屋", "ok": False, "reason": "captcha", "captcha": "needs_user", "detail": "unsupported_type"},
        ]
        store = rq.MemoryStore()
        made = gate.open_help_requests(results, self.CFG, run_id="r1", store=store)
        self.assertEqual([(m["site"], m["kind"]) for m in made], [("kyoto", "captcha"), ("shiga", "unknown_screen"), ("nagoya", "decision")])

    def test_only_captcha_and_otp_get_start_buttons(self) -> None:
        self.assertEqual(set(rq.INPUT_KINDS), {"captcha", "otp"})


class SeparationTest(unittest.TestCase):
    def test_captcha_modules_do_not_touch_transfer_otp(self) -> None:
        import re

        for name in ("jarvis_captcha.py", "jarvis_captcha_ai_reader.py"):
            src = (REPO / "scripts" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*(from|import)\s+jarvis_transfer_otp\b", src, re.M), name)

    def test_ai_reader_script_gives_the_model_only_the_image_name(self) -> None:
        src = (REPO / "scripts" / "jarvis_captcha_ai_reader.py").read_text(encoding="utf-8")
        self.assertIn('"--allowedTools", "Read"', src)
        self.assertNotIn("ANTHROPIC_API_KEY", src)  # 従量課金の API は使わない
        self.assertIn("cwd=str(img.parent)", src)


if __name__ == "__main__":
    unittest.main()
