#!/usr/bin/env python3
"""Local, caption-only video knowledge intake (Python 3.9+).

Commands: list --source NAME; captions --source NAME --limit 30;
stats; next-batch --source NAME --limit 10.
YT_KNOWLEDGE_DIR defaults to ~/.jarvis_state/yt_knowledge. sources.yaml
contains {sources: {NAME: {url: CHANNEL_URL, category: other,
store: kamiooya|personal, ai_navi: false}}} (store: where push sends it); JSON is
also valid YAML and needs no dependencies. Ordinary YAML requires PyYAML.
Additional commands: precheck [--limit 5], save-summary --video-id ID --file JSON,
search WORD... [--source NAME] [--json], export-md [--source NAME].
backfill-dates [--limit 20] fills missing published_date from video metadata
(manual only, never run by precheck). timed-caption --video-id ID prints the
caption with [mm:ss] marks (only for captions fetched since times are kept).
save-summary refuses to replace an existing summary without --replace.
A source with "captions": false never gets captions fetched or stored and is
skipped by precheck. Register its videos one by one with add-video --source NAME
--video-id ID (metadata only; the printed description is not stored), then
save-summary with summary_basis description_chapters (times must be chapter
starts) or title_description (no times) and optional ai_notes.
To read the caption of such a video once without keeping it: transient-caption
--video-id ID --dir DIR writes DIR/ID.timed.txt outside the box, then save-summary
with summary_basis captions_transient and --transient-caption FILE checks the
times against it, refuses long copied passages and deletes the file.
precheck exits 0 only for an eligible weekly spare-usage window with work;
its local precheck-state.json explains closed windows. It never invokes AI.
YT_KNOWLEDGE_CLAUDE_MAX_USED / YT_KNOWLEDGE_CODEX_MAX_USED default to 95 / 90.
The hourly precheck also lists every source once a day (JST) and, after the
precheck, pushes changed rows to Supabase (push [--full] / push --verify).
Sources without a store are never pushed. YT_KNOWLEDGE_PUSH=off disables it.
No cookies or media downloads are used, and no AI API is called.
SQLite gives atomic ID upserts and maps directly to future relational tables.
Do not put configuration, titles, captions or runtime files in public git.
"""

import argparse
import contextlib
import fcntl
import html
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spare_window  # noqa: E402
import yt_knowledge_remote as remote_store  # noqa: E402

LOCK_WAIT_SECONDS = 120
CAPTIONS_NOT_STORED = "not_stored"
# What a summary was made from. Only "captions" needs a stored caption.
BASES = {"captions": "字幕", "captions_transient": "字幕（読んだ後に消し、残していない）",
         "description_chapters": "題・概要欄・目次（字幕は未確認）",
         "title_description": "題・概要欄だけ（字幕は未確認・時刻なし）"}
