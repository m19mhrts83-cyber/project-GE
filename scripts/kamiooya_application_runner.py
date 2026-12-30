#!/usr/bin/env python3
"""申込同期の実行管理。同期本体・承認条件には触れず、通信待ちと障害を区別する。"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

JST = timezone(timedelta(hours=9))
HOSTS = ("github.com", "sheets.googleapis.com", "oauth2.googleapis.com")
SYNC_HEAD = "【ops】神大家AIナビ 申込シートの取り込みが2回続けて失敗"
NETWORK_HEAD = "【ops】000 申込シート取り込み・通信待ち"
RECOVERY_TEXT = "🟢 戻りました。申込シートの取り込み・自動承認処理は正常終了しました。"


def dns_ready(timeout: float) -> bool:
    # getaddrinfo 自体が長く止まる場合も子プロセスを打ち切り、5分の上限を守る。
    code = "import socket,sys; [socket.getaddrinfo(h,443,type=socket.SOCK_STREAM) for h in sys.argv[1:]]"
    try:
        return subprocess.run([sys.executable, "-c", code, *HOSTS], timeout=timeout,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def wait_for_network(probe=dns_ready, *, clock=time.monotonic, sleep=time.sleep,
                     limit: float = 300, interval: float = 10) -> bool:
    deadline = clock() + limit
    while clock() < deadline:
        if probe(min(10, deadline - clock())):
            return True
        remaining = deadline - clock()
        if remaining > 0:
            sleep(min(interval, remaining))
    return False


def auto_failed(output: str) -> bool:
    return any(line.startswith("自動承認") and (
        line.startswith("自動承認 失敗") or re.search(r"(?:メール|承認)失敗 [1-9][0-9]* 件", line)
    ) for line in output.splitlines())


# 自動承認では片付かず、人が管理画面で見る必要がある物（未払いは支払い後に自動で承認されるので入れない）
REVIEW_KEYS = ("人の確認へ", "スイッチ外", "シートになし", "番号かメールが空")
REVIEW_REMIND_SEC = 3 * 86400
REVIEW_BOT_CODE = "002"  # 神大家AI推進（config/orca_bots.json）
REVIEW_SENDER = "jarvis-002-kamiooya-approval"  # launchd から渡す時の差出人の名札


def review_counts(auto_line: str) -> dict[str, int] | None:
    """自動承認の行から、人の確認が要る件数を読む。行の形が違えば None（渡した記録を変えない）。"""
    out = {}
    for key in REVIEW_KEYS:
        m = re.search(re.escape(key) + r" ([0-9]+)", auto_line)
        if not m:
            return None
        out[key] = int(m.group(1))
    return out


class Runner:
    def __init__(self, home: Path, *, network=wait_for_network, run=subprocess.run,
                 sleep=time.sleep, now=time.time, notify: Callable | None = None,
                 handoff: Callable[[str, str], None] | None = None):
        self.repo = home / "git-repos"
        self.wt = Path(os.environ.get("KAMIOOYA_APPLICATION_WT", str(home / ".jarvis_worktrees/kamiooya-application")))
        self.logs = home / "Library/Logs/kamiooya_application_sync"
        self.state_path = self.logs / "state.json"
        self.py = os.environ.get("JARVIS_PYTHON", str(home / "selenium_env/venv/bin/python"))
        self.network, self.run, self.sleep, self.now = network, run, sleep, now
        self.notify = notify or self.post
        self.handoff = handoff or self.send_to_bot
        self.state: dict = {}

    def save(self):
        self.logs.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.state_path)

    def log(self, text: str):
        self.logs.mkdir(parents=True, exist_ok=True)
        with (self.logs / "sync.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.fromtimestamp(self.now(), JST):%F %T} {text}\n")

    def post(self, text: str, thread_ts: str = "") -> dict:
        # 既存の環境読取・投稿経路を使う。秘密の値や本文をログに出さない。
        import kamiooya_qa_release as rel
        import jarvis_slack_webhook_post as wh
        rel.load_env()
        with tempfile.TemporaryDirectory() as directory:
            receipt = Path(directory) / "receipt.json"
            cmd = [self.py, str(Path(wh.__file__)), "--agent", "000", "--channel", "ops", "--text", text,
                   "--receipt-file", str(receipt), "--signal", "off", "--no-fb-footer"]
            if thread_ts:
                cmd.extend(["--thread-ts", thread_ts])
            res = self.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if receipt.exists():
                return json.loads(receipt.read_text(encoding="utf-8"))
            return {"status": "unknown" if res.returncode in (0, 4) else "failed"}

    def find_parent(self, alert: dict) -> str:
        """Webhook は ts を返さない。既存投稿（移行前を含む）を読んで特定する。"""
        import kamiooya_qa_release as rel
        import jarvis_slack_captain as cap
        import urllib.parse
        import urllib.request
        rel.load_env()
        url = os.environ.get("SLACK_WEBHOOK_AI_TEAM_OPS") or os.environ.get("SLACK_WEBHOOK_AI_TEAM_REPORT", "")
        channel = cap.channel_for_webhook(url)
        token = cap.token()
        if not channel or not token:
            return ""
        params = {"channel": channel, "oldest": str(alert["since"]), "limit": "200"}
        for _ in range(20):
            req = urllib.request.Request(cap.API + "conversations.history?" + urllib.parse.urlencode(params),
                                         headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=10) as response:
                data = json.loads(response.read())
            if not data.get("ok"):
                return ""
            for message in data.get("messages", []):
                lines = str(message.get("text") or "").removeprefix("【#ops】\n").splitlines()
                if (cap.is_jarvis_app(message) and message.get("thread_ts") in (None, "", message.get("ts")) and
                        lines and lines[0] == alert["head"]):
                    return str(message["ts"])
            cursor = data.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break
            params["cursor"] = cursor
        return ""

    def alert(self, key: str, head: str, detail: str):
        alert = self.state.get(key)
        if alert and alert.get("status") != "failed":
            return
        alert = {"head": head, "since": self.now() - 60, "status": "unknown"}
        self.state[key] = alert
        self.save()  # 送った後の中断で二重送信しない
        try:
            alert.update(self.notify(f"{head}\n{detail}\nログ: ~/Library/Logs/kamiooya_application_sync/sync.log"))
        except (Exception, SystemExit):
            self.log("通知結果不明（再送せず、次回に投稿を照合）")
        self.save()

    def recover(self, key: str):
        alert = self.state.get(key)
        if not alert:
            return
        if alert.get("recovery_status") == "unknown":
            self.state.pop(key)  # 返信後の中断・タイムアウトは再送しない。次の障害は別に通知する。
            self.save()
            return
        if alert.get("status") == "failed":
            self.state.pop(key)  # 未送信と確定した赤には返信しない
            self.save()
            return
        try:
            ts = alert.get("ts") or self.find_parent(alert)
            if not ts:
                self.log("復旧通知保留（元投稿を特定できず。次回の正常終了で再確認）")
                return
            alert["ts"] = ts
            alert["recovery_status"] = "unknown"
            self.save()
            result = self.notify(RECOVERY_TEXT, ts)
            if result.get("status") == "failed":
                alert.pop("recovery_status", None)
                self.save()
                return
            # 結果不明でも再投稿しない。元の赤のスレッド以外には送らない。
            self.state.pop(key)
            self.save()
        except (Exception, SystemExit):
            self.log("復旧通知保留（投稿先・送信結果を確認できず）")

    def send_to_bot(self, subject: str, body: str):
        """002 のボットへ Orca の中だけで渡す（メール・Slack には出さない）。"""
        import jarvis_mail_action_dio as dio
        bots = json.loads((dio.REPO / "config/orca_bots.json").read_text(encoding="utf-8"))["bots"]
        name = next(b["name"] for b in bots if b["code"] == REVIEW_BOT_CODE)
        orca = dio.find_orca()
        if not orca:
            raise RuntimeError("orca が見つからない")
        dio.send_to_bot(orca, subject, body, {"bot": {"name": name}, "handoff": {"sender_handle": REVIEW_SENDER}})

    def hand_over_review(self, auto_line: str):
        """人の確認が要る承認待ちを 002 へ渡す。増えた時と、残ったまま3日たった時だけ。失敗は次の回にやり直す。

        116 メール要対応が「承認をお願いします」の自動通知を赤から外した分の受け皿（2026-12-31）。
        """
        counts = review_counts(auto_line)
        if counts is None:
            return
        prev = self.state.get("review_handoff") or {}
        before = prev.get("counts") or {}
        if not any(counts.values()):
            if prev:
                self.state.pop("review_handoff")
                self.save()
            return
        grew = any(n > int(before.get(k, 0)) for k, n in counts.items())
        if not grew and self.now() - float(prev.get("at", 0)) < REVIEW_REMIND_SEC:
            if counts != before:  # 減った分は覚え直す（次に増えた時に気づくため）
                self.state["review_handoff"] = {**prev, "counts": counts}
                self.save()
            return
        detail = "・".join(f"{k} {n}人" for k, n in counts.items() if n)
        try:
            self.handoff(
                "【002】AIナビ 新規登録の承認待ち: 人の確認が要る分",
                "神大家AIナビの新規登録で、自動承認では片付かない承認待ちがあります。\n"
                f"内訳: {detail}\n\n"
                "やること:\n"
                "1. 管理者メニュー「ユーザ一覧」の承認待ちと「申込シート」欄を見て、理由を確かめる\n"
                "2. 承認するか・申込者へ連絡するかは松野さんか運営が決める（勝手に承認・送信しない）\n"
                "3. 名前・メール・会員番号は公開リポや Slack に書かない\n\n"
                "未払いの人は、支払い済みになれば毎時の取り込みで自動承認されるので、ここには入れていません。\n"
                "残っている間は3日ごとにもう一度渡します。",
            )
        except subprocess.TimeoutExpired:
            self.log("承認待ちの受け渡し: 結果不明（重ねて渡さず、残っていれば3日後にもう一度）")
        except (Exception, SystemExit) as e:
            self.log(f"承認待ちの受け渡しに失敗（次の回にやり直す） {type(e).__name__}")
            return
        else:
            self.log(f"承認待ちを 002 へ渡した（{detail}）")
        self.state["review_handoff"] = {"counts": counts, "at": self.now()}
        self.save()

    def record(self, ok: bool, *, summary: str = "", reason: str = "", head: str = "?") -> int:
        now = datetime.fromtimestamp(self.now(), JST)
        fails = int(self.state.get("consecutive_failures", 0))
        if ok:
            # 旧 runner で出た赤にも、履歴で親を特定できた場合だけ復旧を返す。
            if fails >= 2 and "sync_alert" not in self.state:
                self.state["sync_alert"] = {"head": SYNC_HEAD, "since": self.now() - 35 * 86400, "status": "unknown"}
            self.state.update(last_success_date=now.strftime("%F"), last_success_hour=now.strftime("%FT%H"),
                              consecutive_failures=0)
            self.log(f"OK (main {head}){(' ' + summary) if summary else ''}")
            self.save()
            self.recover("sync_alert")
            self.recover("network_alert")
            return 0
        self.state["consecutive_failures"] = fails + 1
        self.log(f"FAIL #{fails + 1} (main {head}) {reason}")
        self.save()
        if fails + 1 >= 2:
            last = self.state.get("last_success_date") or "不明"
            self.alert("sync_alert", SYNC_HEAD,
                       f"判定: 🔴 取り込み・承認・メールの処理に失敗（最後の成功 {last}）。通信待ちとは別の障害です")
        return 1

    def command(self, args: list[str], *, cwd: Path | None = None):
        try:
            return self.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except OSError:
            return subprocess.CompletedProcess(args, 1, stdout="")

    def execute(self, *, force=False) -> int:
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        if os.environ.get("KAMIOOYA_APPLICATION_SYNC_DISABLE") == "1":
            self.log("disabled")
            return 0
        now = datetime.fromtimestamp(self.now(), JST)
        today, hour = now.strftime("%F"), now.strftime("%FT%H")
        until = os.environ.get("KAMIOOYA_APPLICATION_SYNC_HOURLY_UNTIL", "2027-01-15")
        if not force and ((today > until and self.state.get("last_success_date") == today) or
                          (today <= until and self.state.get("last_success_hour") == hour)):
            return 0
        if not self.network():
            self.state["network_skips"] = int(self.state.get("network_skips", 0)) + 1
            since = self.state.setdefault("network_unavailable_since", self.now())
            self.log("NETWORK_SKIP 通信なし（スリープ明け）。失敗数は変更しない")
            self.save()
            if self.now() - since >= 3 * 3600:
                self.alert("network_alert", NETWORK_HEAD,
                           "判定: 🟡 起動した取り込み処理が3時間以上、名前解決できず見送り。Mac自体の停止とは別です")
            return 0
        self.state.pop("network_unavailable_since", None)
        self.save()
        if not (self.wt / ".git").exists():
            self.wt.parent.mkdir(parents=True, exist_ok=True)
            self.command(["git", "-C", str(self.repo), "worktree", "prune"])
            if (self.command(["git", "-C", str(self.repo), "fetch", "-q", "origin", "main"]).returncode or
                self.command(["git", "-C", str(self.repo), "worktree", "add", "-q", "--detach", str(self.wt), "origin/main"]).returncode):
                return self.record(False, reason="専用worktreeの準備に失敗")
        for attempt in range(4):
            if (not self.command(["git", "-C", str(self.wt), "fetch", "-q", "origin", "main"]).returncode and
                not self.command(["git", "-C", str(self.wt), "checkout", "-q", "-f", "--detach", "origin/main"]).returncode):
                break
            self.sleep(2 ** (attempt + 1))
        else:
            return self.record(False, reason="git fetch/checkout に失敗（名前解決の事前確認後）")
        head = self.command(["git", "-C", str(self.wt), "rev-parse", "--short", "HEAD"]).stdout.strip()[:16]
        for attempt in range(1, 4):
            result = self.command([self.py, "scripts/kamiooya_application_sync.py"], cwd=self.wt)
            output = result.stdout or ""
            if "反映しました" in output:
                # 取り込み済みなら承認・メール失敗でもその場で再実行しない。
                auto = next((line[:400] for line in reversed(output.splitlines()) if line.startswith("自動承認")), "")
                count = re.search(r"申込シート: [0-9]+ 件", output)
                summary = " ".join(x for x in (count.group() if count else "", auto) if x)
                if re.search(r"^登録人数の記録(?: 失敗|: 表がまだ無い)", output, re.M):
                    summary += " 登録人数の記録に失敗"
                ok = result.returncode == 0 and not auto_failed(output)
                rc = self.record(ok, summary=summary, reason="取り込み後の処理に失敗" if not ok else "", head=head)
                self.hand_over_review(auto)
                return rc
            self.sleep(attempt * 30)
        # 外部エラー本文には個人情報が混ざり得るので、分類だけをログに残す。
        return self.record(False, reason="申込シートの読み取り・反映に失敗", head=head)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    return Runner(Path.home()).execute(force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
