#!/usr/bin/env python3
"""Pull confirmed daily reviews into monthly notes in the local Obsidian Vault."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from jarvis_obsidian_vault_reader import VaultReadError, process_request

REPO = Path(__file__).resolve().parents[1]
VAULT = Path.home() / "Documents/500_Obsidian_r1"
RELATIVE_DIR = Path("01_Journaling/★Journal")
DEFAULT_API = "https://jarvis-dashboard-amber.vercel.app"
MAX_RESPONSE = 2 * 1024 * 1024
OGD_DATA_JSON = Path(".obsidian/plugins/google-drive-sync/data.json")
OGD_RETAG = Path(__file__).resolve().with_name("jarvis_obsidian_ogd_retag.py")
OGD_PULL = Path(__file__).resolve().with_name("jarvis_obsidian_ogd_pull.py")
OGD_STAMP = Path.home() / "Library/Logs/jarvis_obsidian_review/.ogd_upload_attempt"
OGD_RETRY_SECONDS = 15 * 60


class InboxError(RuntimeError):
    pass


def api_request(
    url: str,
    key: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            **({"Content-Type": "application/json"} if data is not None else {}),
            **(extra_headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except urllib.error.HTTPError as exc:
        raise InboxError(f"handoff API HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError) as exc:
        reason = getattr(exc, "reason", "timeout")
        raise InboxError(f"handoff API unavailable: {reason}") from None
    if len(raw) > MAX_RESPONSE:
        raise InboxError("handoff response too large")
    try:
        body = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise InboxError("handoff API returned invalid JSON") from None
    if not isinstance(body, dict) or body.get("ok") is False:
        raise InboxError("handoff API returned an error")
    return body


def safe_review(item: dict) -> tuple[str, str, str, str]:
    review_id = str(item.get("review_id") or "")
    if len(review_id) != 36 or any(c not in "0123456789abcdef-" for c in review_id.lower()):
        raise InboxError("invalid review id")
    try:
        review_date = date.fromisoformat(str(item.get("review_date") or ""))
    except ValueError:
        raise InboxError("invalid review date") from None
    raw_log = item.get("raw_log")
    tactical = item.get("tactical_review")
    if not isinstance(raw_log, str) or not raw_log.strip() or not isinstance(tactical, str) or not tactical.strip():
        raise InboxError("review payload is incomplete")
    if len(raw_log) > 180_000 or len(tactical) > 60_000:
        raise InboxError("review payload exceeds local limit")
    return review_id, review_date.isoformat(), raw_log, tactical


def note_contents(review_id: str, review_date: str, kind: str, body: str, peer: str) -> str:
    frontmatter = {
        "date": review_date,
        "type": f"daily_review_{kind}",
        "review_id": review_id,
        "peer_note": peer,
        "source": "ChatGPT daily review confirmation",
    }
    yaml = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in frontmatter.items())
    return f"---\n{yaml}\n---\n\n{body.rstrip()}\n"


def write_no_clobber(target: Path, content: str) -> None:
    if target.is_symlink():
        raise InboxError("refusing symlink target")
    encoded = content.encode("utf-8")
    if target.exists():
        if target.read_bytes() == encoded:
            return
        raise InboxError("a different note already exists at the destination")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(tmp, target)
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != encoded:
                raise InboxError("a different note already exists at the destination") from None
    finally:
        tmp.unlink(missing_ok=True)


def daily_note_contents(review_id: str, review_date: str, raw_log: str, tactical: str) -> str:
    frontmatter = {"date": review_date, "type": "daily_review", "review_id": review_id,
                   "source": "ChatGPT daily review confirmation"}
    yaml = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in frontmatter.items())
    # Preserve each submitted body, including its trailing whitespace.
    return (f"---\n{yaml}\n---\n\n# {review_date}\n\n## 生ログ\n\n"
            + raw_log + "\n\n## 戦術レビュー\n\n" + tactical + "\n")


def short_id(review_id: str) -> str:
    """Log label. Ids made in a row can share the first 8 characters, so the tail is shown too."""
    return f"{review_id[:8]}..{review_id[-4:]}"


def receipt_of(raw_log: str, tactical: str) -> str:
    """Same hash as receiptOf() in apps/jarvis-dashboard/lib/obsidianReviewStatus.ts."""
    return hashlib.sha256(f"{raw_log}\0{tactical}".encode("utf-8")).hexdigest()


def readback_sha256(path: Path, raw_chars: int) -> str | None:
    """Hash of the two bodies as they are on disk now. None when the note layout is not ours.

    raw_chars (from intake) splits the bodies, so headings inside them do not matter.
    """
    text = path.read_bytes().decode("utf-8")
    start, middle = "\n\n## 生ログ\n\n", "\n\n## 戦術レビュー\n\n"
    at = text.find(start)
    if at < 0:
        return None
    raw_from = at + len(start)
    raw_to = raw_from + raw_chars
    if text[raw_to:raw_to + len(middle)] != middle or not text.endswith("\n"):
        return None
    return receipt_of(text[raw_from:raw_to], text[raw_to + len(middle):-1])


def save_error_code(exc: Exception) -> str:
    text = str(exc)
    if "different note" in text:
        return "different_note_exists"
    if "check Drive" in text:
        return "drive_check_failed"
    return "readback_mismatch" if "readback" in text else "save_failed"


def notes_on_drive(paths: list[str]) -> set[str]:
    """Vault paths whose Drive copy has the same md5 as the Mac note (read-only check)."""
    if not paths:
        return set()
    try:
        done = subprocess.run([sys.executable, str(OGD_RETAG), "--dry-run", *paths], capture_output=True,
                              text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {line[2:].strip() for line in done.stdout.splitlines() if line.startswith("ok ")} & set(paths)


def report_drive(api: str, key: str, waiting: dict[str, list[str]], attempts: int = 3) -> None:
    """Tell the cloud which saved reviews are on Drive. Unconfirmed ones are checked again next poll."""
    left = {rid: paths for rid, paths in waiting.items() if paths}
    for attempt in range(attempts):
        found = notes_on_drive(sorted({p for paths in left.values() for p in paths}))
        for rid in [r for r, paths in left.items() if set(paths) <= found]:
            try:
                api_request(f"{api}/api/obsidian-review/inbox", key, method="POST",
                            payload={"review_id": rid, "drive_ok": True})
                print(f"Drive verified {short_id(rid)}")
            except InboxError as exc:
                print(f"Drive report failed {short_id(rid)}: {exc}", file=sys.stderr)
            del left[rid]
        if not left or attempt == attempts - 1:
            break
        time.sleep(3)
    for rid in left:
        print(f"Drive not verified yet {short_id(rid)}")


def pull_same_day_notes(review_date: str) -> None:
    """Bring an iPhone note for this day to the Mac first, so the review goes next to it, not over it.

    Without this the Mac does not know the iPhone note yet, and the upload would replace it on Drive.
    """
    prefix = (RELATIVE_DIR / review_date[:7] / review_date).as_posix()
    try:
        done = subprocess.run([sys.executable, str(OGD_PULL), "--prefix", prefix], capture_output=True,
                              text=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise InboxError("could not check Drive for a same-day note") from None
    # exit 1 with a summary line = the Mac copy is newer; both notes are known, so saving is safe.
    if not any(line.startswith("pulled=") for line in done.stdout.splitlines()):
        raise InboxError("could not check Drive for a same-day note")


def write_review(item: dict) -> list[str]:
    """Save one review. When the day already has a different note (iPhone note or another review),
    both are kept: this one goes to YYYY-MM-DD_2.md, _3.md ... (owner decision 2026-12-31)."""
    review_id, review_date, raw_log, tactical = safe_review(item)
    vault = VAULT.expanduser().resolve()
    if not vault.is_dir():
        raise InboxError("canonical Obsidian Vault is not present")
    relative = RELATIVE_DIR / review_date[:7] / f"{review_date}.md"
    directory = vault
    # Do not follow symlinks, even during directory creation.
    for part in relative.parent.parts:
        directory = directory / part
        if directory.is_symlink():
            raise InboxError("refusing symlink directory")
        directory.mkdir(exist_ok=True)
        if not directory.resolve().is_relative_to(vault):
            raise InboxError("review directory resolves outside the Vault")
    content = daily_note_contents(review_id, review_date, raw_log, tactical)
    for n in range(1, 10):
        name = relative.name if n == 1 else f"{review_date}_{n}.md"
        target = directory / name
        try:
            write_no_clobber(target, content)
        except InboxError as exc:
            if "different note" not in str(exc):
                raise
            if not target.is_symlink() and f'review_id: "{review_id}"'.encode() in target.read_bytes():
                raise  # this same review was saved here and edited since: do not make a second copy
            continue
        if target.is_symlink() or target.read_bytes() != content.encode("utf-8"):
            raise InboxError("local note verification failed")
        return [(relative.parent / name).as_posix()]
    raise InboxError("too many different notes for this date")


def monthly_notes_missing_from_ogd(vault: Path) -> list[str]:
    """Monthly review notes that the OGD plugin (iPhone Pull) does not know yet.

    The Mac rarely runs Obsidian, so the plugin's auto-push never sees these
    files. Drive for desktop's "My Mac" backup is a different tree that OGD
    cannot read (drive.file scope).
    """
    data = json.loads((vault / OGD_DATA_JSON).read_text(encoding="utf-8"))
    known = set((data.get("driveIdToPath") or {}).values())
    notes = sorted((vault / RELATIVE_DIR).glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*.md"))
    paths = [p.relative_to(vault).as_posix() for p in notes if p.is_file() and not p.is_symlink()]
    return [p for p in paths if p not in known]


def push_monthly_notes_to_ogd(force: bool) -> bool:
    """Upload missing monthly notes through the existing OGD retag helper. Never blocks saving."""
    vault = VAULT.expanduser().resolve()
    try:
        missing = monthly_notes_missing_from_ogd(vault)
    except (OSError, ValueError) as exc:
        print(f"OGD check failed: {type(exc).__name__}", file=sys.stderr)
        return False
    if not missing:
        return True
    try:
        recent = time.time() - OGD_STAMP.stat().st_mtime < OGD_RETRY_SECONDS
    except OSError:
        recent = False
    if recent and not force:
        return True
    OGD_STAMP.parent.mkdir(parents=True, exist_ok=True)
    OGD_STAMP.touch()
    try:
        done = subprocess.run([sys.executable, str(OGD_RETAG), "--create-only", *missing], capture_output=True,
                              text=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"OGD upload failed: {type(exc).__name__}", file=sys.stderr)
        return False
    if done.returncode != 0:
        print(f"OGD upload failed exit={done.returncode} pending={len(missing)}", file=sys.stderr)
        return False
    print(f"OGD upload ok {len(missing)} note(s): {', '.join(Path(p).name for p in missing)}")
    return True


def process_vault_read_requests(api: str, key: str, items: list) -> bool:
    """Serve only bounded read requests from the local Vault; never log query or excerpts."""
    if not isinstance(items, list):
        print("Vault read poll returned invalid item list", file=sys.stderr)
        return False
    ok = True
    for item in items:
        request_id = str(item.get("id") or "") if isinstance(item, dict) else "unknown"
        if not isinstance(item, dict):
            ok = False
            continue
        try:
            output = process_request(item)
            response_payload = {"request_id": request_id, "result": output}
        except VaultReadError as exc:
            response_payload = {"request_id": request_id, "error_code": str(exc)}
        except (OSError, ValueError):
            response_payload = {"request_id": request_id, "error_code": "read_failed"}
        try:
            api_request(
                f"{api}/api/obsidian-vault/inbox",
                key,
                method="POST",
                payload=response_payload,
            )
            print(f"Vault read {'completed' if 'result' in response_payload else 'failed'} {request_id[:8]}")
        except InboxError as exc:
            print(f"Vault read response failed {request_id[:8]}: {exc}", file=sys.stderr)
            ok = False
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="list pending review IDs without saving")
    parser.add_argument("--reads-only", action="store_true", help="serve Vault reads while holding all review writes and acknowledgements")
    parser.add_argument("--hold-date", action="append", default=[], type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="keep reviews for this date pending in the cloud queue (repeatable)")
    parser.add_argument("--no-ogd-push", action="store_true", help="skip uploading monthly notes for iPhone Pull")
    args = parser.parse_args()
    hold_dates = {d.isoformat() for d in args.hold_date}
    api = (os.environ.get("OBSIDIAN_REVIEW_INBOX_URL") or DEFAULT_API).rstrip("/")
    key = (os.environ.get("OBSIDIAN_REVIEW_POLL_KEY") or "").strip()
    read_key = (os.environ.get("OBSIDIAN_VAULT_POLL_KEY") or "").strip()
    if not key:
        print("OBSIDIAN_REVIEW_POLL_KEY is not configured", file=sys.stderr)
        return 2
    try:
        dry_query = "&dryRun=1" if args.dry_run else ""
        extra_headers = {"X-Obsidian-Vault-Poll-Key": read_key} if read_key else None
        result = api_request(
            f"{api}/api/obsidian-review/inbox?limit=5{dry_query}",
            key,
            extra_headers=extra_headers,
        )
    except InboxError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    items = result.get("items")
    if not isinstance(items, list):
        print("handoff API returned invalid item list", file=sys.stderr)
        return 1
    expired_count = result.get("expired_count")
    if isinstance(expired_count, int) and expired_count > 0:
        print(f"warning: {expired_count} pending review(s) expired before Mac delivery", file=sys.stderr)
    failed = False
    saved_any = False
    drive_waiting = {
        str(row["review_id"]): [p for p in row.get("saved_paths") or [] if isinstance(p, str)]
        for row in result.get("drive_pending") or [] if isinstance(row, dict) and row.get("review_id")
    }
    just_saved: set[str] = set()
    for item in items:
        review_id = str(item.get("review_id") or "") if isinstance(item, dict) else "unknown"
        if args.reads_only:
            print(f"review held {review_id[:8]}; reads-only mode")
            continue
        if isinstance(item, dict) and str(item.get("review_date") or "") in hold_dates:
            print(f"review held {review_id[:8]} {item.get('review_date')}; hold-date")
            continue
        try:
            if not isinstance(item, dict):
                raise InboxError("invalid inbox item")
            if args.dry_run:
                safe_review(item)
                print(f"pending {review_id[:8]} {item.get('review_date')}")
                continue
            if not args.no_ogd_push:
                pull_same_day_notes(safe_review(item)[1])
            paths = write_review(item)
            readback = readback_sha256(VAULT.expanduser().resolve() / paths[0], len(item["raw_log"]))
            if readback != receipt_of(item["raw_log"], item["tactical_review"]):
                raise InboxError("readback does not match the received review")
            api_request(
                f"{api}/api/obsidian-review/inbox",
                key,
                method="POST",
                payload={"review_id": review_id, "saved_paths": paths, "readback_sha256": readback},
            )
            saved_any = True
            drive_waiting[review_id] = paths
            just_saved.add(review_id)
            print(f"saved locally {short_id(review_id)} {item.get('review_date')}; readback ok; Drive upload follows")
        except (InboxError, OSError, ValueError) as exc:
            failed = True
            print(f"review {short_id(review_id)}: {exc}", file=sys.stderr)
            code = save_error_code(exc)
            if not args.dry_run and not str(exc).startswith("handoff ") and item.get("save_error") != code:
                try:
                    api_request(f"{api}/api/obsidian-review/inbox", key, method="POST",
                                payload={"review_id": review_id, "save_error": code})
                except InboxError as report_exc:
                    print(f"review {short_id(review_id)}: error report failed: {report_exc}", file=sys.stderr)
    if not args.dry_run and not args.reads_only and not args.no_ogd_push:
        if not push_monthly_notes_to_ogd(force=saved_any):
            failed = True
    if drive_waiting and not args.dry_run and not args.reads_only and not args.no_ogd_push:
        report_drive(api, key, drive_waiting, attempts=3 if just_saved else 1)
    read_items = result.get("vault_read_items") or []
    if read_key and not args.dry_run and not process_vault_read_requests(api, read_key, read_items):
        failed = True
    if isinstance(expired_count, int) and expired_count > 0:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