CAPTION_READ = ("captions", "captions_transient")
COPY_LIMIT = 40  # characters in a row that may match a caption that is not kept
REVIEW_DAYS = {"news": 7, "knowhow": 90}
VERIFICATIONS = ("unverified", "trial", "adopted", "obsolete")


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
        CREATE TABLE IF NOT EXISTS source_state (
            source TEXT PRIMARY KEY, listed_on TEXT, last_error TEXT);
        CREATE TABLE IF NOT EXISTS yt_ai_notes (
            video_id TEXT PRIMARY KEY REFERENCES videos(video_id), domain TEXT NOT NULL,
            kind TEXT NOT NULL, evidence TEXT NOT NULL, products TEXT NOT NULL, steps TEXT NOT NULL,
            verification TEXT NOT NULL, verification_note TEXT, review_on TEXT NOT NULL,
            rights TEXT NOT NULL, search_text TEXT NOT NULL, saved_at TEXT NOT NULL);
    """)
    # Additive migration preserves phase-0 metadata and caption progress.
    for column in ("summary_meta", "caption_text", "caption_segments", "date_checked_at",
                   "caption_policy", "summary_basis", "chapter_starts", "channel_id", "metadata_at"):
        if column not in {r[1] for r in db.execute("PRAGMA table_info(videos)")}:
            db.execute("ALTER TABLE videos ADD COLUMN " + column + " TEXT")
    if "list_position" not in {r[1] for r in db.execute("PRAGMA table_info(video_sources)")}:
        db.execute("ALTER TABLE video_sources ADD COLUMN list_position INTEGER")
        db.execute("""WITH ranked AS (SELECT rowid AS rid,
            row_number() OVER (PARTITION BY source ORDER BY rowid)-1 AS position
            FROM video_sources) UPDATE video_sources SET list_position=
            (SELECT position FROM ranked WHERE rid=video_sources.rowid)""")
    db.commit()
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
        if item.get("store") is not None and item["store"] not in remote_store.STORES:
            raise ValueError("Invalid store for source " + name)
        if not isinstance(item.get("ai_navi", False), bool):
            raise ValueError("ai_navi must be true or false for source " + name)
        if not isinstance(item.get("captions", True), bool):
            raise ValueError("captions must be true or false for source " + name)
        if not re.fullmatch(r"https://(?:www\.)?youtube\.com/(?:@[^/?#]+|channel/[A-Za-z0-9_-]+)(?:/(?:videos|streams|shorts))?/?", item["url"]):
            raise ValueError("Expected a YouTube channel URL")
    return result


def ytdlp(*args, timeout=600):
    executable = os.environ.get("YT_DLP_BIN", str(Path.home() / "selenium_env/venv/bin/yt-dlp"))
    proc = subprocess.run([executable, "--ignore-config", "--no-progress",
                           "--socket-timeout", "30", "--retries", "1",
                           "--extractor-retries", "1", *args],
                          capture_output=True, text=True, timeout=timeout)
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


def upsert(db, source, items, captions_allowed=True):
    # Once set, the policy stays on the row even if the source leaves sources.yaml.
    policy = None if captions_allowed else CAPTIONS_NOT_STORED
    count = 0
    with db:
        for position, item in enumerate(items):
            vid = item["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                continue
            availability = item.get("availability")
            members = 1 if availability == "subscriber_only" else (0 if availability in ("public", "unlisted") else None)
            db.execute("""INSERT INTO videos
                (video_id,title,published_date,duration,url,view_count,channel_name,members_only,listed_at,caption_policy)
                VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                title=coalesce(excluded.title,videos.title),
                published_date=coalesce(excluded.published_date,videos.published_date),
                duration=coalesce(excluded.duration,videos.duration),
                view_count=coalesce(excluded.view_count,videos.view_count),
                channel_name=coalesce(excluded.channel_name,videos.channel_name),
                members_only=coalesce(excluded.members_only,videos.members_only),
                caption_policy=coalesce(excluded.caption_policy,videos.caption_policy),
                listed_at=excluded.listed_at""", (vid, item.get("title"), item.get("upload_date"),
                    item.get("duration"), "https://www.youtube.com/watch?v=" + vid,
                    item.get("view_count"), item.get("channel") or item.get("uploader"), members, now(), policy))
            db.execute("""INSERT INTO video_sources(video_id,source,list_position) VALUES (?,?,?)
                ON CONFLICT(video_id,source) DO UPDATE SET list_position=excluded.list_position""", (vid, source, position))
            count += 1
    return count


def list_source(db, name, url, timeout=600, captions_allowed=True):
    # lang=ja keeps the original Japanese titles instead of translated ones.
    info = json.loads(ytdlp("--flat-playlist", "--skip-download", "--extractor-args", "youtube:lang=ja",
                            "--dump-single-json", url, timeout=timeout))
    before = db.execute("SELECT count(*) FROM videos").fetchone()[0]
    listed = upsert(db, name, entries(info), captions_allowed)
    if not listed:
        raise RuntimeError("Listing returned no videos")
    with db:
        db.execute("INSERT OR REPLACE INTO source_state VALUES (?,?,NULL)", (name, today()))
    return {"listed": listed, "new": db.execute("SELECT count(*) FROM videos").fetchone()[0] - before}


def add_video(db, name, item, video_id, info=None):
    """Register one video from its public metadata; no caption is requested.

    The description is returned for writing the summary but never stored.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Invalid video ID")
    if info is None:
        info = json.loads(ytdlp("--skip-download", "--no-playlist", "--ignore-no-formats-error",
                                "--extractor-args", "youtube:lang=ja", "--dump-single-json",
                                "https://www.youtube.com/watch?v=" + video_id, timeout=90))
    if info.get("id") != video_id:
        raise ValueError("Metadata is for another video")
    if info.get("availability") not in (None, "public", "unlisted"):
        raise ValueError("Only public videos can be added")
    expected = re.search(r"/channel/([A-Za-z0-9_-]+)", item["url"])
    if expected and info.get("channel_id") != expected.group(1):
        raise ValueError("The video belongs to another channel")
    chapters = [{"start_sec": int(c["start_time"]), "title": c.get("title")} for c in info.get("chapters") or []]
    collected = datetime.fromtimestamp(info["epoch"], timezone.utc).isoformat() if info.get("epoch") else now()
    known = db.execute("SELECT 1 FROM videos WHERE video_id=?", (video_id,)).fetchone() is not None
    upsert(db, name, [info], item.get("captions", True))
    with db:
        db.execute("UPDATE videos SET chapter_starts=?,channel_id=?,metadata_at=? WHERE video_id=?",
                   (json.dumps([c["start_sec"] for c in chapters]), info.get("channel_id"), collected, video_id))
    return {"video_id": video_id, "new": not known, "title": info.get("title"), "published_date": info.get("upload_date"),
            "duration": info.get("duration"), "chapters": chapters, "description": info.get("description")}


def today():
    return datetime.now(spare_window.JST).date().isoformat()


def refresh_lists(db, root, deadline):
    """Once per JST day per source; a failed source is retried by the next hourly run."""
    result = {}
    done = {r[0] for r in db.execute("SELECT source FROM source_state WHERE listed_on=?", (today(),))}
    for name, item in sources(root).items():
        if name in done or not item.get("captions", True):
            continue
        left = deadline - time.monotonic()
        if left < 5:
            result[name] = {"error": "time_budget"}
            continue
        try:
            result[name] = list_source(db, name, item["url"], timeout=left)
        except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
            with db:
                db.execute("""INSERT INTO source_state VALUES (?,NULL,?) ON CONFLICT(source)
                    DO UPDATE SET last_error=excluded.last_error""", (name, str(exc)[-500:]))
            result[name] = {"error": type(exc).__name__}
    return result


def vtt_ms(stamp):
    seconds = 0.0
    for part in stamp.replace(",", ".").split(":"):
        seconds = seconds * 60 + float(part)
    return int(round(seconds * 1000))


