#!/usr/bin/env python3
"""画像文字（文字入力型）の対応（アイテム321 P3・設計案 N07）。

流れ: 画像文字の部分だけを切り抜く → AI が 1 回だけ読む（定額の枠内）→ プログラムが入れる。
外れた・読めない・AI が使えない時は人へ（入力ページで画像を見て入れてもらう）。パズル型・チェック型は最初から人。

守り:
  - 切り抜きは画像文字の要素だけ（設定の captcha_image_selector で見えている要素が 1 つの時）。ページ全体の撮影はしない
  - AI に渡す物は切り抜いた画像だけ。口座情報・パスワード・URL・口座名は渡さない（作業用の空の一時フォルダで動かす）
  - AI は 1 回だけ。答えが「英数字 3〜12 文字」の形でなければ捨てる（外れ扱い・打ち直さない）
  - 入力欄・ボタンは設定（captcha_input_selector / captcha_submit_selector|captcha_submit_text）にある物だけ
  - 画像・答えはメモリの中だけ（一時ファイルは作業フォルダごと消す）。監査には読んだ者（ai／human）と結果の種類だけ
YAML 設定（口座ごと）: captcha_type: text | puzzle | check（text 以外は人へ。未設定は「分からない画面」）
"""
from __future__ import annotations

import base64
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_relogin_audit as audit  # noqa: E402
from jarvis_relogin_gate import _single_visible, fill_form, resolve_form  # noqa: E402

ANSWER_RE = re.compile(r"^[A-Za-z0-9]{3,12}$")
AI_TIMEOUT_SEC = 90


def clean_ai_answer(raw: str | None) -> str | None:
    """AI の出力を答えの形に整える。形が合わなければ None（外れ扱い）。"""
    lines = [ln.strip() for ln in str(raw or "").strip().splitlines() if ln.strip()]
    if not lines:
        return None
    cand = re.sub(r"[\s　`'\"「」]", "", lines[-1])
    if cand.upper() == "UNREADABLE":  # 読めない時の合図（答えとして扱わない）
        return None
    return cand if ANSWER_RE.match(cand) else None


