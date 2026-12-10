#!/usr/bin/env python3
"""Vimeo の動画を Dropbox（Mac の同期フォルダ）へ退避する試作（案A: 所有者が発行した読み取りトークンを使う）。

段取り:
  1. inventory … 動画の一覧を API で取り、本数・合計容量・ダウンロード可否を集計して保存する（ダウンロードしない）
  2. download  … 一覧の順に、まだ済んでいない動画の元ファイル（無ければ一番大きい画質）を落とし、保存先へ置く。
                  済み記録（state.json）を毎本書くので、止まっても同じコマンドで続きから再開できる
  3. summary   … 済み／未了／失敗の本数と容量を表示する

トークン（VIMEO_ACCESS_TOKEN）は環境変数か --env-file の .env から読み、無ければ画面に出ない入力で聞く。値は表示もログ出力もしない。
Windows では同じ動きの scripts/vimeo_dropbox_backup.ps1（インストール不要）を使う。
必要な範囲: public, private, video_files（書き込み系の upload/edit/delete は不要）。

実行するのは運営（動画の所有者からトークンを受け取った人）の PC。保存先も運営の Dropbox。開発側はトークンも動画も受け取らない。
詳しい使い方: scripts/README_vimeo_dropbox_backup.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

API_BASE = "https://api.vimeo.com"
ACCEPT = "application/vnd.vimeo.*+json;version=3.4"
TOKEN_ENV = "VIMEO_ACCESS_TOKEN"
LIST_FIELDS = "uri,name,duration,created_time,modified_time,privacy.view,parent_folder.name,download"
META_DIR = "_meta"
INVENTORY_FILE = "inventory.json"
STATE_FILE = "state.json"
CHUNK = 1024 * 1024
DISK_MARGIN_BYTES = 5 * 1024**3  # 保存先の空きがこれを割りそうなら止める


# ---------------------------------------------------------------- トークン


def read_env_file(path: Path, key: str) -> str | None:
    """.env から1つのキーだけ読む（他の行は読み捨てる）。"""
    if not path.is_file():
        return None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip().strip('"').strip("'") or None
    return None


def load_token(env_file: Path | None) -> str:
    token = os.environ.get(TOKEN_ENV)
    if not token and env_file:
        token = read_env_file(env_file, TOKEN_ENV)
    if not token and sys.stdin.isatty():
        import getpass

        token = getpass.getpass("Vimeo のアクセストークンを貼り付けて Enter（画面には出ません）: ").strip() or None
    if not token:
        raise SystemExit(f"{TOKEN_ENV} が未設定です（環境変数か --env-file の .env に入れる。値は表示しません）")
    return token


# ---------------------------------------------------------------- API


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


Fetcher = Callable[[str, dict[str, str]], Response]


def urllib_fetch(url: str, headers: dict[str, str]) -> Response:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read() or b"")


class VimeoClient:
    def __init__(self, token: str, fetch: Fetcher = urllib_fetch, sleep: Callable[[float], None] = time.sleep):
        self._token = token
        self._fetch = fetch
        self._sleep = sleep

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"bearer {self._token}", "Accept": ACCEPT}

    def get_json(self, path_or_url: str, params: dict[str, Any] | None = None, retries: int = 5) -> dict[str, Any]:
        url = path_or_url if path_or_url.startswith("http") else API_BASE + path_or_url
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        for attempt in range(retries):
            r = self._fetch(url, self._headers())
            if r.status == 429 or 500 <= r.status < 600:
                wait = _retry_wait(r.headers, attempt)
                print(f"  API {r.status}。{wait:.0f}秒待って再試行", file=sys.stderr)
                self._sleep(wait)
                continue
            if r.status == 401:
                raise SystemExit("API 401: トークンが無効か取り消されています")
            if r.status == 403:
                raise SystemExit("API 403: トークンの範囲（public/private/video_files）かプランが足りない可能性")
            if r.status >= 400:
                raise RuntimeError(f"API {r.status}: {url.split('?')[0]}")
            self._respect_rate_limit(r.headers)
            return json.loads(r.body.decode("utf-8") or "{}")
        raise RuntimeError(f"API 再試行の上限: {url.split('?')[0]}")

    def _respect_rate_limit(self, headers: dict[str, str]) -> None:
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        if remaining is None or reset is None:
            return
        try:
            if int(remaining) > 3:
                return
            reset_at = datetime.fromisoformat(reset.replace("Z", "+00:00"))
        except ValueError:
            return
        wait = max(1.0, (reset_at - datetime.now(timezone.utc)).total_seconds() + 1)
        print(f"  API の残り回数が少ないので {wait:.0f}秒待つ", file=sys.stderr)
        self._sleep(min(wait, 900))

    def iter_videos(self, user: str = "me", per_page: int = 100) -> Iterable[dict[str, Any]]:
        page: str | None = f"/{'me' if user == 'me' else 'users/' + user}/videos"
        params: dict[str, Any] | None = {"per_page": per_page, "fields": LIST_FIELDS, "sort": "date", "direction": "asc"}
        while page:
            data = self.get_json(page, params)
            params = None  # next にはクエリが入っている
            yield from data.get("data", [])
            page = (data.get("paging") or {}).get("next")

    def get_video(self, video_id: str) -> dict[str, Any]:
        return self.get_json(f"/videos/{video_id}", {"fields": LIST_FIELDS})


def _retry_wait(headers: dict[str, str], attempt: int) -> float:
    ra = headers.get("retry-after")
    if ra and ra.isdigit():
        return float(ra)
    return min(60.0 * (attempt + 1), 300.0)


# ---------------------------------------------------------------- 選び方・名前


def video_id_of(video: dict[str, Any]) -> str:
    return str(video.get("uri", "")).rstrip("/").split("/")[-1]


def pick_download(video: dict[str, Any]) -> dict[str, Any] | None:
    """元ファイル（rendition/quality が source）を優先。無ければ一番大きいもの。"""
    items = [d for d in (video.get("download") or []) if d.get("link")]
    if not items:
        return None
    for d in items:
        if d.get("rendition") == "source" or d.get("quality") == "source":
            return d
    return max(items, key=lambda d: (int(d.get("size") or 0), int(d.get("width") or 0)))


_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(name: str, limit: int = 80) -> str:
    s = _UNSAFE.sub("_", name or "").strip().strip(".")
    s = re.sub(r"\s+", " ", s)
    return (s[:limit].rstrip() or "untitled")


def extension_of(d: dict[str, Any]) -> str:
    t = str(d.get("type") or "")
    if "/" in t:
        sub = t.split("/")[-1].lower()
        if sub in {"mp4", "quicktime", "x-matroska", "webm", "x-msvideo"}:
            return {"quicktime": "mov", "x-matroska": "mkv", "x-msvideo": "avi"}.get(sub, sub)
    path = urllib.parse.urlparse(str(d.get("link") or "")).path
    ext = Path(path).suffix.lstrip(".").lower()
    return ext if ext and len(ext) <= 5 else "mp4"


def target_relpath(video: dict[str, Any], d: dict[str, Any]) -> str:
    folder = safe_name(((video.get("parent_folder") or {}) or {}).get("name") or "", 60)
    fname = f"{video_id_of(video)}_{safe_name(video.get('name') or '')}.{extension_of(d)}"
    return f"{folder}/{fname}" if folder and folder != "untitled" else fname


# ---------------------------------------------------------------- 記録


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path: Path, default: Any) -> Any:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)  # 途中で止まっても壊れた記録を残さない


def inventory_row(video: dict[str, Any]) -> dict[str, Any]:
    d = pick_download(video)
    return {
        "id": video_id_of(video),
        "name": video.get("name"),
        "folder": ((video.get("parent_folder") or {}) or {}).get("name"),
        "duration_sec": video.get("duration"),
        "created_time": video.get("created_time"),
        "privacy": ((video.get("privacy") or {}) or {}).get("view"),
        "downloadable": d is not None,
        "rendition": (d or {}).get("rendition") or (d or {}).get("quality"),
        "size": int((d or {}).get("size") or 0),
        "relpath": target_relpath(video, d) if d else None,
    }


def summarize_inventory(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in rows if r["downloadable"]]
    return {
        "videos": len(rows),
        "downloadable": len(ok),
        "no_download_link": len(rows) - len(ok),
        "source_files": sum(1 for r in ok if r["rendition"] == "source"),
        "total_bytes": sum(r["size"] for r in ok),
        "total_duration_sec": sum(int(r["duration_sec"] or 0) for r in rows),
    }


def fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}TB"


# ---------------------------------------------------------------- ダウンロード


Downloader = Callable[[str, Path, int], int]


def http_download(url: str, part: Path, offset: int) -> int:
    """part へ追記で落とす。offset があれば Range で続きから。書いた後のサイズを返す。"""
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        resumed = offset and r.status == 206
        mode = "ab" if resumed else "wb"
        with open(part, mode) as f:
            shutil.copyfileobj(r, f, CHUNK)
    return part.stat().st_size


def run_download(
    client: VimeoClient,
    dest: Path,
    limit: int | None = None,
    max_bytes: int | None = None,
    downloader: Downloader = http_download,
    disk_free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
) -> dict[str, int]:
    meta = dest / META_DIR
    rows: list[dict[str, Any]] = load_json(meta / INVENTORY_FILE, {}).get("videos", [])
    if not rows:
        raise SystemExit("先に inventory を実行して一覧を作ってください")
    state: dict[str, Any] = load_json(meta / STATE_FILE, {"videos": {}})
    done_now = {"downloaded": 0, "skipped_done": 0, "failed": 0, "no_link": 0, "bytes": 0}

    for row in rows:
        vid = row["id"]
        rec = state["videos"].get(vid, {})
        if rec.get("status") == "done" and (dest / rec.get("relpath", "")).is_file():
            done_now["skipped_done"] += 1
            continue
        if limit is not None and done_now["downloaded"] >= limit:
            break
        if max_bytes is not None and done_now["bytes"] + row["size"] > max_bytes:
            print(f"今回の上限容量に達したので止める（{fmt_bytes(done_now['bytes'])}）")
            break
        if disk_free(dest) - row["size"] < DISK_MARGIN_BYTES:
            print("保存先の空きが足りないので止める。Dropbox で済みの分をオンラインのみにしてから再開")
            break

        # 一覧のリンクは時間で切れるので、落とす直前に1本ずつ取り直す
        try:
            video = client.get_video(vid)
        except RuntimeError as e:
            state["videos"][vid] = {**rec, "status": "failed", "error": str(e), "at": _now()}
            done_now["failed"] += 1
            save_json(meta / STATE_FILE, state)
            continue
        d = pick_download(video)
        if d is None:
            state["videos"][vid] = {"status": "no_link", "at": _now(), "name": row["name"]}
            done_now["no_link"] += 1
            save_json(meta / STATE_FILE, state)
            continue

        relpath = rec.get("relpath") or target_relpath(video, d)
        final = dest / relpath
        final.parent.mkdir(parents=True, exist_ok=True)
        part = final.with_name(final.name + ".part")
        expected = int(d.get("size") or 0)
        offset = part.stat().st_size if part.is_file() else 0
        print(f"[{vid}] {row['name']} … {fmt_bytes(expected)}（{d.get('rendition') or d.get('quality')}）")
        try:
            got = downloader(str(d["link"]), part, offset)
            if expected and got != expected:
                raise RuntimeError(f"サイズ不一致 {got} != {expected}")
            part.replace(final)
        except Exception as e:  # noqa: BLE001 次の動画へ進み、失敗は記録して後で再実行
            state["videos"][vid] = {
                "status": "failed",
                "relpath": relpath,
                "error": str(e)[:200],
                "at": _now(),
                "name": row["name"],
            }
            done_now["failed"] += 1
            save_json(meta / STATE_FILE, state)
            print(f"  失敗: {str(e)[:200]}（次回の download で続きから）", file=sys.stderr)
            continue
        state["videos"][vid] = {
            "status": "done",
            "relpath": relpath,
            "size": got,
            "rendition": d.get("rendition") or d.get("quality"),
            "at": _now(),
            "name": row["name"],
        }
        done_now["downloaded"] += 1
        done_now["bytes"] += got
        save_json(meta / STATE_FILE, state)
    return done_now


def build_summary(dest: Path) -> dict[str, Any]:
    meta = dest / META_DIR
    rows = load_json(meta / INVENTORY_FILE, {}).get("videos", [])
    st = load_json(meta / STATE_FILE, {"videos": {}})["videos"]
    counts: dict[str, int] = {"done": 0, "failed": 0, "no_link": 0, "pending": 0}
    done_bytes = 0
    for r in rows:
        s = st.get(r["id"], {}).get("status", "pending")
        counts[s] = counts.get(s, 0) + 1
        if s == "done":
            done_bytes += int(st[r["id"]].get("size") or 0)
    inv = summarize_inventory(rows) if rows else {}
    return {**counts, "videos": len(rows), "done_bytes": done_bytes, "total_bytes": inv.get("total_bytes", 0)}


# ---------------------------------------------------------------- CLI


def cmd_inventory(args: argparse.Namespace, client: VimeoClient) -> None:
    dest: Path = args.dest
    rows = [inventory_row(v) for v in client.iter_videos(args.user)]
    if args.max_videos:
        rows = rows[: args.max_videos]
    summary = summarize_inventory(rows)
    save_json(dest / META_DIR / INVENTORY_FILE, {"fetched_at": _now(), "summary": summary, "videos": rows})
    print(
        f"動画 {summary['videos']}本（落とせる {summary['downloadable']}本・うち元ファイル {summary['source_files']}本・"
        f"リンク無し {summary['no_download_link']}本）"
    )
    print(f"合計容量 {fmt_bytes(summary['total_bytes'])}・合計時間 {summary['total_duration_sec'] / 3600:.1f}時間")
    print(f"一覧: {dest / META_DIR / INVENTORY_FILE}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["inventory", "download", "summary"])
    p.add_argument("--dest", type=Path, required=True, help="保存先（Dropbox の同期フォルダ内を想定）")
    p.add_argument("--env-file", type=Path, default=None, help=f"{TOKEN_ENV} を読む .env（値は表示しない）")
    p.add_argument("--user", default="me", help="動画の持ち主（既定 me＝トークンの持ち主）")
    p.add_argument("--max-videos", type=int, default=None, help="inventory で一覧に入れる本数の上限（試し用）")
    p.add_argument("--limit", type=int, default=None, help="download で今回落とす本数の上限")
    p.add_argument("--max-gb", type=float, default=None, help="download で今回落とす容量の上限（GB）")
    args = p.parse_args(argv)

    args.dest.mkdir(parents=True, exist_ok=True)
    if args.command == "summary":
        s = build_summary(args.dest)
        print(
            f"全{s['videos']}本: 済み {s['done']}・未了 {s['pending']}・失敗 {s['failed']}・リンク無し {s['no_link']}"
            f"／容量 {fmt_bytes(s['done_bytes'])} / {fmt_bytes(s['total_bytes'])}"
        )
        return 0

    client = VimeoClient(load_token(args.env_file))
    if args.command == "inventory":
        cmd_inventory(args, client)
    else:
        max_bytes = int(args.max_gb * 1024**3) if args.max_gb else None
        r = run_download(client, args.dest, limit=args.limit, max_bytes=max_bytes)
        print(
            f"今回: 落とした {r['downloaded']}本（{fmt_bytes(r['bytes'])}）・済みで飛ばした {r['skipped_done']}本・"
            f"失敗 {r['failed']}本・リンク無し {r['no_link']}本"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
