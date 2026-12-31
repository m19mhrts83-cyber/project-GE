#!/usr/bin/env python3
"""日付ノートを ★Journal/YYYY-MM/ へ寄せる道具（アイテム837）。本文は表示しない・AI は呼ばない。

何をする: Vault の一番上と ★Journal 直下にある日付ノートを、月フォルダへ移す。
  1件ごとに: Drive の古い方と Mac の中身が同じか確かめる → 新しい場所へ上げる → 中身（md5）を照合 →
  Mac で移す（行き先があれば止まる。上書きしない）→ Drive の古い方を完全に消す → 消えたか確かめる。
  古い方を Drive に残すと ogd_pull が元の場所に作り直し、ゴミ箱に入れただけでは iPhone に残るため、完全に消す。
  途中で合わない物が1件でもあれば、そこで止まる（残りは触らない）。もう一度流すと続きから進む。
名前: 2026-10-9.md は 2026-10-09.md に直す。行き先に別のノートがある日は YYYY-MM-DD_2.md（_3, _4 …）で並べる。
日付の無いメモ・日次レビュー/・空手・物件メモは対象外。

使い方（順に）:
  backup  --dir DIR               Vault 全体の控えを作り、件数とハッシュを照合する（.obsidian の鍵も入るので非公開の場所へ）
  plan    --manifest FILE         移動表（前・後・sha256・md5）を書く。Vault も Drive も変えない
  check   --manifest FILE         Drive の古い方が1つだけで中身が Mac と同じか見る（読むだけ）
  apply   --manifest FILE [--limit N]   移す。Obsidian が開いていたら止まる
  verify  --manifest FILE         移した後の場所・ハッシュ・Drive・残りの件数を照合する（読むだけ）
  undo    --manifest FILE         同じ手順で元の場所へ戻す
  count                           月フォルダの外にある日付ノートの件数だけ出す（週次の点検と同じ数え方）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VAULT = Path.home() / "Documents/500_Obsidian_r1"
JOURNAL = "01_Journaling/★Journal"
OGD_DATA = ".obsidian/plugins/google-drive-sync/data.json"
DAY = re.compile(r"^(20\d\d)-(\d{1,2})-(\d{1,2})(?:_\d)?\.md$")


class MoveError(RuntimeError):
    pass


def stray_notes(vault: Path) -> list[str]:
    """月フォルダの外（Vault の一番上・★Journal 直下）にある日付ノート。Vault からの相対パス。"""
    out = []
    for rel in ("", JOURNAL):
        folder = vault / rel if rel else vault
        if folder.is_dir():
            out += [p.relative_to(vault).as_posix() for p in folder.iterdir() if p.is_file() and DAY.match(p.name)]
    return sorted(out)


def digest(path: Path, kind: str) -> str:
    return hashlib.new(kind, path.read_bytes()).hexdigest()


def plan(vault: Path) -> list[dict]:
    rows, taken = [], set()
    for src in stray_notes(vault):
        y, m, d = DAY.match(Path(src).name).groups()
        day = f"{y}-{int(m):02d}-{int(d):02d}"
        for n in range(1, 10):
            dst = f"{JOURNAL}/{day[:7]}/{day}{'' if n == 1 else f'_{n}'}.md"
            if dst not in taken and not os.path.lexists(vault / dst):
                break
        else:
            raise MoveError(f"同じ日のノートが多すぎる: {day}")
        taken.add(dst)
        rows.append({"src": src, "dst": dst, "sha256": digest(vault / src, "sha256"),
                     "md5": digest(vault / src, "md5"), "size": (vault / src).stat().st_size, "state": "planned"})
    return rows


def write_json(path: Path, value: object) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def update_map(vault: Path, *, add: dict[str, str] | None = None, drop: str | None = None) -> None:
    """OGD の対応表を直す。受付の worker も書くので、毎回読み直してすぐ置き換える。"""
    path = vault / OGD_DATA
    raw = json.loads(path.read_text(encoding="utf-8"))
    table = raw.setdefault("driveIdToPath", {})
    table.update(add or {})
    if drop:
        table.pop(drop, None)
    write_json(path, raw)


class Drive:
    """OGD の鍵で見える Drive。鍵は表示しない。"""

    def __init__(self, vault: Path):
        import jarvis_obsidian_ogd_retag as ogd
        import requests

        self.ogd = ogd
        refresh = json.loads((vault / OGD_DATA).read_text(encoding="utf-8")).get("refreshToken") or ""
        if not refresh:
            raise MoveError("OGD の鍵が data.json に無い")
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {ogd.access_token(refresh)}"

    def find(self, path: str) -> list[dict]:
        """そのパスの印が付いたファイル全部（id と md5）。"""
        first = self.ogd.encode_path_properties(path)["path"].replace("'", "\\'")
        q = (f"trashed=false and properties has {{ key='vault' and value='{self.ogd.VAULT_NAME}' }}"
             f" and properties has {{ key='path' and value='{first}' }}")
        r = self.s.get(self.ogd.DRIVE, params={"q": q, "fields": "files(id,properties,md5Checksum)", "pageSize": 100},
                       timeout=30)
        r.raise_for_status()
        return [{"id": f["id"], "md5": (f.get("md5Checksum") or "").lower()} for f in r.json().get("files") or []
                if self.ogd.decode_path_properties(f.get("properties") or {}) == path]

    def upload(self, local: Path, path: str) -> str:
        parent = self.ogd.ensure_parent(self.s, str(Path(path).parent)) if "/" in path else self.root()
        return self.ogd.upload_file(self.s, local, parent, path)

    def root(self) -> str:
        return json.loads((VAULT / OGD_DATA).read_text(encoding="utf-8"))["rootFolderId"]

    def md5(self, file_id: str) -> str | None:
        """id で直接見る（検索は反映が遅れることがある）。無ければ None。"""
        r = self.s.get(f"{self.ogd.DRIVE}/{file_id}", params={"fields": "md5Checksum"}, timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return (r.json().get("md5Checksum") or "").lower()

    def delete(self, file_id: str) -> None:
        r = self.s.delete(f"{self.ogd.DRIVE}/{file_id}", timeout=30)
        if r.status_code != 404:
            r.raise_for_status()


def one(drive, path: str) -> dict | None:
    hits = drive.find(path)
    if len(hits) > 1:
        raise MoveError(f"Drive に同じパスが {len(hits)} 件ある: {path}")
    return hits[0] if hits else None


def move_one(vault: Path, drive, row: dict, src: str, dst: str) -> None:
    """src → dst。どの段で止まっても、もう一度呼べば続きから進む。"""
    a, b = vault / src, vault / dst
    here = a if a.is_file() else b
    if a.is_symlink() or b.is_symlink() or not here.is_file() or digest(here, "sha256") != row["sha256"]:
        raise MoveError(f"Mac の中身が移動表と違う: {src}")
    if a.is_file() and os.path.lexists(b) and not os.path.samefile(a, b):
        raise MoveError(f"行き先に別のノートがある: {dst}")
    old, new = one(drive, src), one(drive, dst)
    if old and old["md5"] != row["md5"]:
        raise MoveError(f"Drive の古い方が Mac と違う: {src}")
    if new and new["md5"] != row["md5"]:
        raise MoveError(f"Drive の行き先に別の中身がある: {dst}")
    if not old and not new:
        raise MoveError(f"Drive に元のノートが無い: {src}")
    if not new:
        new = {"id": drive.upload(here, dst)}
        if drive.md5(new["id"]) != row["md5"]:
            raise MoveError(f"上げた物の照合が合わない: {dst}")
    update_map(vault, add={new["id"]: dst})
    if a.is_file():
        b.parent.mkdir(parents=True, exist_ok=True)
        if not b.exists():
            os.link(a, b)  # 行き先があれば失敗する（上書きしない）・更新日時も変わらない
        if digest(b, "sha256") != row["sha256"]:
            raise MoveError(f"移した物の照合が合わない: {dst}")
        a.unlink()
    if old:
        drive.delete(old["id"])
        if drive.md5(old["id"]) is not None:
            raise MoveError(f"Drive の古い方が消えていない: {src}")
        update_map(vault, drop=old["id"])


def obsidian_running() -> bool:
    return subprocess.run(["pgrep", "-x", "Obsidian"], capture_output=True, check=False).returncode == 0


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): digest(p, "sha256") for p in root.rglob("*")
            if p.is_file() and not p.is_symlink()}


def verify(vault: Path, drive, rows: list[dict]) -> dict:
    moved = [r for r in rows if r["state"] == "moved"]

    def good(r: dict) -> bool:
        dst = vault / r["dst"]
        return (dst.is_file() and digest(dst, "sha256") == r["sha256"] and not (vault / r["src"]).exists()
                and [n["md5"] for n in drive.find(r["dst"])] == [r["md5"]] and not drive.find(r["src"]))

    with ThreadPoolExecutor(4) as pool:  # 読むだけなので同時に見る
        results = list(pool.map(good, moved))
    return {"moved": sum(results), "planned": len(rows) - len(moved),
            "bad": [r["dst"] for r, ok in zip(moved, results) if not ok], "stray": len(stray_notes(vault))}


def ready(vault: Path, drive, r: dict) -> bool:
    """Drive の古い方が1つだけで Mac と同じ中身・行き先は空き。"""
    return ([f["md5"] for f in drive.find(r["src"])] == [r["md5"]] and not drive.find(r["dst"])
            and digest(vault / r["src"], "sha256") == r["sha256"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["backup", "plan", "check", "apply", "verify", "undo", "count"])
    ap.add_argument("--dir", type=Path)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    if args.command == "count":
        print(len(stray_notes(VAULT)))
        return 0
    if args.command == "backup":
        if not args.dir or args.dir.exists():
            ap.error("--dir に、まだ無いフォルダを指定する")
        args.dir.parent.mkdir(parents=True, exist_ok=True)
        os.umask(0o077)
        shutil.copytree(VAULT, args.dir, symlinks=True)
        args.dir.chmod(0o700)
        a, b = tree(VAULT), tree(args.dir)
        print(f"files={len(b)} same={a == b}")
        return 0 if a == b else 1
    if not args.manifest:
        ap.error("--manifest が要る")
    if args.command == "plan":
        if args.manifest.exists():
            ap.error("移動表がもうある（上書きしない）")
        rows = plan(VAULT)
        write_json(args.manifest, rows)
        print(f"planned={len(rows)} renamed={sum(Path(r['src']).name != Path(r['dst']).name for r in rows)}")
        return 0
    rows = json.loads(args.manifest.read_text(encoding="utf-8"))
    try:
        drive = Drive(VAULT)
        if args.command == "check":
            todo = [r for r in rows if r["state"] != "moved"]
            with ThreadPoolExecutor(4) as pool:
                bad = [r["src"] for r, ok in zip(todo, pool.map(lambda r: ready(VAULT, drive, r), todo)) if not ok]
            print("\n".join([*(f"NG {b}" for b in bad), f"checked={len(todo)} bad={len(bad)}"]))
            return 1 if bad else 0
        if args.command == "verify":
            result = verify(VAULT, drive, rows)
            print(json.dumps(result, ensure_ascii=False))
            return 1 if result["bad"] else 0
        if obsidian_running():
            raise MoveError("Obsidian が開いている。閉じてから")
        want, done = ("planned", "moved") if args.command == "apply" else ("moved", "planned")
        todo = [r for r in rows if r["state"] == want]
        for r in todo[:args.limit or None]:
            src, dst = (r["src"], r["dst"]) if args.command == "apply" else (r["dst"], r["src"])
            move_one(VAULT, drive, r, src, dst)
            r["state"] = done
            write_json(args.manifest, rows)
            print(f"ok {src} -> {dst}")
    except (MoveError, OSError) as exc:  # requests の例外も OSError
        print(f"止めた: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