def read_with_ai(png: bytes, *, runner: Callable[..., Any] = subprocess.run, env: dict[str, str] | None = None) -> str | None:
    """切り抜いた画像だけを AI に渡して 1 回読ませる。使えない・外れは None。

    読ませる道具は JARVIS_CAPTCHA_AI_CMD（画像のパスを最後の引数に取り、答えを標準出力に出すコマンド）。
    未設定なら AI は使わない（人へ）。既定の実装は scripts/jarvis_captcha_ai_reader.py。
    """
    e = os.environ if env is None else env
    cmd = shlex.split((e.get("JARVIS_CAPTCHA_AI_CMD") or "").strip())
    if not cmd or not png:
        return None
    with tempfile.TemporaryDirectory(prefix="relogin_captcha_") as d:
        img = Path(d) / "captcha.png"
        fd = os.open(img, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(png)
        try:
            proc = runner([*cmd, str(img)], capture_output=True, text=True, timeout=AI_TIMEOUT_SEC, cwd=d)
        except Exception:
            return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    return clean_ai_answer(getattr(proc, "stdout", ""))


def captcha_settings(acc: dict[str, Any] | None) -> tuple[str, dict[str, str]]:
    """戻り: (型, 設定)。型は text / unsupported / none（未設定）。"""
    acc = acc or {}
    ctype = str(acc.get("captcha_type") or "").strip().lower()
    if not ctype:
        return "none", {}
    if ctype != "text":
        return "unsupported", {}
    return "text", {
        "image": str(acc.get("captcha_image_selector") or "").strip(),
        "input": str(acc.get("captcha_input_selector") or "").strip(),
        "submit_selector": str(acc.get("captcha_submit_selector") or "").strip(),
        "submit_text": str(acc.get("captcha_submit_text") or "").strip(),
        "hint": str(acc.get("captcha_hint") or "").strip(),
    }


def crop_captcha(page, image_selector: str) -> bytes | None:
    """画像文字の要素だけを撮る（見えている要素がちょうど 1 つの時）。ページ全体は撮らない。"""
    if not image_selector:
        return None
    el = _single_visible(page.locator(image_selector))
    if el is None:
        return None
    try:
        return el.screenshot()
    except Exception:
        return None


def solve_captcha_step(
    page,
    acc: dict[str, Any] | None,
    *,
    human=None,
    ai_reader: Callable[[bytes], str | None] | None = None,
    detect_blocker: Callable[[Any], str | None],
    site: str,
    run_id: str = "",
) -> dict[str, Any]:
    """画像文字を 1 回だけ解く。戻り（値なし）: {"captcha": ..., "detail": ...}

    captcha: passed / needs_user / ai_unavailable / ai_failed / human_timeout / fill_failed / still_required
    人の入力口（human）がある時は人が読む（AI は使わない）。無い時は AI を 1 回だけ。
    """
    ctype, st = captcha_settings(acc)
    if ctype == "none":
        audit.record("captcha", run_id=run_id, site=site, step="N07", actor="program", result="stopped", reason="form_no_config", captcha_reader="none")
        return {"captcha": "needs_user", "detail": "form_no_config"}
    if ctype == "unsupported":  # パズル型・チェック型は最初から人
        audit.record("captcha", run_id=run_id, site=site, step="N07", actor="program", result="stopped", reason="unsupported_type", captcha_reader="none")
        return {"captcha": "needs_user", "detail": "unsupported_type"}
    inp, btn, why = resolve_form(
        page, input_selector=st["input"], submit_selector=st["submit_selector"], submit_text=st["submit_text"]
    )
    if why != "ok":
        audit.record("captcha", run_id=run_id, site=site, step="N07", actor="program", result="stopped", reason=why, captcha_reader="none")
        return {"captcha": "needs_user", "detail": f"form_{why}"}
    png = crop_captcha(page, st["image"])
    if not png:
        audit.record("captcha", run_id=run_id, site=site, step="N07", actor="program", result="stopped", reason="no_image", captcha_reader="none")
        return {"captcha": "needs_user", "detail": "form_no_image"}

    if human is not None:
        reader = "human"
        answer = human.ask(kind="captcha", image_b64=base64.b64encode(png).decode("ascii"), hint=st["hint"])
        if not answer:
            audit.record("captcha", run_id=run_id, site=site, step="N12", actor="human", result="skipped", reason="timeout", captcha_reader=reader)
            return {"captcha": "human_timeout"}
    else:
        reader = "ai"
        if ai_reader is None:
            audit.record("captcha", run_id=run_id, site=site, step="N07", actor="program", result="skipped", reason="ai_unavailable", captcha_reader="none")
            return {"captcha": "ai_unavailable"}
        answer = ai_reader(png)  # 1 回だけ。打ち直さない
        if not answer:
            audit.record("captcha", run_id=run_id, site=site, step="N07", actor="ai", result="failed", reason="ai_failed", captcha_reader=reader)
            return {"captcha": "ai_failed"}
    audit.register_secret(answer)
    ok = fill_form(inp, btn, answer, page)
    del answer
    if not ok:
        audit.record("captcha", run_id=run_id, site=site, step="N07", actor=reader, result="failed", reason="fill_failed", captcha_reader=reader)
        return {"captcha": "fill_failed"}
    blocker = detect_blocker(page)
    if blocker in ("captcha", "otp_required"):
        audit.record("captcha", run_id=run_id, site=site, step="N07", actor=reader, result="failed", reason="still_required", captcha_reader=reader)
        return {"captcha": "still_required", "by": reader}
    audit.record("captcha", run_id=run_id, site=site, step="N07", actor=reader, result="ok", captcha_reader=reader)
    return {"captcha": "passed", "by": reader}
