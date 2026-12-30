"""動画の要約ストックを Supabase へ写す（手元の SQLite が正本・AI は呼ばない）。

入れる先はチャンネルごと。sources.yaml の各チャンネルに次の2つを書く。
  store: kamiooya（神大家の AI ナビと同じプロジェクト）か personal（jarvis-dashboard）。無ければどこにも送らない
  ai_navi: AI ナビに紐付けてよいか（省くと false）。表に印を写すだけで、今これを読む処理は無い
どちらのプロジェクトも同じ migration `20261227_yt_knowledge.sql`（yt_videos・yt_captions）。
変わった動画だけを video_id で上書きする。消しはしない。鍵・題名・本文は出力しない。
環境変数 YT_KNOWLEDGE_PUSH=off で送信を止める。
"""
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from watch_ask_lib import load_private_env

# 神大家側の鍵は、取り込みスクリプトと同じ .env にある
KAMIOOYA_ENV = (Path.home() / "git-repos/215_kamiooya/C1_cursor/1c_神・大家さん倶楽部_AI推進"
                / "神・大家さん倶楽部情報Q&Aチャットボット/scripts/.env")
VIDEO_BATCH = 200
CAPTION_BATCH_CHARS = 400000
PAGE = 1000


STORES = {
    "kamiooya": ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"),
    "personal": ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY"),
}


class RemoteError(RuntimeError):
    pass


