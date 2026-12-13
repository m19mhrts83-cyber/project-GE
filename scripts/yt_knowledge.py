#!/usr/bin/env python3
"""Local, caption-only video knowledge intake (Python 3.9+).

Commands: list --source NAME; captions --source NAME --limit 30;
stats; next-batch --source NAME --limit 10.
YT_KNOWLEDGE_DIR defaults to ~/.jarvis_state/yt_knowledge. sources.yaml
contains {sources: {NAME: {url: CHANNEL_URL, category: other}}}; JSON is
also valid YAML and needs no dependencies. Ordinary YAML requires PyYAML.
Additional commands: precheck [--limit 5], save-summary --video-id ID --file JSON,
search WORD... [--source NAME] [--json], export-md [--source NAME].
precheck exits 0 only for an eligible weekly spare-usage window with work;
its local precheck-state.json explains closed windows. It never invokes AI.
YT_KNOWLEDGE_CLAUDE_MAX_USED / YT_KNOWLEDGE_CODEX_MAX_USED default to 95 / 90.
No cookies, media downloads, API keys or remote writes are used.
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
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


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
    # Additive migration preserves phase-0 metadata and caption progress.
    for column in ("summary_meta", "caption_text"):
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


def upsert(db, source, items):
    count = 0
    with db:
        for position, item in enumerate(items):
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
            db.execute("""INSERT INTO video_sources(video_id,source,list_position) VALUES (?,?,?)
                ON CONFLICT(video_id,source) DO UPDATE SET list_position=excluded.list_position""", (vid, source, position))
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


def pending(db, source, limit, for_summary=False, newest=False):
    condition = "v.caption_status='available' AND v.summary IS NULL" if for_summary else "v.caption_status IN ('pending','error') AND coalesce(v.members_only,0)=0"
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
        sum(v.caption_status IN ('pending','error')) AS unprocessed,
        sum(v.caption_status='error') AS errors,
        coalesce(sum(v.members_only=1),0) AS members_only_seen,
        sum(v.members_only IS NULL) AS membership_unknown,
        sum(v.published_date IS NULL) AS published_date_unknown
        FROM videos v JOIN video_sources s USING(video_id) GROUP BY s.source"""):
        result[row["source"]] = {k: row[k] for k in row.keys() if k != "source"}
    return result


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
                run("--skip-download", "--no-playlist", "--ignore-no-formats-error",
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
                    caption_kind=?,caption_language=?,caption_text=?,last_error=NULL,caption_checked_at=?
                    WHERE video_id=?""", ("captions/" + vid + ".txt", kind, language, text, now(), vid))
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


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_usage(raw, reference):
    """Prefer ai-usage --json; also accept the documented Japanese CLI form."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    parsed, errors = {}, {}
    for engine in ("claude", "codex"):
        try:
            if isinstance(data, dict):
                item = data[engine]
                if item.get("error") or item.get("limited") or item.get("live_error"):
                    raise ValueError("usage unavailable or limited")
                age = item.get("age_min")
                if not finite_number(age) or not 0 <= age <= 15:
                    raise ValueError("usage snapshot stale or age unknown")
                week = item["weekly"]
                used, reset_ts = week["used_percent"], week["resets_at_ts"]
                if not finite_number(reset_ts):
                    raise ValueError("invalid reset timestamp")
                reset = datetime.fromtimestamp(reset_ts, timezone.utc)
            elif data is None:
                lines = [line for line in raw.splitlines() if re.match(r"^" + engine + r"\s", line)]
                if len(lines) != 1:
                    raise ValueError("usage line missing or duplicated")
                line = lines[0]
                if "読めない" in line or "制限中" in line or "エラー" in line:
                    raise ValueError("usage unavailable or limited")
                match = re.search(r"週枠\s+(\d+(?:\.\d+)?)%（(\d{2})/(\d{2}) (\d{2}):(\d{2}) 回復）", line)
                if not match:
                    raise ValueError("weekly usage format unrecognized")
                age = re.search(r"※(\d+)分前", line)
                if age and int(age[1]) > 15:
                    raise ValueError("usage snapshot stale")
                used = float(match[1])
                local = reference.astimezone(ZoneInfo("Asia/Tokyo"))
                candidates = [datetime(year, *map(int, match.groups()[1:]), tzinfo=local.tzinfo)
                              for year in (local.year - 1, local.year, local.year + 1)]
                reset = min(candidates, key=lambda date: abs((date - local).total_seconds()))
            else:
                raise ValueError("usage JSON shape unrecognized")
            if not finite_number(used) or not 0 <= used <= 100:
                raise ValueError("invalid usage percent")
            parsed[engine] = {"used_percent": used, "remaining_percent": 100 - used,
                              "reset_at": reset.isoformat()}
        except (ValueError, KeyError, TypeError, OverflowError, OSError) as exc:
            errors[engine] = str(exc)
    return parsed, errors


def usage_window(raw, reference=None, thresholds=None):
    reference = reference or datetime.now(timezone.utc)
    thresholds = thresholds or {"claude": 95, "codex": 90}
    parsed, errors = parse_usage(raw, reference)
    candidates = []
    for engine, item in parsed.items():
        maximum = thresholds[engine]
        seconds = (datetime.fromisoformat(item["reset_at"]) - reference).total_seconds()
        if not finite_number(maximum) or not 0 < maximum <= 100:
            errors[engine] = "invalid configured threshold"
        elif not 0 < seconds < 24 * 3600:
            errors[engine] = "weekly recovery outside next 24 hours"
        elif item["used_percent"] >= maximum:
            errors[engine] = "weekly usage at or above threshold"
        else:
            candidates.append(dict(item, engine=engine, seconds_to_reset=seconds))
    if not candidates:
        return {"open": False, "reason": "no_eligible_weekly_window", "engines": errors}
    choice = min(candidates, key=lambda item: (item["seconds_to_reset"], -item["remaining_percent"]))
    return dict(choice, open=True, reason="eligible_weekly_window", engines=errors)


def write_state(root, state):
    # Atomic replacement prevents automation from reading a partial state.
    with tempfile.NamedTemporaryFile(mode="w", dir=str(root), delete=False, encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        temporary = Path(handle.name)
    temporary.replace(root / "precheck-state.json")


def precheck(db, root, limit=5):
    started = time.monotonic()
    state = {"checked_at": now(), "open": False}
    try:
        state["captions"] = captions(db, root, None, limit, 4, deadline=started + 60)
        thresholds = {engine: float(os.environ.get("YT_KNOWLEDGE_" + engine.upper() + "_MAX_USED", default))
                      for engine, default in (("claude", "95"), ("codex", "90"))}
        result = subprocess.run([str(Path.home() / ".local/bin/ai-usage"), "--json"],
                                capture_output=True, text=True, timeout=10)
        if result.returncode:
            raise ValueError("ai-usage failed with exit " + str(result.returncode))
        state.update(usage_window(result.stdout, thresholds=thresholds))
        state["target_count"] = db.execute("SELECT count(*) FROM videos WHERE caption_status='available' AND summary IS NULL").fetchone()[0]
        if state["open"] and not state["target_count"]:
            state.update(open=False, reason="no_unsummarized_captions")
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        state.update(open=False, reason="precheck_failed: " + type(exc).__name__ + ": " + str(exc)[:300])
    state["elapsed_seconds"] = round(time.monotonic() - started, 3)
    write_state(root, state)
    return state


def save_summary(db, video_id, payload):
    if not isinstance(payload, dict):
        raise ValueError("Summary JSON must be an object")
    summary = payload.get("summary")
    if not isinstance(summary, str) or not 300 <= len(summary.strip()) <= 600 or not re.search(r"[ぁ-んァ-ヶ一-龯]", summary):
        raise ValueError("summary must contain 300-600 Japanese characters")
    tags = payload.get("tags")
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise ValueError("tags must be a list of nonempty strings")
    numbers = payload.get("key_numbers")
    if not isinstance(numbers, list) or not all(isinstance(n, dict) and isinstance(n.get("claim"), str)
            and n["claim"].strip() and isinstance(n.get("context"), str) and n["context"].strip() for n in numbers):
        raise ValueError("key_numbers must be a list of {claim: string, context: string}")
    if not isinstance(payload.get("model"), str) or not payload["model"].strip():
        raise ValueError("model must be a nonempty string")
    row = db.execute("SELECT caption_status FROM videos WHERE video_id=?", (video_id,)).fetchone()
    if row is None or row["caption_status"] != "available":
        raise ValueError("Unknown video or caption not available")
    metadata = {"tags": tags, "key_numbers": numbers, "model": payload["model"], "saved_at": now()}
    with db:
        db.execute("UPDATE videos SET summary=?,summary_meta=? WHERE video_id=?",
                   (summary.strip(), json.dumps(metadata, ensure_ascii=False), video_id))
    return {"video_id": video_id, "saved": True}


def hydrate_captions(db, root):
    for row in db.execute("SELECT video_id,caption_path FROM videos WHERE caption_status='available' AND caption_text IS NULL").fetchall():
        # Use only the canonical ID path; database paths cannot escape local storage.
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", row["video_id"]):
            continue
        path = root / "captions" / (row["video_id"] + ".txt")
        if path.is_file():
            db.execute("UPDATE videos SET caption_text=? WHERE video_id=?", (path.read_text(encoding="utf-8"), row["video_id"]))
    db.commit()


def search(db, root, terms, source=None, limit=20):
    terms = [term.strip() for term in terms if term.strip()]
    if not terms:
        raise ValueError("At least one nonempty search term is required")
    hydrate_captions(db, root)
    backend = "like"
    fts_ids = None
    if all(len(term) >= 3 for term in terms):
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS video_fts USING fts5(video_id UNINDEXED,title,caption_text,summary,tokenize='trigram')")
            with db:
                db.execute("DELETE FROM video_fts")
                db.execute("INSERT INTO video_fts SELECT video_id,title,caption_text,summary FROM videos")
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
    if fts_ids is not None:
        clauses.append("v.video_id IN (SELECT video_id FROM video_fts WHERE video_fts MATCH ?)")
        params.append(query)
    else:
        for term in terms:
            clauses.append("(coalesce(v.title,'') LIKE ? ESCAPE '\\' OR coalesce(v.caption_text,'') LIKE ? ESCAPE '\\' OR coalesce(v.summary,'') LIKE ? ESCAPE '\\')")
            pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            params.extend([pattern] * 3)
    params.append(limit)
    rows = db.execute("SELECT v.* FROM videos v WHERE " + " AND ".join(clauses) + " ORDER BY v.published_date DESC,v.rowid LIMIT ?", params).fetchall()
    results = []
    for row in rows:
        text = row["caption_text"] or ""
        hits = [text.casefold().find(term.casefold()) for term in terms]
        offset = next((hit for hit in hits if hit >= 0), None)
        snippet = text[max(0, offset - 70):offset + 150] if offset is not None else ""
        results.append({"video_id": row["video_id"], "title": row["title"], "published_date": row["published_date"],
                        "url": row["url"], "summary_head": (row["summary"] or "")[:180], "caption_context": snippet})
    return {"backend": backend, "count": len(results), "results": results}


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
            lines.extend(["## " + title, "", row["url"], "", row["summary"], "",
                          "タグ: " + " / ".join(metadata.get("tags", [])), ""])
        with tempfile.NamedTemporaryFile(mode="w", dir=str(folder), delete=False, encoding="utf-8") as handle:
            handle.write("\n".join(lines))
            temporary = Path(handle.name)
        temporary.replace(path)
        exports.append({"source": name, "count": len(rows), "path": str(path)})
    return exports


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
    p = sub.add_parser("save-summary", help="key_numbers entries: {claim: string, context: string}")
    p.add_argument("--video-id", required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("search")
    p.add_argument("terms", nargs="+")
    p.add_argument("--source")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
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
        if args.command != "stats" and args.command != "next-batch":
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
                result = precheck(db, root, args.limit)
            elif args.command == "save-summary":
                result = save_summary(db, args.video_id, json.loads(Path(args.file).read_text(encoding="utf-8")))
            elif args.command == "search":
                result = search(db, root, args.terms, args.source, args.limit)
                if not args.json:
                    for item in result["results"]:
                        print("{} | {}\n{}\n{}\n{}\n".format(item["title"], item["published_date"] or "未確認", item["url"], item["summary_head"], item["caption_context"]))
                    print(str(result["count"]) + " results (" + result["backend"] + ")")
                    return 0
            elif args.command == "export-md":
                result = export_md(db, root, args.source)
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
            return 0 if args.command != "precheck" or result["open"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
