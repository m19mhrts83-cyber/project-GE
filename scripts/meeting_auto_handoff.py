#!/usr/bin/env python3
"""会議録音の自動書き起こし → 大佐（ボット）の新しいチャットへ「場所だけ」を渡す。

- 確認・書き起こし・受け渡しはプログラム（AI を呼ばない）。まとめと Notion の置き場所の判断だけを大佐（AI）が行う。
- 見る場所: ~/.jarvis_state/meeting/in/ と ~/Downloads（iPhone の Speakly から AirDrop で届く）。
- 台帳: ~/.jarvis_state/meeting/handed.json。初回は今ある物を全部「見た」にして処理しない。
- 書き込み途中を避ける: 最後の更新から 60 秒以上たち、前回の実行から大きさが変わらない物だけ。
  ~/Downloads の物は、長さ 3 分以上（測れれば）か 1MB 以上のみ。
- 失敗は台帳に error で残し、同じ物は再試行しない（置き直して大きさ・更新時刻が変わったら再試行）。
- ログは ~/Library/Logs/jarvis_meeting_auto/run.log。ファイル名と結果だけ。音声の中身・人名は書かない。
- 書き起こし・本文・人名は send の本文に入れない（パスと録音の長さ・作成時刻だけ）。

使い方:
  python3 scripts/meeting_auto_handoff.py            # 通常（launchd から）
  python3 scripts/meeting_auto_handoff.py --dry-run  # send を打たず、打つコマンドと本文を表示。「受け渡し済み」は台帳に書かない（確認用の記録は残る）
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path.home()
REPO = Path(__file__).resolve().parent.parent
STATE_DIR = HOME / ".jarvis_state" / "meeting"
IN_DIR = STATE_DIR / "in"
OUT_DIR = STATE_DIR / "out"
DOWNLOADS = HOME / "Downloads"
LOG_DIR = HOME / "Library" / "Logs" / "jarvis_meeting_auto"
EXTS = {".opus", ".m4a", ".wav", ".mp3", ".flac", ".aac"}
SETTLE_SEC = 60
DL_MIN_BYTES = 1_000_000
DL_MIN_SEC = 180
TRANSCRIBE_PY = HOME / ".venvs" / "speaker_id" / "bin" / "python"
TRANSCRIBE_SCRIPT = REPO / "scripts" / "meeting_hq_transcribe.py"
ORCA_FALLBACKS = [
    "/Applications/Orca.app/Contents/Resources/bin/orca",
    "/opt/homebrew/bin/orca",
    "/usr/local/bin/orca",
    str(HOME / ".local" / "bin" / "orca"),
]
BOT = "bot:★000特命_シャア大佐"
SKILL = "~/.orca/bots/001/skills/meeting-transcribe/SKILL.md"
TRANSCRIBE_TIMEOUT = 3 * 3600
SEND_TIMEOUT = 120

LOG_PATH: Path | None = None


def log(msg: str) -> None:
    line = f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')} {msg}"
    print(line, flush=True)
    if LOG_PATH:
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def find_orca() -> str | None:
    env = os.environ.get("ORCA_CLI_COMMAND")
    if env and os.access(env, os.X_OK):
        return env
    w = shutil.which("orca")
    if w:
        return w
    for c in ORCA_FALLBACKS:
        if os.access(c, os.X_OK):
            return c
    return None


def probe_duration(p: Path) -> float | None:
    """ffprobe があればそれ、無ければ afinfo。測れなければ None。"""
    for cmd in (
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(p)],
        ["/usr/bin/afinfo", str(p)],
    ):
        exe = shutil.which(cmd[0]) or (cmd[0] if os.path.isabs(cmd[0]) and os.access(cmd[0], os.X_OK) else None)
        if not exe:
            continue
        try:
            r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode != 0:
            continue
        if cmd[0] == "ffprobe":
            try:
                return float(r.stdout.strip())
            except ValueError:
                continue
        for ln in r.stdout.splitlines():
            if "estimated duration" in ln:
                try:
                    return float(ln.split(":", 1)[1].split()[0])
                except (ValueError, IndexError):
                    pass
    return None


def fmt_dur(sec: float | None) -> str:
    if sec is None:
        return "不明"
    s = int(round(sec))
    return f"{s // 3600}時間{s % 3600 // 60}分" if s >= 3600 else f"{s // 60}分{s % 60}秒"


def load_ledger(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("files"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"initialized": None, "files": {}}


def save_ledger(path: Path, d: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def scan(dirs: list[Path]) -> list[Path]:
    found = []
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            for p in d.iterdir():
                if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in EXTS:
                    found.append(p)
        except OSError:
            continue
    return sorted(found)


def sig(p: Path) -> dict:
    st = p.stat()
    return {"size": st.st_size, "mtime": int(st.st_mtime)}


def out_stem(p: Path, out_dir: Path) -> str:
    stem = p.stem
    if (out_dir / f"{stem}.md").exists():
        stem += "_" + dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y%m%d%H%M")
    return stem


def transcribe(audio: Path, stem: str, out_dir: Path, transcriber: list[str] | None) -> tuple[Path, Path]:
    cmd = (transcriber or [str(TRANSCRIBE_PY), str(TRANSCRIBE_SCRIPT)]) + [
        "--audio", str(audio), "--name", stem, "--out-dir", str(out_dir), "--speakers", "0",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=TRANSCRIBE_TIMEOUT, cwd=str(REPO))
    if r.returncode != 0:
        # 出力に音声の中身が混ざりうるので終了コードだけ残す
        raise RuntimeError(f"書き起こし失敗 (exit {r.returncode})")
    md, js = out_dir / f"{stem}.md", out_dir / f"{stem}.json"
    if not md.exists() or not js.exists():
        raise RuntimeError("書き起こしの出力ファイルが無い")
    return md, js


def build_body(audio: Path, md: Path, js: Path, dur: float | None) -> str:
    st = audio.stat()
    created = dt.datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_mtime)).astimezone().isoformat(timespec="minutes")
    return (
        "会議の録音を Mac の中で書き起こしました。場所だけ渡します。\n"
        f"- 書き起こし(md): {md}\n"
        f"- 書き起こし(json): {js}\n"
        f"- 元の音声: {audio}\n"
        f"- 録音の長さ: {fmt_dur(dur)}\n"
        f"- 録音の作成時刻: {created}\n\n"
        f"{SKILL} の 3〜4 に従い、カレンダーと照らして何の会議かを決め、"
        "Notion に下書き（private draft）でまとめる。Todoist・カレンダー・送信はしない。"
        "終わったらアイテム488 に1行で結果を書く。\n"
    )


def send(orca: str, subject: str, body: str, dry: bool) -> None:
    fd, bp = tempfile.mkstemp(prefix="meeting_handoff_", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(bp, 0o600)
        cmd = [orca, "orchestration", "send", "--to", BOT, "--chat", "new", "--type", "handoff",
               "--subject", subject, "--body-file", bp]
        if dry:
            print("[dry-run] 打つはずのコマンド:\n  " + " ".join(f"'{c}'" if " " in c or "★" in c else c for c in cmd))
            print("[dry-run] 本文:\n" + "".join("  " + l for l in body.splitlines(True)))
            return
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=SEND_TIMEOUT)
        if r.returncode != 0:
            raise RuntimeError(f"send 失敗 (exit {r.returncode})")
    finally:
        try:
            os.unlink(bp)
        except OSError:
            pass


def run(a: argparse.Namespace) -> int:
    global LOG_PATH
    state = Path(a.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    LOG_PATH = Path(a.log_file)
    lock_f = open(state / "auto_handoff.lock", "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("別の実行が動いているので終了")
        return 0

    ledger_path = state / "handed.json"
    ledger = load_ledger(ledger_path)
    files = ledger["files"]
    in_dir, dl_dir = Path(a.in_dir), Path(a.downloads_dir)
    in_dir.mkdir(parents=True, exist_ok=True)
    cands = scan([in_dir, dl_dir])

    if ledger["initialized"] is None:
        for p in cands:
            files[str(p)] = {**sig(p), "status": "seen", "ts": int(time.time())}
        ledger["initialized"] = int(time.time())
        save_ledger(ledger_path, ledger)
        log(f"初回: 既存 {len(cands)} 件を見たとして記録、処理なし")
        return 0

    orca = a.orca or find_orca()
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    transcriber = a.transcriber.split() if a.transcriber else None
    now = time.time()
    changed = False

    for p in cands:
        key = str(p)
        s = sig(p)
        rec = files.get(key)
        if rec and rec.get("size") == s["size"] and rec.get("mtime") == s["mtime"] and rec.get("status") in ("seen", "handed", "error"):
            continue
        # 書き込み途中の判定: 更新から settle 秒、かつ前回見た大きさと同じ
        if now - p.stat().st_mtime < a.settle_sec:
            log(f"待機(更新が新しい): {p.name}")
            continue
        pend = files.get(key) if rec and rec.get("status") == "pending" else None
        if not pend or pend.get("size") != s["size"]:
            files[key] = {**s, "status": "pending", "ts": int(now)}
            changed = True
            log(f"待機(大きさ確認の1周目): {p.name}")
            continue
        dur = probe_duration(p)
        if dl_dir in p.parents or p.parent == dl_dir:
            if not ((dur is not None and dur >= DL_MIN_SEC) or s["size"] >= DL_MIN_BYTES):
                files[key] = {**s, "status": "seen", "ts": int(now), "msg": "Downloadsの小さい音声"}
                changed = True
                log(f"対象外(短く小さい): {p.name}")
                continue
        if not orca:
            log(f"orca が見つからない: {p.name} は保留")
            continue
        stem = out_stem(p, out_dir)
        try:
            log(f"書き起こし開始: {p.name}")
            md, js = transcribe(p, stem, out_dir, transcriber)
            log(f"書き起こし完了: {p.name} -> {stem}")
            send(orca, f"会議の書き起こし: {stem}", build_body(p, md, js, dur), a.dry_run)
            if not a.dry_run:
                files[key] = {**s, "status": "handed", "ts": int(time.time()), "out": stem}
                changed = True
            log(f"{'(dry-run) ' if a.dry_run else ''}受け渡し済み: {p.name}")
        except Exception as e:  # noqa: BLE001
            files[key] = {**s, "status": "error", "ts": int(time.time()), "msg": str(e)[:200]}
            changed = True
            log(f"error: {p.name}: {e}")
        if changed:
            save_ledger(ledger_path, ledger)

    if changed:
        save_ledger(ledger_path, ledger)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="send を打たず、打つコマンドと本文を表示。受け渡し済みは台帳に書かない")
    p.add_argument("--state-dir", default=str(STATE_DIR))
    p.add_argument("--in-dir", default=str(IN_DIR))
    p.add_argument("--downloads-dir", default=str(DOWNLOADS))
    p.add_argument("--out-dir", default=str(OUT_DIR))
    p.add_argument("--log-file", default=str(LOG_DIR / "run.log"))
    p.add_argument("--settle-sec", type=int, default=SETTLE_SEC)
    p.add_argument("--orca", help="orca の実行ファイル（既定: ORCA_CLI_COMMAND → PATH → 既知の場所）")
    p.add_argument("--transcriber", help="テスト用: 書き起こしコマンドの差し替え（--audio 等を後ろに付ける）")
    return run(p.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
