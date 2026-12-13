#!/usr/bin/env python3
"""Local, caption-only video knowledge intake (Python 3.9+).

Commands: list --source NAME; captions --source NAME --limit 30;
stats; next-batch --source NAME --limit 10.
YT_KNOWLEDGE_DIR defaults to ~/.jarvis_state/yt_knowledge. sources.yaml
contains {sources: {NAME: {url: CHANNEL_URL, category: other}}}; JSON is
also valid YAML and needs no dependencies. Ordinary YAML requires PyYAML.
No cookies, media downloads, API keys, summaries or remote writes are used.
SQLite gives atomic ID upserts and maps directly to future relational tables.
Do not put configuration, titles, captions or runtime files in public git.
"""

import argparse
import contextlib
import fcntl
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


def connect(root):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(root / "yt_knowledge.db"))
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS videos (
            video_id TEXT PRIMARY KEY, title TEXT, published_date TEXT,
            duration REAL, url TEXT, view_count INTEGER, channel_name TEXT,
            members_only INTEGER, caption_status TEXT NOT NULL DEFAULT 'pending',
            caption_path TEXT, caption_kind TEXT, caption_language TEXT,
            summary TEXT, last_error TEXT, listed_at TEXT, caption_checked_at TEXT);
        CREATE TABLE IF NOT EXISTS video_sources (
            video_id TEXT REFERENCES videos(video_id), source TEXT,
            PRIMARY KEY (video_id, source));
    """)
    return db


def sources(root):
    path = root / "sources.yaml"
    if not path.exists():
        path.write_text(json.dumps({"sources": {"example": {
            "url": "https://www.youtube.com/@REPLACE_ME", "category": "other"
        }}}, indent=2) + "\n", encoding="utf-8")
        raise ValueError("Created sources.yaml example; replace its URL before running")
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except ValueError:
        try:
            import yaml
        except ImportError:
            raise ValueError("Use JSON-compatible YAML or install PyYAML")
        data = yaml.safe_load(raw)
    result = data["sources"]
    for name, item in result.items():
        if item.get("category") not in ("kamiooya", "honne", "other"):
            raise ValueError("Invalid category for source " + name)
        if not re.fullmatch(r"https://(?:www\.)?youtube\.com/(?:@[^/?#]+|channel/[A-Za-z0-9_-]+)(?:/(?:videos|streams|shorts))?/?", item["url"]):
            raise ValueError("Expected a YouTube channel URL")
    return result


def ytdlp(*args):
    executable = os.environ.get("YT_DLP_BIN", str(Path.home() / "selenium_env/venv/bin/yt-dlp"))
    proc = subprocess.run([executable, "--ignore-config", "--no-progress",
                           "--socket-timeout", "30", "--retries", "1",
                           "--extractor-retries", "1", *args],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-2500:])
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    return proc.stdout


def entries(info, channel=None):
    channel = info.get("channel") or info.get("uploader") or channel
    if info.get("entries") is not None:
        for item in info["entries"]:
            if item:
                yield from entries(item, channel)
    elif info.get("id"):
        yield dict(info, channel=channel) if channel else info


def upsert(db, source, items):
    count = 0
    with db:
        for item in items:
            vid = item["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                continue
            availability = item.get("availability")
            members = 1 if availability == "subscriber_only" else (0 if availability in ("public", "unlisted") else None)
            db.execute("""INSERT INTO videos
                (video_id,title,published_date,duration,url,view_count,channel_name,members_only,listed_at)
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                title=coalesce(excluded.title,videos.title),
                published_date=coalesce(excluded.published_date,videos.published_date),
                duration=coalesce(excluded.duration,videos.duration),
                view_count=coalesce(excluded.view_count,videos.view_count),
                channel_name=coalesce(excluded.channel_name,videos.channel_name),
                members_only=coalesce(excluded.members_only,videos.members_only),
                listed_at=excluded.listed_at""", (vid, item.get("title"), item.get("upload_date"),
                    item.get("duration"), "https://www.youtube.com/watch?v=" + vid,
                    item.get("view_count"), item.get("channel") or item.get("uploader"), members, now()))
            db.execute("INSERT OR IGNORE INTO video_sources VALUES (?,?)", (vid, source))
            count += 1
    return count


def plain_caption(raw, fmt):
    if fmt == "json3":
        data = json.loads(raw)
        chunks = ["".join(s.get("utf8", "") for s in e.get("segs", []))
                  for e in data.get("events", [])]
    else:
        chunks = []
        for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
            lines = block.splitlines()
            # Ignore VTT headers, metadata, NOTE and STYLE blocks.
            timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
            if timing is not None:
                chunks.append("\n".join(lines[timing + 1:]))
    result = []
    for chunk in chunks:
        for line in chunk.splitlines():
            line = html.unescape(re.sub(r"<[^>]*>", "", line)).strip()
            if line and (not result or result[-1] != line):
                result.append(line)
    return "\n".join(result) + ("\n" if result else "")


def select_caption(info):
    for field, kind in (("subtitles", "manual"), ("automatic_captions", "automatic")):
        tracks = info.get(field) or {}
        for language in sorted(tracks, key=lambda lang: (lang != "ja", lang)):
            # Japanese tracks include the original ASR language variant.
            if language == "ja" or language.startswith("ja-"):
                if any(t.get("ext") in ("json3", "vtt") for t in tracks[language]):
                    return kind, language
    return None


def pending(db, source, limit, for_summary=False):
    condition = "v.caption_status='available' AND v.summary IS NULL" if for_summary else "v.caption_status IN ('pending','error') AND coalesce(v.members_only,0)=0"
    return db.execute("SELECT v.* FROM videos v JOIN video_sources s USING(video_id) "
                      "WHERE s.source=? AND " + condition + " ORDER BY v.rowid LIMIT ?",
                      (source, limit)).fetchall()


def stats(db):
    result = {}
    for row in db.execute("""SELECT s.source, count(*) AS total,
        sum(v.caption_status='available') AS captions_available,
        sum(v.caption_status='none') AS captions_none,
        sum(v.caption_status IN ('pending','error')) AS unprocessed,
        sum(v.caption_status='error') AS errors,
        coalesce(sum(v.members_only=1),0) AS members_only_seen,
        sum(v.members_only IS NULL) AS membership_unknown,
        sum(v.published_date IS NULL) AS published_date_unknown
        FROM videos v JOIN video_sources s USING(video_id) GROUP BY s.source"""):
        result[row["source"]] = {k: row[k] for k in row.keys() if k != "source"}
    return result


def captions(db, root, source, limit, interval):
    rows = pending(db, source, limit)
    counts = {"attempted": 0, "available": 0, "none": 0, "error": 0}
    target = root / "captions"
    target.mkdir(exist_ok=True)
    for index, row in enumerate(rows):
        if index:
            time.sleep(interval)
        counts["attempted"] += 1
        vid = row["video_id"]
        try:
            info = json.loads(ytdlp("--skip-download", "--no-playlist", "--ignore-no-formats-error", "--dump-single-json", row["url"]))
            choice = select_caption(info)
            if not choice:
                with db:
                    db.execute("UPDATE videos SET caption_status='none',last_error=NULL,caption_checked_at=? WHERE video_id=?", (now(), vid))
                counts["none"] += 1
                continue
            kind, language = choice
            time.sleep(interval)
            with tempfile.TemporaryDirectory(dir=str(root)) as temporary:
                ytdlp("--skip-download", "--no-playlist", "--ignore-no-formats-error",
                      "--write-subs" if kind == "manual" else "--write-auto-subs",
                      "--sub-langs", "^" + re.escape(language) + "$", "--sub-format", "json3/vtt",
                      "-o", str(Path(temporary) / "caption.%(ext)s"), row["url"])
                files = sorted(Path(temporary).glob("caption.*"))
                files = [p for p in files if p.suffix in (".json3", ".vtt")]
                if not files:
                    raise RuntimeError("Advertised caption was not downloaded")
                text = plain_caption(files[0].read_text(encoding="utf-8"), files[0].suffix[1:])
                if not text.strip():
                    raise RuntimeError("Caption download contained no text")
                destination = target / (vid + ".txt")
                staging = Path(temporary) / "plain.txt"
                staging.write_text(text, encoding="utf-8")
                staging.replace(destination)
            with db:
                db.execute("""UPDATE videos SET caption_status='available',caption_path=?,
                    caption_kind=?,caption_language=?,last_error=NULL,caption_checked_at=?
                    WHERE video_id=?""", ("captions/" + vid + ".txt", kind, language, now(), vid))
            counts["available"] += 1
        except (RuntimeError, subprocess.TimeoutExpired, ValueError, OSError) as exc:
            message = str(exc)
            with db:
                db.execute("UPDATE videos SET caption_status='error',last_error=?,caption_checked_at=? WHERE video_id=?", (message, now(), vid))
            counts["error"] += 1
            print("Caption error for " + vid + "; details saved locally", file=sys.stderr)
            if "429" in message or "Too Many Requests" in message:
                counts["stopped_rate_limit"] = True
                break
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "captions", "next-batch", "stats"):
        p = sub.add_parser(command)
        if command != "stats":
            p.add_argument("--source", required=True)
        if command in ("captions", "next-batch"):
            p.add_argument("--limit", type=int, default=30)
        if command == "captions":
            p.add_argument("--interval", type=float, default=4)
    args = parser.parse_args()
    if getattr(args, "limit", 0) < 0:
        parser.error("limit must be nonnegative")
    if getattr(args, "interval", 3) < 3:
        parser.error("interval must be at least 3 seconds")
    root = Path(os.environ.get("YT_KNOWLEDGE_DIR", str(Path.home() / ".jarvis_state/yt_knowledge"))).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    # A single writer prevents parallel runs from processing the same batch.
    with (root / ".lock").open("a") as lock:
        if args.command in ("list", "captions"):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with contextlib.closing(connect(root)) as db:
            if args.command == "stats":
                result = stats(db)
            else:
                config = sources(root)
                if args.source not in config:
                    raise ValueError("Unknown source")
                if args.command == "list":
                    info = json.loads(ytdlp("--flat-playlist", "--skip-download", "--dump-single-json", config[args.source]["url"]))
                    result = {"listed": upsert(db, args.source, entries(info)), "stats": stats(db)}
                elif args.command == "captions":
                    result = captions(db, root, args.source, args.limit, args.interval)
                else:
                    result = [dict(row) for row in pending(db, args.source, args.limit, True)]
            print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