def caption_segments(raw, fmt):
    """[[start_ms, line], ...]; start_ms is None when the source gives no time."""
    if fmt == "json3":
        data = json.loads(raw)
        chunks = [(e.get("tStartMs"), "".join(s.get("utf8", "") for s in e.get("segs", [])))
                  for e in data.get("events", [])]
    else:
        chunks = []
        for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
            lines = block.splitlines()
            # Ignore VTT headers, metadata, NOTE and STYLE blocks.
            timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
            if timing is not None:
                stamp = re.match(r"\s*((?:\d+:)?\d+:\d+[.,]\d+)", lines[timing])
                chunks.append((vtt_ms(stamp.group(1)) if stamp else None, "\n".join(lines[timing + 1:])))
    result = []
    for start, chunk in chunks:
        for line in chunk.splitlines():
            line = html.unescape(re.sub(r"<[^>]*>", "", line)).strip()
            if line and (not result or result[-1][1] != line):
                result.append([start, line])
    return result


def joined(segments):
    return "\n".join(line for _, line in segments) + ("\n" if segments else "")


def plain_caption(raw, fmt):
    return joined(caption_segments(raw, fmt))


def clock(ms):
    seconds = int(ms // 1000)
    hours, minutes, seconds = seconds // 3600, seconds // 60 % 60, seconds % 60
    return "{}:{:02d}:{:02d}".format(hours, minutes, seconds) if hours else "{:02d}:{:02d}".format(minutes, seconds)


def segment_at(segments, offset):
    """Start time of the line holding the character offset of the joined text."""
    end = 0
    for start, line in segments:
        end += len(line) + 1
        if offset < end:
            return start
    return None


def timed_caption(db, video_id):
    row = db.execute("SELECT url,caption_segments FROM videos WHERE video_id=?", (video_id,)).fetchone()
    if row is None or not row["caption_segments"]:
        raise ValueError("No timed caption for this video (fetched before times were kept, or not available)")
    return timed_text(row["url"], json.loads(row["caption_segments"]))


def timed_text(url, segments):
    return "# " + url + "\n" + "\n".join("[{}] {}".format(clock(start), line) if start is not None else line
                                        for start, line in segments)


def select_caption(info):
    for field, kind in (("subtitles", "manual"), ("automatic_captions", "automatic")):
        tracks = info.get(field) or {}
        for language in sorted(tracks, key=lambda lang: (lang != "ja", lang)):
            # Japanese tracks include the original ASR language variant.
            if language == "ja" or language.startswith("ja-"):
                if any(t.get("ext") in ("json3", "vtt") for t in tracks[language]):
                    return kind, language
    return None


def pending(db, source, limit, for_summary=False, newest=False):
    condition = "v.caption_status='available' AND v.summary IS NULL" if for_summary else "v.caption_status IN ('pending','error') AND coalesce(v.members_only,0)=0 AND v.caption_policy IS NULL"
    where = "s.source=? AND " if source is not None else ""
    params = (source, limit) if source is not None else (limit,)
    order = "v.published_date DESC, min(s.list_position) ASC, v.rowid DESC" if newest else "v.rowid"
    return db.execute("SELECT v.* FROM videos v JOIN video_sources s USING(video_id) "
                      "WHERE " + where + condition + " GROUP BY v.video_id ORDER BY " + order + " LIMIT ?",
                      params).fetchall()


def stats(db):
    result = {}
    for row in db.execute("""SELECT s.source, count(*) AS total,
        sum(v.caption_status='available') AS captions_available,
        sum(v.caption_status='none') AS captions_none,
        sum(v.caption_status IN ('pending','error') AND v.caption_policy IS NULL) AS captions_remaining,
        sum(v.caption_policy IS NOT NULL) AS captions_not_stored,
        sum(v.summary IS NOT NULL AND coalesce(v.summary_basis,'captions') NOT IN ('captions','captions_transient')) AS summaries_without_captions,
        sum(v.summary IS NOT NULL AND coalesce(v.summary_basis,'')='captions_transient') AS summaries_captions_transient,
        sum(v.caption_status='available' AND v.summary IS NULL) AS summaries_remaining,
        sum(v.caption_status='error') AS errors,
        coalesce(sum(v.members_only=1),0) AS members_only_seen,
        sum(v.members_only IS NULL) AS membership_unknown,
        sum(v.published_date IS NULL) AS published_date_unknown
        FROM videos v JOIN video_sources s USING(video_id) GROUP BY s.source"""):
        result[row["source"]] = {k: row[k] for k in row.keys() if k != "source"}
    return result


def download_caption(run, url, choice, folder):
    kind, language = choice
    run("--skip-download", "--no-playlist", "--ignore-no-formats-error",
        "--write-subs" if kind == "manual" else "--write-auto-subs",
        "--sub-langs", "^" + re.escape(language) + "$", "--sub-format", "json3/vtt",
        "-o", str(Path(folder) / "caption.%(ext)s"), url)
    files = [p for p in sorted(Path(folder).glob("caption.*")) if p.suffix in (".json3", ".vtt")]
    if not files:
        raise RuntimeError("Advertised caption was not downloaded")
    return caption_segments(files[0].read_text(encoding="utf-8"), files[0].suffix[1:])


def transient_caption(db, root, video_id, folder, interval=4):
    """Fetch one caption for reading now; nothing about it is written to the box."""
    row = db.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
    if row is None or row["caption_policy"] != CAPTIONS_NOT_STORED:
        raise ValueError("Only for a video registered under a source with captions: false")
    if row["members_only"]:
        raise ValueError("Members-only video")
    folder, box = Path(folder).expanduser().resolve(), root.resolve()
    if folder == box or box in folder.parents:
        raise ValueError("--dir must be outside the box")
    folder.mkdir(parents=True, exist_ok=True)
    info = json.loads(ytdlp("--skip-download", "--no-playlist", "--ignore-no-formats-error", "--dump-single-json",
                            row["url"], timeout=90))
    if info.get("availability") not in (None, "public", "unlisted"):
        raise ValueError("Only public videos can be read")
    choice = select_caption(info)
    if not choice:
        raise ValueError("No Japanese caption")
    time.sleep(interval)
    with tempfile.TemporaryDirectory(dir=str(folder)) as temporary:
        segments = download_caption(lambda *a: ytdlp(*a, timeout=90), row["url"], choice, temporary)
    if not segments:
        raise RuntimeError("Caption download contained no text")
    path = folder / (video_id + ".timed.txt")
    path.write_text(timed_text(row["url"], segments) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return {"video_id": video_id, "file": str(path), "kind": choice[0], "language": choice[1],
            "lines": len(segments), "characters": sum(len(line) for _, line in segments)}


def read_transient(path, row):
    """(start seconds, text without spaces) of a file written by transient_caption."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "# " + row["url"]:
        raise ValueError("The caption file is for another video")
    starts, texts = set(), []
    for line in lines[1:]:
        mark = re.match(r"\[((?:\d+:)?\d+:\d\d)\] ", line)
        if mark:
            starts.add(vtt_ms(mark.group(1)) // 1000)
            line = line[mark.end():]
        texts.append(line)
    return starts, re.sub(r"\s", "", "".join(texts))


def refuse_copy(payload, caption):
    """What is kept must be our own words: no long run of the caption in any saved string."""
    if isinstance(payload, dict):
        payload = list(payload.values())
    if isinstance(payload, list):
        for value in payload:
            refuse_copy(value, caption)
    elif isinstance(payload, str):
        text = re.sub(r"\s", "", payload)
        for i in range(len(text) - COPY_LIMIT + 1):
            if text[i:i + COPY_LIMIT] in caption:
                raise ValueError("Copied from the caption; put it in your own words: " + text[i:i + COPY_LIMIT])


def captions(db, root, source, limit, interval, deadline=None):
    rows = pending(db, source, limit, newest=deadline is not None)
    counts = {"attempted": 0, "available": 0, "none": 0, "error": 0}
    target = root / "captions"
    target.mkdir(exist_ok=True)
    def remaining():
        return deadline - time.monotonic() if deadline is not None else 600

    def run(*args):
        if deadline is None:
            return ytdlp(*args)
        if remaining() < 1:
            raise subprocess.TimeoutExpired("caption budget", 0)
        return ytdlp(*args, timeout=max(0.1, remaining() - 0.5))

    for index, row in enumerate(rows):
        # Reserve space for two requests and request spacing before starting.
        if remaining() < interval + 8:
            counts["stopped_time_budget"] = True
            break
        if index:
            time.sleep(interval)
        counts["attempted"] += 1
        vid = row["video_id"]
        try:
            info = json.loads(run("--skip-download", "--no-playlist", "--ignore-no-formats-error", "--dump-single-json", row["url"]))
            if re.fullmatch(r"\d{8}", str(info.get("upload_date") or "")):
                with db:
                    db.execute("UPDATE videos SET published_date=? WHERE video_id=?", (info["upload_date"], vid))
            choice = select_caption(info)
            if not choice:
                with db:
                    db.execute("UPDATE videos SET caption_status='none',last_error=NULL,caption_checked_at=? WHERE video_id=?", (now(), vid))
                counts["none"] += 1
                continue
            kind, language = choice
            if remaining() < interval + 1:
                counts["stopped_time_budget"] = True
                break
            time.sleep(interval)
            with tempfile.TemporaryDirectory(dir=str(root)) as temporary:
                segments = download_caption(run, row["url"], choice, temporary)
                text = joined(segments)
                if not text.strip():
                    raise RuntimeError("Caption download contained no text")
                destination = target / (vid + ".txt")
                staging = Path(temporary) / "plain.txt"
                staging.write_text(text, encoding="utf-8")
                staging.replace(destination)
            with db:
                db.execute("""UPDATE videos SET caption_status='available',caption_path=?,
                    caption_kind=?,caption_language=?,caption_text=?,caption_segments=?,last_error=NULL,
                    caption_checked_at=? WHERE video_id=?""", ("captions/" + vid + ".txt", kind, language, text,
                    json.dumps(segments, ensure_ascii=False), now(), vid))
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
            if isinstance(exc, subprocess.TimeoutExpired) and deadline is not None:
                counts["stopped_time_budget"] = True
                break
    return counts


def backfill_dates(db, source=None, limit=20, interval=4, max_errors=3):
    """Fill only missing published_date; nothing else about the video changes.

    Runs without the writer lock so the hourly precheck is never skipped; each
    write is one conditional UPDATE. Stops on rate limiting or repeated errors.
    """
    where, params = "v.published_date IS NULL", []
    if source is not None:
        where += " AND EXISTS(SELECT 1 FROM video_sources s WHERE s.video_id=v.video_id AND s.source=?)"
        params.append(source)
    rows = db.execute("SELECT v.video_id,v.url FROM videos v WHERE " + where +
                      " ORDER BY v.date_checked_at IS NOT NULL, v.date_checked_at, v.rowid LIMIT ?",
                      params + [limit]).fetchall()
    counts = {"attempted": 0, "filled": 0, "no_date": 0, "error": 0}
    streak = 0
    for index, row in enumerate(rows):
        if index:
            time.sleep(interval)
        counts["attempted"] += 1
        vid, date, message = row["video_id"], None, None
        try:
            info = json.loads(ytdlp("--skip-download", "--no-playlist", "--ignore-no-formats-error",
                                    "--dump-single-json", row["url"], timeout=90))
            date = str(info.get("upload_date") or "")
            date = date if re.fullmatch(r"\d{8}", date) else None
            streak = 0
        except (RuntimeError, subprocess.TimeoutExpired, ValueError, OSError) as exc:
            message = str(exc)
            streak += 1
        with db:
            # An unknown date stays empty; the check time only moves it to the back of the queue.
            db.execute("UPDATE videos SET published_date=coalesce(published_date,?),date_checked_at=? "
                       "WHERE video_id=?", (date, now(), vid))
        counts["error" if message else "filled" if date else "no_date"] += 1
        if message:
            print("Metadata error for " + vid, file=sys.stderr)
            if "429" in message or "Too Many Requests" in message:
                counts["stopped_rate_limit"] = True
                break
        if streak >= max_errors:
            counts["stopped_errors"] = True
            break
    counts["remaining"] = db.execute("SELECT count(*) FROM videos v WHERE " + where, params).fetchone()[0]
    return counts


def usage_window(raw, now=None, thresholds=None, record=True, root=None):
    """共通の窓（spare_window）で claude・codex を見て、最も早く回復する開いた窓を返す。"""
    thresholds = thresholds or {}
    results = {engine: spare_window.evaluate(engine, raw, now=now, root=root, record=record,
                                             max_used=thresholds.get(engine)) for engine in spare_window.ENGINES}
    candidates = [r for r in results.values() if r["open"]]
    engines = {engine: r["reason"] for engine, r in results.items() if not r["open"]}
    if not candidates:
        return {"open": False, "reason": "no_eligible_weekly_window", "engines": engines, "windows": results}
    choice = min(candidates, key=lambda r: (r["active_hours_to_reset"], r["used_percent"]))
    reason = "eligible_weekly_window" if choice["weekly_open"] else "eligible_five_hour_window"
    return dict(choice, open=True, reason=reason, engines=engines, windows=results)


def write_state(root, state):
    # Atomic replacement prevents automation from reading a partial state.
    with tempfile.NamedTemporaryFile(mode="w", dir=str(root), delete=False, encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        temporary = Path(handle.name)
    temporary.replace(root / "precheck-state.json")


def precheck(db, root, limit=5, refresh=False):
    # The scheduler allows 120s: 50 for listing+captions, 25 for usage, 25 for the push.
    started = time.monotonic()
    state = {"checked_at": now(), "open": False}
    try:
        if refresh:
            state["lists"] = refresh_lists(db, root, started + 35)
        state["captions"] = captions(db, root, None, limit, 4, deadline=started + 50)
        thresholds = {engine: float(os.environ.get("YT_KNOWLEDGE_" + engine.upper() + "_MAX_USED", default))
                      for engine, default in (("claude", "95"), ("codex", "90"))}
        state.update(usage_window(spare_window.read_usage(timeout=25), thresholds=thresholds))
        state["target_count"] = db.execute("SELECT count(*) FROM videos WHERE caption_status='available' AND summary IS NULL").fetchone()[0]
        if state["open"] and not state["target_count"]:
            state.update(open=False, reason="no_unsummarized_captions")
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        state.update(open=False, reason="precheck_failed: " + type(exc).__name__ + ": " + str(exc)[:300])
    state["elapsed_seconds"] = round(time.monotonic() - started, 3)
    write_state(root, state)
    return state


def check_time(value, basis, row, line_starts=None):
    """A real time: within the video, and a line of the unkept caption or a chapter start."""
    if value is None:
        return
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("start_sec must be a nonnegative number (omit it when the time is unknown)")
    if row["duration"] and value > row["duration"]:
        raise ValueError("start_sec is beyond the video duration")
    if basis == "captions_transient" and value not in line_starts:
        raise ValueError("start_sec must be the start of a caption line: " + str(value))
    if basis not in CAPTION_READ and value not in json.loads(row["chapter_starts"] or "[]"):
        raise ValueError("start_sec must be a chapter start when the summary is not based on captions")


def ai_notes(payload, basis, row, line_starts=None):
    """Validated yt_ai_notes values. Times and steps that nobody confirmed are refused."""
    def texts(value):
        return isinstance(value, list) and all(isinstance(t, str) and t.strip() for t in value)

    if not isinstance(payload, dict):
        raise ValueError("ai_notes must be an object")
    kind = payload.get("kind")
    if kind not in REVIEW_DAYS:
        raise ValueError("ai_notes.kind must be news or knowhow")
    evidence = []
    items = payload.get("evidence", [])
    if not isinstance(items, list):
        raise ValueError("ai_notes.evidence must be a list")
    for item in items:
        if not isinstance(item, dict) or not texts([item.get("claim")]):
            raise ValueError("ai_notes.evidence must be a list of {claim, start_sec}")
        start = item.get("start_sec")
        check_time(start, basis, row, line_starts)
        evidence.append({"claim": item["claim"].strip(), "start_sec": start, "basis": basis,
                         "evidence_url": row["url"] + ("" if start is None else "&t=" + str(int(start)) + "s")})
    products = payload.get("products", [])
    if not isinstance(products, list) or not all(isinstance(p, dict) and texts([p.get("name_in_video")]) for p in products):
        raise ValueError("ai_notes.products must be a list of {name_in_video, official_name, version}")
    steps = payload.get("steps", [])
    if not texts(steps):
        raise ValueError("ai_notes.steps must be a list of nonempty strings")
    if steps and basis not in CAPTION_READ:
        raise ValueError("ai_notes.steps must stay empty until the content itself was checked")
    verification = payload.get("verification", "unverified")
    note = payload.get("verification_note")
    if verification not in VERIFICATIONS or (note is not None and not texts([note])):
        raise ValueError("ai_notes.verification must be one of " + ", ".join(VERIFICATIONS))
    if verification != "unverified" and not note:
        raise ValueError("ai_notes.verification_note is required once the state is not unverified")
    if payload.get("review_on") is not None:
        review_on = date.fromisoformat(payload["review_on"])
    elif row["published_date"]:
        review_on = datetime.strptime(row["published_date"], "%Y%m%d").date() + timedelta(days=REVIEW_DAYS[kind])
    else:
        review_on = date.fromisoformat(today()) + timedelta(days=7)
    rights = payload.get("rights", {"permission_status": "unconfirmed", "stored": "own_summary_times_url"})
    if not isinstance(rights, dict):
        raise ValueError("ai_notes.rights must be an object")
    words = [e["claim"] for e in evidence] + [str(v) for p in products for v in p.values() if v]
    return {"domain": "ai", "kind": kind, "evidence": evidence, "products": products,
            "steps": steps, "verification": verification, "verification_note": note,
            "review_on": review_on.isoformat(), "rights": rights, "search_text": "\n".join(words)}


def save_summary(db, video_id, payload, replace=False, transient=None):
    if not isinstance(payload, dict):
        raise ValueError("Summary JSON must be an object")
    basis = payload.get("summary_basis", "captions")
    if basis not in BASES:
        raise ValueError("summary_basis must be one of " + ", ".join(BASES))
    summary = payload.get("summary")
    # Without captions there is less to say; do not force padding.
    shortest = 300 if basis in CAPTION_READ else 80
    if not isinstance(summary, str) or not shortest <= len(summary.strip()) <= 600 or not re.search(r"[ぁ-んァ-ヶ一-龯]", summary):
        raise ValueError("summary must contain {}-600 Japanese characters".format(shortest))
    tags = payload.get("tags")
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise ValueError("tags must be a list of nonempty strings")
    numbers = payload.get("key_numbers")
    if not isinstance(numbers, list) or not all(isinstance(n, dict) and isinstance(n.get("claim"), str)
            and n["claim"].strip() and isinstance(n.get("context"), str) and n["context"].strip() for n in numbers):
        raise ValueError("key_numbers must be a list of {claim: string, context: string}")
    if not isinstance(payload.get("model"), str) or not payload["model"].strip():
        raise ValueError("model must be a nonempty string")
    row = db.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
    if row is None or (basis == "captions" and row["caption_status"] != "available"):
        raise ValueError("Unknown video or caption not available")
    if (basis == "captions_transient") != (transient is not None):
        raise ValueError("captions_transient and --transient-caption FILE go together")
    if basis != "captions" and row["chapter_starts"] is None:
        raise ValueError("Register the video with add-video first so its chapters are known")
    line_starts = None
    if transient is not None:
        if row["caption_policy"] != CAPTIONS_NOT_STORED:
            raise ValueError("captions_transient is only for a source with captions: false")
        line_starts, caption = read_transient(transient, row)
        refuse_copy(payload, caption)
    if (basis == "description_chapters") != bool(json.loads(row["chapter_starts"] or "[]")) and basis not in CAPTION_READ:
        raise ValueError("Use description_chapters only for a video added with chapters, otherwise title_description")
    if row["summary"] is not None and not replace:
        raise ValueError("Summary already saved; pass --replace to overwrite it")
    if row["summary"] is not None and basis not in CAPTION_READ and (row["summary_basis"] or "captions") in CAPTION_READ:
        raise ValueError("A caption-based summary cannot be replaced by one made without captions")
    for number in numbers:
        check_time(number.get("start_sec"), basis, row, line_starts)
    notes = None if payload.get("ai_notes") is None else ai_notes(payload["ai_notes"], basis, row, line_starts)
    metadata = {"tags": tags, "key_numbers": numbers, "model": payload["model"], "saved_at": now()}
    with db:
        saved = db.execute("UPDATE videos SET summary=?,summary_meta=?,summary_basis=? WHERE video_id=?"
                           + ("" if replace else " AND summary IS NULL"),
                           (summary.strip(), json.dumps(metadata, ensure_ascii=False), basis, video_id)).rowcount
        if saved and notes is not None:
            values = dict(notes, video_id=video_id, saved_at=metadata["saved_at"])
            db.execute("INSERT OR REPLACE INTO yt_ai_notes ({}) VALUES ({})".format(
                ",".join(values), ",".join("?" * len(values))),
                [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for v in values.values()])
    if not saved:
        raise ValueError("Summary already saved; pass --replace to overwrite it")
    result = {"video_id": video_id, "saved": True, "summary_basis": basis}
    if transient is not None:
        Path(transient).unlink()
        result["caption_deleted"] = not Path(transient).exists()
    return result


def hydrate_captions(db, root):
    for row in db.execute("SELECT video_id,caption_path FROM videos WHERE caption_status='available' AND caption_text IS NULL").fetchall():
        # Use only the canonical ID path; database paths cannot escape local storage.
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", row["video_id"]):
            continue
        path = root / "captions" / (row["video_id"] + ".txt")
        if path.is_file():
            db.execute("UPDATE videos SET caption_text=? WHERE video_id=?", (path.read_text(encoding="utf-8"), row["video_id"]))
    db.commit()


def note_fields(row, terms):
    """What the summary rests on, plus the matching evidence with links to its time."""
    basis = row["summary_basis"] or "captions"
    result = {"summary_basis": basis} if row["summary"] is not None else {}
    if row["evidence"] is None:
        return result
    found = [dict(e, time=None if e["start_sec"] is None else clock(e["start_sec"] * 1000))
             for e in json.loads(row["evidence"]) if any(t.casefold() in e["claim"].casefold() for t in terms)]
    # Entries matching more of the terms come first.
    found.sort(key=lambda e: -sum(t.casefold() in e["claim"].casefold() for t in terms))
    result.update(kind=row["kind"], verification=row["verification"], review_on=row["review_on"],
                  review_due=row["review_on"] <= today(), evidence=found)
    timed = next((e for e in found if e["start_sec"] is not None), None)
    if timed:
        result.update(time=timed["time"], time_url=timed["evidence_url"])
    return result


def search(db, root, terms, source=None, limit=20, ai_only=False):
    terms = [term.strip() for term in terms if term.strip()]
    if not terms:
        raise ValueError("At least one nonempty search term is required")
    hydrate_captions(db, root)
    backend = "like"
    summary_text = "coalesce(v.summary,'')||char(10)||coalesce(n.search_text,'')"
    fts_ids = None
    if all(len(term) >= 3 for term in terms):
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS video_fts USING fts5(video_id UNINDEXED,title,caption_text,summary,tokenize='trigram')")
            with db:
                db.execute("DELETE FROM video_fts")
                db.execute("INSERT INTO video_fts SELECT v.video_id,v.title,v.caption_text," + summary_text +
                           " FROM videos v LEFT JOIN yt_ai_notes n USING(video_id)")
            query = " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)
            fts_ids = [row[0] for row in db.execute("SELECT video_id FROM video_fts WHERE video_fts MATCH ?", (query,))]
            backend = "fts5_trigram"
        except sqlite3.OperationalError:
            # Old macOS SQLite lacks trigram; LIKE also covers 1-2 character terms.
            fts_ids = None
    clauses, params = [], []
    if source is not None:
        clauses.append("EXISTS(SELECT 1 FROM video_sources s WHERE s.video_id=v.video_id AND s.source=?)")
        params.append(source)
    if ai_only:
        clauses.append("n.video_id IS NOT NULL")
    if fts_ids is not None:
        clauses.append("v.video_id IN (SELECT video_id FROM video_fts WHERE video_fts MATCH ?)")
        params.append(query)
    else:
        for term in terms:
            clauses.append("(coalesce(v.title,'') LIKE ? ESCAPE '\\' OR coalesce(v.caption_text,'') LIKE ? ESCAPE '\\' OR " + summary_text + " LIKE ? ESCAPE '\\')")
            pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            params.extend([pattern] * 3)
    params.append(limit)
    rows = db.execute("SELECT v.*,n.kind,n.evidence,n.verification,n.review_on FROM videos v "
                      "LEFT JOIN yt_ai_notes n USING(video_id) WHERE " + " AND ".join(clauses) + " ORDER BY v.published_date DESC,v.rowid LIMIT ?", params).fetchall()
    results = []
    for row in rows:
        text = row["caption_text"] or ""
        hits = [text.casefold().find(term.casefold()) for term in terms]
        offset = next((hit for hit in hits if hit >= 0), None)
        snippet = text[max(0, offset - 70):offset + 150] if offset is not None else ""
        start = None
        if offset is not None and row["caption_segments"]:
            start = segment_at(json.loads(row["caption_segments"]), offset)
        results.append({**note_fields(row, terms), **({} if start is None else {
                            "time": clock(start), "time_url": row["url"] + "&t=" + str(int(start // 1000)) + "s"}),
                        "video_id": row["video_id"], "title": row["title"], "published_date": row["published_date"],
                        "url": row["url"], "summary_head": (row["summary"] or "")[:180], "caption_context": snippet})
    # No hit means the box does not know; callers must not fill the gap with a guess.
    return {"backend": backend, "status": "found" if results else "unknown", "count": len(results), "results": results}


def export_md(db, root, source=None):
    folder = root / "md"
    folder.mkdir(exist_ok=True)
    names = [source] if source is not None else [r[0] for r in db.execute("SELECT DISTINCT source FROM video_sources ORDER BY source")]
    exports = []
    for name in names:
        # Percent-encode unsafe filename bytes, preserving source identity.
        from urllib.parse import quote
        filename = quote(name, safe="")
        if not filename or filename in (".", ".."):
            filename = "source-" + name.encode("utf-8").hex()
        path = folder / (filename + ".md")
        rows = db.execute("""SELECT v.* FROM videos v JOIN video_sources s USING(video_id)
            WHERE s.source=? AND v.summary IS NOT NULL ORDER BY v.published_date DESC,v.rowid""", (name,)).fetchall()
        lines = ["# " + name.replace("\n", " "), ""]
        for row in rows:
            metadata = json.loads(row["summary_meta"] or "{}")
            title = (row["title"] or row["video_id"]).replace("\n", " ")
            basis = row["summary_basis"] or "captions"
            lines.extend(["## " + title, "", row["url"], ""] + ([] if basis == "captions" else ["根拠: " + BASES[basis], ""]) + [row["summary"], "",
                          "タグ: " + " / ".join(metadata.get("tags", [])), ""])
        with tempfile.NamedTemporaryFile(mode="w", dir=str(folder), delete=False, encoding="utf-8") as handle:
            handle.write("\n".join(lines))
            temporary = Path(handle.name)
        temporary.replace(path)
        exports.append({"source": name, "count": len(rows), "path": str(path)})
    return exports


def acquire_lock(lock, wait):
    """Other commands wait for a short hourly precheck instead of failing at once."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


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
    p = sub.add_parser("precheck")
    p.add_argument("--limit", type=int, default=5)
    p = sub.add_parser("backfill-dates", help="fill missing published_date only")
    p.add_argument("--source")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--interval", type=float, default=4)
    p = sub.add_parser("add-video", help="register one video from public metadata (no captions)")
    p.add_argument("--source", required=True)
    p.add_argument("--video-id", required=True)
    p.add_argument("--info", help="yt-dlp metadata JSON already on disk; no network access")
    p = sub.add_parser("timed-caption", help="caption with [mm:ss] marks")
    p.add_argument("--video-id", required=True)
    p = sub.add_parser("transient-caption", help="read a caption once without keeping it in the box")
    p.add_argument("--video-id", required=True)
    p.add_argument("--dir", required=True, help="temporary directory outside the box")
    p = sub.add_parser("save-summary", help="key_numbers entries: {claim, context, start_sec (optional)}")
    p.add_argument("--video-id", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--replace", action="store_true", help="overwrite an existing summary")
    p.add_argument("--transient-caption", help="file from transient-caption; checked, then deleted")
    p = sub.add_parser("search")
    p.add_argument("terms", nargs="+")
    p.add_argument("--source")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.add_argument("--ai", action="store_true", help="only videos with AI notes")
    p = sub.add_parser("push", help="copy changed rows to Supabase")
    p.add_argument("--full", action="store_true", help="resend every row")
    p.add_argument("--verify", action="store_true", help="compare counts and hashes only; no writes")
    p = sub.add_parser("export-md")
    p.add_argument("--source")
    args = parser.parse_args()
    if getattr(args, "limit", 0) < 0:
        parser.error("limit must be nonnegative")
    if getattr(args, "interval", 3) < 3:
        parser.error("interval must be at least 3 seconds")
    root = Path(os.environ.get("YT_KNOWLEDGE_DIR", str(Path.home() / ".jarvis_state/yt_knowledge"))).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    # A single writer prevents parallel runs from processing the same batch.
    with (root / ".lock").open("a") as lock:
        # backfill-dates runs long and only fills empty cells, so it must not block precheck.
        if args.command not in ("stats", "next-batch", "timed-caption", "backfill-dates", "transient-caption"):
            try:
                acquire_lock(lock, 0 if args.command == "precheck" else LOCK_WAIT_SECONDS)
            except BlockingIOError:
                if args.command != "precheck":
                    raise
                result = {"open": False, "reason": "another_writer_running", "checked_at": now()}
                write_state(root, result)
                print(json.dumps(result))
                return 1
        with contextlib.closing(connect(root)) as db:
            if args.command == "stats":
                result = stats(db)
            elif args.command == "precheck":
                result = precheck(db, root, args.limit, refresh=True)
                # Runs whether or not a summary turn follows; never changes the exit code.
                try:
                    result["push"] = remote_store.push_safely(db, sources(root))
                except (ValueError, OSError) as exc:
                    result["push"] = {"error": type(exc).__name__}
                write_state(root, result)
            elif args.command == "push":
                channels = sources(root)
                if not remote_store.stores_in(channels):
                    raise ValueError("No source has a store in sources.yaml")
                hydrate_captions(db, root)
                result = {}
                for store in remote_store.stores_in(channels):
                    remote = remote_store.Remote.for_store(store)
                    result[store] = (remote_store.verify(db, remote, channels) if args.verify
                                     else remote_store.push(db, remote, channels, full=args.full))
                result["ok"] = all(item.get("ok", True) for item in result.values())
            elif args.command == "save-summary":
                result = save_summary(db, args.video_id, json.loads(Path(args.file).read_text(encoding="utf-8")),
                                      replace=args.replace, transient=args.transient_caption)
            elif args.command == "transient-caption":
                result = transient_caption(db, root, args.video_id, args.dir)
            elif args.command == "backfill-dates":
                result = backfill_dates(db, args.source, args.limit, args.interval)
            elif args.command == "timed-caption":
                print(timed_caption(db, args.video_id))
                return 0
            elif args.command == "search":
                result = search(db, root, args.terms, args.source, args.limit, args.ai)
                if not args.json:
                    for item in result["results"]:
                        if item.get("evidence") is not None:
                            print("[{}] 根拠: {} / 検証: {} / 見直し日: {}{} / 時刻: {}".format(
                                item["kind"], BASES[item["summary_basis"]], item["verification"], item["review_on"],
                                "（過ぎている）" if item["review_due"] else "", item.get("time", "なし")))
                        print("{} | {}\n{}\n{}\n{}\n".format(item["title"], item["published_date"] or "未確認", item.get("time_url", item["url"]), item["summary_head"], item["caption_context"]))
                    if not result["count"]:
                        print("不明（手元に根拠がありません）")
                    print(str(result["count"]) + " results (" + result["backend"] + ")")
                    return 0
            elif args.command == "export-md":
                result = export_md(db, root, args.source)
            else:
                config = sources(root)
                if args.source not in config:
                    raise ValueError("Unknown source")
                if args.command == "list":
                    result = dict(list_source(db, args.source, config[args.source]["url"],
                                              captions_allowed=config[args.source].get("captions", True)), stats=stats(db))
                elif args.command == "add-video":
                    info = json.loads(Path(args.info).read_text(encoding="utf-8")) if args.info else None
                    result = add_video(db, args.source, config[args.source], args.video_id, info)
                elif args.command == "captions":
                    if not config[args.source].get("captions", True):
                        raise ValueError("Captions are not stored for this source")
                    result = captions(db, root, args.source, args.limit, args.interval)
                else:
                    # Times are read with timed-caption; keep them out of the already large batch.
                    result = [{k: row[k] for k in row.keys() if k != "caption_segments"}
                              for row in pending(db, args.source, args.limit, True)]
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if args.command == "precheck":
                return 0 if result["open"] else 1
            return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