class Remote:
    def __init__(self, name, url, key, opener=None):
        self.name, self.url, self.key = name, url.rstrip("/"), key
        self.opener = opener or urllib.request.urlopen

    @classmethod
    def for_store(cls, name):
        # os.environ は書き換えない（SUPABASE_URL は他のスクリプトと同じ名前のため）
        settings = {}
        if name == "kamiooya":
            load_private_env(KAMIOOYA_ENV, settings)
        load_private_env(env=settings)
        settings = {**settings, **{k: v for k, v in os.environ.items() if v}}
        url_name, key_name = STORES[name]
        url, key = settings.get(url_name, "").strip(), settings.get(key_name, "").strip()
        if not url or not key:
            raise RemoteError("connection settings missing for " + name)
        return cls(name, url, key)

    def request(self, method, path, body=None, timeout=30):
        headers = {"apikey": self.key, "Authorization": "Bearer " + self.key,
                   "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"}
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url + "/rest/v1/" + path, data=data, headers=headers, method=method)
        try:
            with self.opener(req, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise RemoteError("HTTP " + str(exc.code)) from None
        except OSError as exc:
            raise RemoteError(type(exc).__name__) from None
        return json.loads(raw) if raw else None

    def upsert(self, table, rows, timeout=30):
        self.request("POST", table + "?on_conflict=video_id", rows, timeout)

    def fetch_all(self, table, columns):
        rows, last = [], ""
        while True:
            page = self.request("GET", "{}?select={}&order=video_id&limit={}{}".format(
                table, columns, PAGE, "&video_id=gt." + last if last else ""))
            rows.extend(page)
            if len(page) < PAGE:
                return rows
            last = page[-1]["video_id"]


def video_payload(row, sources, ai_navi=False):
    meta = json.loads(row["summary_meta"] or "{}")
    date = row["published_date"] or ""
    payload = {
        "video_id": row["video_id"], "sources": sorted(sources), "title": row["title"], "url": row["url"],
        "channel_name": row["channel_name"], "duration_sec": row["duration"],
        "published_date": "-".join((date[:4], date[4:6], date[6:8])) if len(date) == 8 and date.isdigit() else None,
        "members_only": None if row["members_only"] is None else bool(row["members_only"]),
        "caption_status": row["caption_status"], "caption_kind": row["caption_kind"],
        "caption_language": row["caption_language"], "summary": row["summary"],
        "tags": meta.get("tags", []), "key_numbers": meta.get("key_numbers", []),
        "ai_navi": ai_navi, "summary_model": meta.get("model"), "summary_saved_at": meta.get("saved_at"),
    }
    payload["row_hash"] = hashlib.md5(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return payload


def caption_payload(row):
    body = row["caption_text"]
    # DB 側の check 制約（md5(body)・char_length(body)）と同じ計算。欠けた本文は入らない。
    return {"video_id": row["video_id"], "body": body, "char_count": len(body),
            "content_hash": hashlib.md5(body.encode("utf-8")).hexdigest()}


def stores_in(channels):
    return sorted({item["store"] for item in channels.values() if item.get("store")})


def local_payloads(db, channels, store):
    """この入れ先に向けたチャンネルの動画だけ。印は、該当する全チャンネルが true の時だけ true。"""
    membership = {}
    for video_id, source in db.execute("SELECT video_id,source FROM video_sources"):
        if channels.get(source, {}).get("store") == store:
            membership.setdefault(video_id, []).append(source)
    videos, captions = [], []
    for row in db.execute("SELECT * FROM videos ORDER BY video_id"):
        names = membership.get(row["video_id"])
        if not names:
            continue
        videos.append(video_payload(row, names, all(channels[n].get("ai_navi", False) for n in names)))
        if row["caption_text"]:
            captions.append(caption_payload(row))
    return videos, captions


def note_payloads(db, videos):
    """送る動画に付いた AI の注釈（表 yt_ai_notes・migration 20261231_yt_ai_notes.sql）。"""
    wanted, rows = {v["video_id"] for v in videos}, []
    for row in db.execute("""SELECT n.*,v.summary_basis,v.channel_id,v.metadata_at FROM yt_ai_notes n
            JOIN videos v USING(video_id) ORDER BY n.video_id"""):
        if row["video_id"] not in wanted:
            continue
        payload = {k: row[k] for k in ("video_id", "domain", "kind", "summary_basis", "channel_id", "verification",
                                       "verification_note", "review_on", "saved_at")}
        payload["collected_at"] = row["metadata_at"]
        payload.update({k: json.loads(row[k]) for k in ("evidence", "products", "steps", "rights")})
        payload["row_hash"] = hashlib.md5(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        rows.append(payload)
    return rows


def tables(db, channels, store):
    """(種類, 表, 行, ハッシュの列, 束の上限)。yt_videos を参照する表は後。AI の注釈は最後で、無ければ表に触れない。"""
    videos, captions = local_payloads(db, channels, store)
    notes = note_payloads(db, videos)
    result = [("videos", "yt_videos", videos, "row_hash", (VIDEO_BATCH, None)),
              ("captions", "yt_captions", captions, "content_hash", (VIDEO_BATCH, CAPTION_BATCH_CHARS))]
    if notes:
        result.append(("ai_notes", "yt_ai_notes", notes, "row_hash", (VIDEO_BATCH, None)))
    return result


def batches(rows, max_rows, max_chars=None):
    batch, size = [], 0
    for row in rows:
        chars = len(row.get("body", ""))
        if batch and (len(batch) >= max_rows or (max_chars and size + chars > max_chars)):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += chars
    if batch:
        yield batch


def push(db, remote, channels, deadline=None, full=False):
    """変わった分だけ送る。送れた束ごとに控えるので、途中で止まっても次の回に続きから送る。"""
    db.execute("""CREATE TABLE IF NOT EXISTS remote_state (remote TEXT, kind TEXT, video_id TEXT, hash TEXT,
        PRIMARY KEY (remote, kind, video_id))""")
    db.commit()
    result = {"remote": remote.name}
    for kind, table, rows, column, limits in tables(db, channels, remote.name):
        known = {} if full else dict(db.execute(
            "SELECT video_id,hash FROM remote_state WHERE remote=? AND kind=?", (remote.name, kind)))
        changed = [r for r in rows if known.get(r["video_id"]) != r[column]]
        result[kind + "_changed"], result[kind + "_pushed"] = len(changed), 0
        for batch in batches(changed, *limits):
            left = 60 if deadline is None else deadline - time.monotonic()
            if left < 2:
                result["stopped_time_budget"] = True
                return result
            remote.upsert(table, batch, timeout=min(60, left))
            with db:
                db.executemany("INSERT OR REPLACE INTO remote_state VALUES (?,?,?,?)",
                               [(remote.name, kind, r["video_id"], r[column]) for r in batch])
            result[kind + "_pushed"] += len(batch)
    return result


def verify(db, remote, channels):
    """件数とハッシュを手元と照合する（読むだけ）。"""
    result = {"remote": remote.name, "ok": True}
    for kind, table, rows, column, _ in tables(db, channels, remote.name):
        local = {r["video_id"]: r[column] for r in rows}
        there = {r["video_id"]: r[column] for r in remote.fetch_all(table, "video_id," + column)}
        item = {"local": len(local), "remote": len(there),
                "missing": len(local.keys() - there.keys()), "extra": len(there.keys() - local.keys()),
                "different": sum(local[k] != there[k] for k in local.keys() & there.keys())}
        result[kind] = item
        result["ok"] = result["ok"] and not (item["missing"] or item["extra"] or item["different"])
    return result


def push_safely(db, channels, seconds=25):
    """毎時の回の後に呼ぶ。失敗しても要約の回を止めず、入れ先ごとに理由だけ返す。"""
    if os.environ.get("YT_KNOWLEDGE_PUSH") == "off":
        return {"skipped": "disabled"}
    deadline, result = time.monotonic() + seconds, {}
    for store in stores_in(channels):
        try:
            result[store] = push(db, Remote.for_store(store), channels, deadline=deadline)
        except (RemoteError, ValueError, OSError) as exc:
            result[store] = {"error": type(exc).__name__ + ": " + str(exc)[:200]}
    return result or {"skipped": "no_store_configured"}
