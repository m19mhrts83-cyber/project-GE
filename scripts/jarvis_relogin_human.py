#!/usr/bin/env python3
"""人の入力を受け取る口（アイテム321 P2・設計案 N06/N07/N12）。

Mac の処理が「いま人の入力が要る」場面（ログインのコード・画像文字）に来た時、依頼の行に
入力欄の指示を出して待ち、松野さんがページに入れた値を 1 回だけ受け取る。

守り:
  - 1 つの依頼につき ask は 1 回だけ（コード入力 1 回・打ち直しは新しい依頼＝台帳の上限に数える）
  - 受け取ったら answer を即座に消す。時間切れ・取り消し・「あとで」「手動」に変わった時は何も入れずに閉じる
  - 受けるのは INPUT_KINDS（画像文字・ログインのコード）だけ。パスワード・秘密の質問・送金コードは受けない
  - 値は audit に登録して伏せる。戻り値以外には残さない
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_relogin_audit as audit  # noqa: E402
from jarvis_relogin_requests import INPUT_KINDS, Store  # noqa: E402

CLOSING_STATES = ("expired", "cancelled", "later", "manual", "done", "failed")


class AskLimit(RuntimeError):
    pass


class HumanChannel:
    def __init__(
        self,
        store: Store,
        request_id: str,
        *,
        timeout_sec: float = 300.0,
        poll_sec: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store = store
        self.rid = request_id
        self.timeout_sec = timeout_sec
        self.poll_sec = poll_sec
        self._sleep = sleep
        self._clock = clock
        self._asked = False

    def _clear(self, fields: dict | None = None) -> None:
        self.store.update(self.rid, {"prompt_image": None, "answer": None, **(fields or {})})

    def ask(self, *, kind: str, image_b64: str | None = None, hint: str = "") -> str | None:
        """入力欄を出して答えを待つ。時間切れ・取り消しは None（何も送らない）。"""
        if kind not in INPUT_KINDS:
            raise ValueError("kind_not_accepted")
        if self._asked:
            raise AskLimit("ask_once")
        self._asked = True
        row = self.store.get(self.rid) or {}
        site = row.get("site", "")
        self.store.update(
            self.rid,
            {"state": "awaiting_input", "kind": kind, "prompt_image": image_b64, "prompt_hint": hint[:40] or None, "answer": None},
        )
        audit.record("human_ask", site=site, step="N12", actor="human", result="waiting", reason=kind)
        deadline = self._clock() + self.timeout_sec
        while True:
            cur = self.store.get(self.rid) or {}
            state = cur.get("state")
            if state == "input_received" and cur.get("answer"):
                ans = str(cur["answer"])
                audit.register_secret(ans)
                self._clear({"state": "running"})  # 読んだらすぐ消す
                audit.record("human_answer", site=site, step="N12", actor="human", result="ok", reason=kind)
                return ans
            if state in CLOSING_STATES:
                self._clear()
                return None
            if self._clock() >= deadline:
                self._clear({"state": "expired", "result": "timeout"})
                audit.record("human_answer", site=site, step="N13", actor="program", result="skipped", reason="timeout")
                return None
            self._sleep(self.poll_sec)

    def finish(self, outcome: str) -> None:
        """passed → done、retry/failed → failed。画像・答えは必ず消す。"""
        state = "done" if outcome == "passed" else "failed"
        self._clear({"state": state, "result": outcome})
