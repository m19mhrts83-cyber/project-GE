#!/usr/bin/env python3
"""Make Cursor/Finder notes visible to Google Drive Sync (OGD / iPhone).

OGD uses drive.file scope: it can only see files the plugin created.
Files written via Finder or Cursor into Google Drive Desktop are in the
same folder but invisible to OGD, so iPhone Pull skips them.

This script uploads local Documents copies *through the OGD token* with
properties.vault + properties.path, then updates data.json maps.
Never prints tokens.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import requests

VAULT_NAME = "500_Obsidian_r1"
VAULT = Path.home() / "Documents/500_Obsidian_r1"
DATA_JSON = VAULT / ".obsidian/plugins/google-drive-sync/data.json"
ACCESS_URL = "https://ogd.richardxiong.com/api/access"
DRIVE = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"

# Known OGD-visible parents (plugin-created folders)
PARENTS = {
    "03_Literature Note(まとめノート)": "1dlmEL2neWf9sYGj8aMT8v5HiHP-NbSBl",
    "03_Literature Note(まとめノート)/家族,Yearly": "1JyxCNDj0gUZbnL0HKIVC4MxdU8XxAvB-",
    "02_Clippings/D_Knowledge_Method/RAIMO講座": "1-nmBssX3SJvDihMwJOnIYG5_gafFFdzk",
    "01_Journaling/Obsidianなどの知識管理": "1GfWVtloAxqEnhcU4GlpPc2HrSy9ZVQvr",
}

WANT_PATHS = [
    "03_Literature Note(まとめノート)/家族,Yearly/家族お出かけ_20260813_ホワイトウェイブ21.md",
    "03_Literature Note(まとめノート)/家族,Yearly/家族お出かけ_20260814_名古屋市美術館_HARBS.md",
    "03_Literature Note(まとめノート)/家計・ライフプラン/ETC割引確認_Phase1サマリー.md",
    "03_Literature Note(まとめノート)/家計・ライフプラン/ETC割引確認_実施計画.md",
    "03_Literature Note(まとめノート)/家計・ライフプラン/OraMemoRing_Watch外し睡眠運用.md",
    "03_Literature Note(まとめノート)/家計・ライフプラン/キッチン保護シート_切り貼り計画_20260813.md",
    "03_Literature Note(まとめノート)/家計・ライフプラン/給与振込4口座_Oliveメイン化_サマリー.md",
    "03_Literature Note(まとめノート)/仕事術・AI連携/Jarvis_Cursor_Cloud_GrokBot_使い分け.md",
    "03_Literature Note(まとめノート)/仕事術・AI連携/アプリとJarvisの仕事分け_20260830.md",
    "03_Literature Note(まとめノート)/仕事術・AI連携/★Journal_統合ログ_Geminiコーチング用.md",
    "03_Literature Note(まとめノート)/仕事術・AI連携/ジャーナルまとめの進め方.md",
    "03_Literature Note(まとめノート)/仕事術・AI連携/2026年2月-3月_ジャーナル1ヶ月まとめ.md",
    "03_Literature Note(まとめノート)/所有物件・賃貸経営/所有3棟_修繕履歴短表_20260904.md",
    "03_Literature Note(まとめノート)/融資/Grok融資_三タメ契約_銀行注意_2026-09-06.md",
    "03_Literature Note(まとめノート)/融資/Grok融資_補完レーン_アキカツ公庫BF_auじぶん_LF_2026-09-05.md",
    "03_Literature Note(まとめノート)/融資/Grok融資_戸建レーンと公庫運転_2026-08-27.md",
    "03_Literature Note(まとめノート)/研修,Yearly/大阪ワクワクMG_20260815-16.md",
    "02_Clippings/D_Knowledge_Method/RAIMO講座/AIリスキリング講座を聞いて.md",
    "01_Journaling/☆Real_Estate_Pick/00_このフォルダ.md",
    "01_Journaling/☆Real_Estate_Pick/2026-08-28_名古屋市名東区_牧の里2丁目_S3.md",
    "01_Journaling/☆Real_Estate_Pick/2026-09-02_豊川市_御油町向山2棟_S3.md",
    "01_Journaling/☆Real_Estate_Pick/2026-09-03_豊川市_御油町向山2棟_S3.md",
    "01_Journaling/☆Real_Estate_Pick/2026-09-03_豊川市_伊奈町南山新田_S3.md",
    "01_Journaling/☆Karate/00_このフォルダ.md",
    "01_Journaling/☆Karate/和道流/和道流_ピンアン二段の半身と緩急_20260405.md",
    "01_Journaling/☆Karate/和道流/和道流_ピンアン四段五段とクーシャンクー_20260215.md",
    "01_Journaling/☆Karate/和道流/和道流_逆腰と股関節回旋_20260906.md",
    "01_Journaling/☆Karate/骨と筋肉/肩甲骨と前鋸筋_突きのリーチ_20260906.md",
    "01_Journaling/☆Karate/骨と筋肉/ワンツーの足運びと全身連動_20260329.md",
    "01_Journaling/☆Karate/骨と筋肉/間合いの三原則とフットワーク_20260222.md",
    "01_Journaling/☆Karate/骨と筋肉/蹴りの速度_抱え込みと引き戻し_20260419.md",
    "01_Journaling/☆Karate/骨と筋肉/組手での打点コントロールと飛び込み_20260531.md",
    "01_Journaling/☆Karate/動画ストック_YouTube.md",
]


def access_token(refresh_token: str) -> str:
    r = requests.post(ACCESS_URL, json={"refresh_token": refresh_token}, timeout=30)
    r.raise_for_status()
    token = r.json().get("access_token")
    if not token:
        raise SystemExit("no access_token from OGD")
    return token


def encode_path_properties(path: str) -> dict[str, str]:
    """OGD plugin compatible path splitter (100 byte chunks in UTF-8)."""
    parts = {}
    current = ""
    idx = 1
    for char in path:
        if len((current + char).encode("utf-8")) > 100:
            key = "path" if idx == 1 else f"path{idx}"
            parts[key] = current
            current = ""
            idx += 1
        current += char
    key = "path" if idx == 1 else f"path{idx}"
    parts[key] = current
    return parts


def decode_path_properties(props: dict[str, str]) -> str:
    res = props.get("path") or ""
    idx = 2
    while f"path{idx}" in props:
        res += props[f"path{idx}"]
        idx += 1
    return res


def ogd_get(session: requests.Session, file_id: str) -> dict | None:
    r = session.get(
        f"{DRIVE}/{file_id}",
        params={"fields": "id,name,properties,parents"},
        timeout=30,
    )
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def find_by_path(session: requests.Session, path: str) -> dict | None:
    path_props = encode_path_properties(path)
    first_chunk = path_props["path"].replace("'", "\\'")
    r = session.get(
        DRIVE,
        params={
            "q": f"trashed=false and properties has {{ key='vault' and value='{VAULT_NAME}' }} and properties has {{ key='path' and value='{first_chunk}' }}",
            "fields": "files(id,name,properties,md5Checksum)",
        },
        timeout=30,
    )
    r.raise_for_status()
    files = r.json().get("files") or []
    for f in files:
        props = f.get("properties") or {}
        if decode_path_properties(props) == path:
            return f
    return None


def create_folder(session: requests.Session, name: str, parent_id: str, path: str) -> str:
    props = {"vault": VAULT_NAME, **encode_path_properties(path)}
    r = session.post(
        DRIVE,
        json={
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
            "properties": props,
        },
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["id"]


def ensure_parent(session: requests.Session, parent_path: str) -> str:
    if parent_path in PARENTS:
        fid = PARENTS[parent_path]
        if ogd_get(session, fid):
            return fid
    existing = find_by_path(session, parent_path)
    if existing:
        PARENTS[parent_path] = existing["id"]
        return existing["id"]
    # create under grandparent
    name = Path(parent_path).name
    gp = str(Path(parent_path).parent)
    gp_id = ensure_parent(session, gp) if gp != "." else None
    if not gp_id:
        raise SystemExit(f"cannot create folder, missing parent: {parent_path}")
    print(f"mkdir  {parent_path}")
    new_id = create_folder(session, name, gp_id, parent_path)
    PARENTS[parent_path] = new_id
    return new_id


def upload_file(session: requests.Session, local: Path, parent_id: str, vault_path: str) -> str:
    props = {"vault": VAULT_NAME, **encode_path_properties(vault_path)}
    meta = {
        "name": local.name,
        "mimeType": "text/markdown",
        "parents": [parent_id],
        "properties": props,
    }
    boundary = "=======ogd_jarvis======="
    body = (
        f"--{boundary}\r\n"
        "Content-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(meta, ensure_ascii=False)}\r\n"
        f"--{boundary}\r\n"
        "Content-Type: text/markdown\r\n\r\n"
    ).encode("utf-8") + local.read_bytes() + f"\r\n--{boundary}--".encode("ascii")
    r = session.post(
        UPLOAD,
        params={"uploadType": "multipart", "fields": "id,name,properties"},
        headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        data=body,
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["id"]


def update_file(session: requests.Session, file_id: str, local: Path, vault_path: str) -> str:
    props = {"vault": VAULT_NAME, **encode_path_properties(vault_path)}
    meta = {
        "name": local.name,
        "mimeType": "text/markdown",
        "properties": props,
    }
    boundary = "=======ogd_jarvis======="
    body = (
        f"--{boundary}\r\n"
        "Content-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(meta, ensure_ascii=False)}\r\n"
        f"--{boundary}\r\n"
        "Content-Type: text/markdown\r\n\r\n"
    ).encode("utf-8") + local.read_bytes() + f"\r\n--{boundary}--".encode("ascii")
    r = session.patch(
        f"{UPLOAD}/{file_id}",
        params={"uploadType": "multipart", "fields": "id,name,properties"},
        headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        data=body,
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["id"]


def _local_md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--create-only", action="store_true",
                        help="never overwrite a different Drive copy (prints 'conflict' and exits 3)")
    parser.add_argument(
        "paths",
        nargs="*",
        help="Vault-relative paths to upload. If omitted, uses the built-in WANT_PATHS list.",
    )
    args = parser.parse_args()
    want = list(args.paths) if args.paths else list(WANT_PATHS)

    raw = json.loads(DATA_JSON.read_text())
    refresh = raw.get("refreshToken") or ""
    if not refresh:
        print("missing refreshToken in data.json", file=sys.stderr)
        return 1

    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {access_token(refresh)}"

    created: dict[str, str] = {}
    updated: dict[str, str] = {}
    already = 0
    conflicts = 0
    missing_local = []

    for path in want:
        local = VAULT / path
        if not local.is_file():
            missing_local.append(path)
            continue
        hit = find_by_path(session, path)
        if hit:
            drive_md5 = (hit.get("md5Checksum") or "").lower()
            if drive_md5 and drive_md5 == _local_md5(local):
                print(f"ok      {path}")
                already += 1
                continue
            if args.create_only:
                print(f"conflict {path}")
                conflicts += 1
                continue
            print(f"{'would-up' if args.dry_run else 'update '} {path}")
            if args.dry_run:
                updated[path] = hit["id"]
                continue
            update_file(session, hit["id"], local, path)
            updated[path] = hit["id"]
            continue
        parent_path = str(Path(path).parent)
        print(f"{'would-up' if args.dry_run else 'upload '} {path}")
        if args.dry_run:
            continue
        parent_id = ensure_parent(session, parent_path)
        new_id = upload_file(session, local, parent_id, path)
        created[path] = new_id

    if not args.dry_run and (created or updated):
        mapping = raw.setdefault("driveIdToPath", {})
        ops = raw.setdefault("operations", {})
        for path, fid in {**created, **updated}.items():
            mapping[fid] = path
            if ops.get(path) in ("create", "modify"):
                del ops[path]
        if ops.get("03_Literature Note(まとめノート)/研修,Yearly") == "create":
            del ops["03_Literature Note(まとめノート)/研修,Yearly"]
        DATA_JSON.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n")

    print(
        f"uploaded={len(created)} updated={len(updated)} "
        f"already_ok={already} missing_local={len(missing_local)}"
    )
    for m in missing_local:
        print(f"missing {m}")
    if missing_local:
        return 2
    return 3 if conflicts else 0


if __name__ == "__main__":
    raise SystemExit(main())
