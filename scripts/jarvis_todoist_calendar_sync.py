#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Todoist → Google カレンダーの片方向同期（期限とラベル @cal の付いたタスクだけ）。

何をする物か:
  入力  Todoist の未完了タスクのうち、期限（due）があり、ラベル cal の付いた物（ラベル名は設定で変えられる）
  出力  Google カレンダーの予定。日付だけの期限は終日、時刻付きは開始から 60 分（長さは設定で変えられる）
        件名・期限が変われば予定を直し、完了・ラベル外し・期限の削除で候補から外れた予定は消す
  記録  .jarvis_state/todoist_calendar_sync.json（タスクと予定の対応。公開しない）
  予定の正本は Google カレンダーで、カレンダーから Todoist へは戻さない。AI は呼ばない。

使い方（リポの直下で。PyYAML と Google API の入った Python を使う）:
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_todoist_calendar_sync.py --check         # 設定の確認だけ
  "$PY" scripts/jarvis_todoist_calendar_sync.py                 # 予定を見るだけ（--dry-run と同じ）
  "$PY" scripts/jarvis_todoist_calendar_sync.py --json          # 同じ内容を JSON で
  "$PY" scripts/jarvis_todoist_calendar_sync.py --apply         # ★予定を作る・直す・消す
  "$PY" scripts/jarvis_todoist_calendar_sync.py --ensure-label  # ★Todoist にラベルが無ければ作る
  "$PY" scripts/jarvis_todoist_calendar_sync.py --auth          # Google の認可だけ（ブラウザを開く）

書き込みの有無:
  --check                    通信も書き込みもしない（token の期限切れまでは分からない）
  引数なし・--dry-run・--json  Todoist を読むだけ。カレンダーにはつながない
  --apply                    カレンダーと記録を書き換える。設定の enabled が false なら止まる（--force で通す）
  ★記録が無い所（別の checkout など）で --apply すると、同じ予定が二重にできる。いつも同じ場所で動かす
  ★記録が壊れている時は、二重に作らないように --apply を止める

設定（個別の値・秘密はリポに書かない）:
  config/todoist_projects.yaml の integrations.calendar_sync（enabled・due_label・default_duration_minutes・calendar_id）
  次は環境変数 → .env.jarvis_private の順に読む（名前の一覧は config/personal.example.env）:
  TODOIST_API_TOKEN               Todoist の token（必須）
  JARVIS_TODOIST_PROJECTS_CONFIG  上の YAML の場所（任意）
  JARVIS_TODOIST_CALENDAR_ID      書き込むカレンダーの ID（任意。YAML の calendar_id より優先。既定 primary）
  JARVIS_STATE_DIR                記録の置き場（任意。既定 リポの .jarvis_state）
  KURASHIFT_MAIL_TOKEN_DIR        token_calendar.json の置き場（任意。既定 リポの 215 のマニュアルフォルダ）
  GMAIL_CREDENTIALS_PATH          認可の時に使う OAuth の credentials.json（任意。既定 同上）
  GMAIL_ADMIN_EMAIL               認可の画面で選ぶ Google アカウント（任意。--auth の時だけ使う）
  JARVIS_TODOIST_CALENDAR_SYNC_DISABLE=1  何もせずに終わる（--check と --auth は動く）
  標準出力にはタスクの件名が出るので、公開の場所に貼らない。token の値は表示しない。

画面（ブラウザ）:
  使わない。API だけなので画面なしで動く。token が無い・更新できない時は、ブラウザを開かずに止まる。
  認可だけは本人の同意の画面が要る（--auth）。

定期実行: launchd の bucho-inbox-poll（15分ごと・Mac 起動中）が --apply で呼ぶ。画面ロック解除の時も同じ runner が1回走る。

終了コード:
  0 最後まで動いた／1 通信・認証の失敗、反映できない予定があった、--check で不足あり／2 設定・記録・引数の誤り

テスト: scripts/tests/test_jarvis_todoist_calendar_sync.py（ネット・本物の token なし）
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
YAML_PATH = REPO / "config" / "todoist_projects.yaml"
STATE_NAME = "todoist_calendar_sync.json"
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
TOKEN_NAME = "token_calendar.json"
DEFAULT_API = "https://api.todoist.com/api/v1"
JST = ZoneInfo("Asia/Tokyo")
SOURCE_TAG = "todoist_cal_sync"

TODOIST_TOKEN_ENV = "TODOIST_API_TOKEN"
CONFIG_ENV = "JARVIS_TODOIST_PROJECTS_CONFIG"
CALENDAR_ENV = "JARVIS_TODOIST_CALENDAR_ID"
STATE_DIR_ENV = "JARVIS_STATE_DIR"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
CREDENTIALS_ENV = "GMAIL_CREDENTIALS_PATH"
ACCOUNT_ENV = "GMAIL_ADMIN_EMAIL"
DISABLE_ENV = "JARVIS_TODOIST_CALENDAR_SYNC_DISABLE"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402


class SetupError(Exception):
    """設定・記録が原因で進めない。文面に秘密の値を入れない。"""


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def _path_setting(name: str, default: Path) -> Path:
    raw = setting(name)
    return Path(raw).expanduser() if raw else default


def config_path() -> Path:
    return _path_setting(CONFIG_ENV, YAML_PATH)


def state_path() -> Path:
    return _path_setting(STATE_DIR_ENV, REPO / ".jarvis_state") / STATE_NAME


def token_path() -> Path:
    return _path_setting(TOKEN_DIR_ENV, MANUAL) / TOKEN_NAME


def credentials_path() -> Path:
    return _path_setting(CREDENTIALS_ENV, MANUAL / "credentials.json")


def _load_yaml() -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError as exc:
        raise SetupError("PyYAML が必要です") from exc
    path = config_path()
    if not path.is_file():
        raise SetupError(f"設定がありません: {path.name}（場所は {CONFIG_ENV} で変えられる）")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise SetupError(f"設定を読めません: {path.name}（YAML の書き方）") from exc
    if not isinstance(data, dict):
        raise SetupError(f"設定の形が違います: {path.name}")
    return data


def _cal_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    integ = cfg.get("integrations") or {}
    cal = integ.get("calendar_sync") or {}
    return dict(cal) if isinstance(cal, dict) else {}


def load_options(cfg: dict[str, Any]) -> dict[str, Any]:
    cal = _cal_cfg(cfg)
    try:
        duration = int(cal.get("default_duration_minutes") or 60)
    except (TypeError, ValueError):
        duration = 0
    if duration <= 0:
        raise SetupError("default_duration_minutes は 1 以上の整数で書いてください")
    return {
        "enabled": bool(cal.get("enabled")),
        "label": str(cal.get("due_label") or "cal").strip() or "cal",
        "duration_min": duration,
        "calendar_id": setting(CALENDAR_ENV) or str(cal.get("calendar_id") or "").strip() or "primary",
    }


def _token() -> str:
    tok = setting(TODOIST_TOKEN_ENV)
    if not tok:
        raise SetupError(f"{TODOIST_TOKEN_ENV} 未設定")
    return tok


def _api_base(cfg: dict[str, Any]) -> str:
    return str(cfg.get("api_base") or DEFAULT_API).rstrip("/")


def _todoist_req(
    method: str,
    path: str,
    *,
    cfg: dict[str, Any],
    body: dict[str, Any] | None = None,
) -> Any:
    url = f"{_api_base(cfg)}{path}"
    data = None
    headers = {
        "Authorization": f"Bearer {_token()}",
        "Accept": "application/json",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            raw = r.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Todoist {method} {path.partition('?')[0]}: HTTP {e.code}") from e
    except (OSError, ValueError) as e:
        raise RuntimeError(f"Todoist {method} {path.partition('?')[0]}: {type(e).__name__}") from e


def _paginate(path: str, *, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """全ページを読む。形の違う応答は失敗にする（0件と取り違えると、今ある予定を全部消してしまう）。"""
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q = path
        if cursor:
            sep = "&" if "?" in path else "?"
            q = f"{path}{sep}cursor={urllib.parse.quote(cursor)}"
        data = _todoist_req("GET", q, cfg=cfg)
        rows = data.get("results") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise RuntimeError(f"Todoist GET {path}: 応答の形が違います")
        out.extend(x for x in rows if isinstance(x, dict))
        cursor = data.get("next_cursor") if isinstance(data, dict) else None
        if not cursor:
            return out


def _load_state() -> dict[str, Any]:
    """タスクと予定の対応。無ければ空。壊れていたら止まる（空と扱うと予定が二重にできる）。"""
    path = state_path()
    if not path.exists():
        return {"version": 1, "mappings": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SetupError(f"記録を読めません: {path.name}（直すか、控えから戻す）") from exc
    mappings = data.setdefault("mappings", {}) if isinstance(data, dict) else None
    if not isinstance(mappings, dict) or not all(isinstance(m, dict) for m in mappings.values()):
        raise SetupError(f"記録の形が違います: {path.name}（直すか、控えから戻す）")
    data.setdefault("version", 1)
    return data


def _save_state(state: dict[str, Any]) -> None:
    """途中で止まっても前の記録が残るように、別名で書いてから入れ替える。"""
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = datetime.now(JST).isoformat(timespec="seconds")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _ensure_label(cfg: dict[str, Any], name: str) -> None:
    existing = {str(x.get("name")) for x in _paginate("/labels", cfg=cfg)}
    if name in existing:
        print(f"label ok: @{name}")
        return
    _todoist_req("POST", "/labels", cfg=cfg, body={"name": name})
    print(f"label created: @{name}")


def _parse_due(due: dict[str, Any] | None) -> tuple[datetime | None, bool]:
    """Returns (start_dt_or_midnight, is_all_day)."""
    if not isinstance(due, dict):
        return None, True
    raw = str(due.get("date") or "").strip()
    if not raw:
        return None, True
    # datetime: 2026-09-23T18:00:00 or with Z
    if "T" in raw:
        cleaned = raw.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(cleaned)
        except ValueError:
            return None, True
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        else:
            dt = dt.astimezone(JST)
        return dt, False
    try:
        d = date.fromisoformat(raw[:10])
    except ValueError:
        return None, True
    return datetime(d.year, d.month, d.day, tzinfo=JST), True


def _fingerprint(title: str, start: datetime, all_day: bool, duration_min: int) -> str:
    kind = "allday" if all_day else f"timed:{duration_min}"
    return f"{start.isoformat()}|{kind}|{title}"


def _event_body(
    *,
    title: str,
    start: datetime,
    all_day: bool,
    duration_min: int,
    task_id: str,
    task_url: str,
) -> dict[str, Any]:
    desc = (
        f"[Jarvis] Todoist @cal 同期\n"
        f"task: {task_url}\n"
        f"id: {task_id}\n"
        f"source: {SOURCE_TAG}"
    )
    body: dict[str, Any] = {
        "summary": title,
        "description": desc,
        "extendedProperties": {
            "private": {
                "jarvis_todoist_task_id": task_id,
                "jarvis_source": SOURCE_TAG,
            }
        },
    }
    if all_day:
        d0 = start.date()
        d1 = d0 + timedelta(days=1)
        body["start"] = {"date": d0.isoformat()}
        body["end"] = {"date": d1.isoformat()}
    else:
        end = start + timedelta(minutes=duration_min)
        body["start"] = {
            "dateTime": start.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "Asia/Tokyo",
        }
        body["end"] = {
            "dateTime": end.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "Asia/Tokyo",
        }
    return body


def _calendar_creds(*, allow_browser: bool) -> Any:
    if str(MANUAL) not in sys.path:
        sys.path.insert(0, str(MANUAL))
    import google_calendar_create as gcc  # type: ignore

    # 置き場は向こうのモジュールの定数なので、設定に合わせて差し替える
    gcc.TOKEN_PATH = token_path()
    gcc.CREDENTIALS_PATH = credentials_path()
    return gcc._load_credentials(
        login_hint=setting(ACCOUNT_ENV) or None,
        auth_console=False,
        allow_browser=allow_browser,
    )


def _calendar_service() -> Any:
    from googleapiclient.discovery import build

    return build("calendar", "v3", credentials=_calendar_creds(allow_browser=False), cache_discovery=False)


def _http_status(exc: Exception) -> int:
    return int(getattr(getattr(exc, "resp", None), "status", 0) or 0)


def _reason(exc: Exception) -> str:
    """例外の本文には接続先やカレンダーの ID が混ざるので、種類と番号だけ出す。"""
    status = _http_status(exc)
    return f"{type(exc).__name__}" + (f" HTTP {status}" if status else "")


def _candidates(cfg: dict[str, Any], label: str, duration_min: int) -> list[dict[str, Any]]:
    tasks = _paginate("/tasks", cfg=cfg)
    out: list[dict[str, Any]] = []
    for t in tasks:
        labs = [str(x) for x in (t.get("labels") or [])]
        if label not in labs:
            continue
        start, all_day = _parse_due(t.get("due") if isinstance(t.get("due"), dict) else None)
        if start is None:
            continue
        tid = str(t.get("id") or "")
        title = str(t.get("content") or "").strip() or "(無題)"
        url = f"https://app.todoist.com/app/task/{tid}"
        out.append(
            {
                "task_id": tid,
                "title": title,
                "url": url,
                "start": start,
                "all_day": all_day,
                "fingerprint": _fingerprint(title, start, all_day, duration_min),
                "body": _event_body(
                    title=title,
                    start=start,
                    all_day=all_day,
                    duration_min=duration_min,
                    task_id=tid,
                    task_url=url,
                ),
            }
        )
    out.sort(key=lambda x: (x["start"], x["title"]))
    return out


def check() -> int:
    """設定の確認だけ。通信も書き込みもしない。値は出さない。"""
    problems: list[str] = []
    print("設定の確認（通信・書き込みなし）")
    try:
        opts = load_options(_load_yaml())
        print(f"- 設定 OK: {config_path().name}（@{opts['label']}・時刻付きは {opts['duration_min']} 分）")
        print(f"- --apply: {'動く' if opts['enabled'] else '止めてある（enabled: false）'}")
        print(f"- カレンダー: {_calendar_label(opts['calendar_id'])}")
    except SetupError as exc:
        problems.append(str(exc))
    if setting(TODOIST_TOKEN_ENV):
        print(f"- {TODOIST_TOKEN_ENV}: あり")
    else:
        problems.append(f"{TODOIST_TOKEN_ENV} 未設定")
    if token_path().is_file():
        print(f"- {TOKEN_NAME}: あり")
    else:
        problems.append(f"{TOKEN_NAME} がありません（--auth で認可する。置き場は {TOKEN_DIR_ENV}）")
    try:
        found = state_path().exists()
        count = len(_load_state()["mappings"])
        print(f"- 記録: {f'{count}件' if found else 'まだ無い（初回の --apply で作る）'}")
    except SetupError as exc:
        problems.append(str(exc))
    for module in ("googleapiclient", "google_auth_oauthlib"):
        if importlib.util.find_spec(module) is None:
            problems.append(f"Python に {module} が入っていません")
    if setting(DISABLE_ENV) == "1":
        print(f"- 停止中: {DISABLE_ENV}=1")
    for p in problems:
        print(f"- 不足: {p}")
    print("結果: " + ("不足あり" if problems else "OK"))
    return 1 if problems else 0


def _calendar_label(calendar_id: str) -> str:
    return "既定のカレンダー（primary）" if calendar_id == "primary" else "設定したカレンダー"


def _apply(
    service: Any,
    *,
    calendar_id: str,
    cands: list[dict[str, Any]],
    stale_ids: list[str],
    state: dict[str, Any],
) -> tuple[dict[str, int], list[str]]:
    """予定を作る・直す・消す。1件ごとに記録し、途中で止まっても二重に作らない。"""
    mappings = state["mappings"]
    counts = {"created": 0, "updated": 0, "deleted": 0, "skipped": 0}
    failures: list[str] = []
    for c in cands:
        prev = mappings.get(c["task_id"]) or {}
        event_id = str(prev.get("event_id") or "")
        if event_id and prev.get("fingerprint") == c["fingerprint"]:
            counts["skipped"] += 1
            continue
        try:
            if event_id:
                req = service.events().patch(calendarId=calendar_id, eventId=event_id, body=c["body"])
            else:
                req = service.events().insert(calendarId=calendar_id, body=c["body"])
            ev = req.execute()
        except Exception as exc:  # noqa: BLE001 1件の失敗で残りを止めない
            failures.append(f"  ! fail {c['task_id']}: {_reason(exc)}")
            continue
        counts["updated" if event_id else "created"] += 1
        mappings[c["task_id"]] = {
            "event_id": ev.get("id"),
            "fingerprint": c["fingerprint"],
            "html_link": ev.get("htmlLink") or "",
            "title": c["title"],
            "synced_at": datetime.now(JST).isoformat(timespec="seconds"),
        }
        _save_state(state)

    for tid in stale_ids:
        event_id = str(mappings[tid].get("event_id") or "")
        if event_id:
            try:
                service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
                counts["deleted"] += 1
            except Exception as exc:  # noqa: BLE001
                if _http_status(exc) not in (404, 410):  # 既に消えている時だけ記録を外す。ほかは次回やり直す
                    failures.append(f"  ! delete fail {tid}: {_reason(exc)}（次回やり直す）")
                    continue
        mappings.pop(tid)
        _save_state(state)
    return counts, failures


def run(args: argparse.Namespace) -> int:
    cfg = _load_yaml()
    opts = load_options(cfg)
    label = opts["label"]
    if args.apply and not opts["enabled"] and not args.force:
        raise SetupError("calendar_sync.enabled が false。yaml を true にするか --force")
    state = _load_state()
    mappings = state["mappings"]

    if args.ensure_label:
        _ensure_label(cfg, label)
    cands = _candidates(cfg, label, opts["duration_min"])
    cand_ids = {c["task_id"] for c in cands}
    stale_ids = [tid for tid in mappings if tid not in cand_ids]

    if args.json:
        print(
            json.dumps(
                {
                    "mode": "dry-run",
                    "candidates": [
                        {
                            "task_id": c["task_id"],
                            "title": c["title"],
                            "start": c["start"].isoformat(),
                            "all_day": c["all_day"],
                            "url": c["url"],
                        }
                        for c in cands
                    ],
                    "stale": stale_ids,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    lines = [
        f"📎 Todoist Calendar同期（due + @{label}）",
        f"- mode: {'APPLY' if args.apply else 'DRY-RUN'}",
        f"- enabled: {opts['enabled']}",
        f"- calendar: {_calendar_label(opts['calendar_id'])}",
        f"- 候補: {len(cands)}件",
    ]
    for c in cands:
        kind = "終日" if c["all_day"] else c["start"].strftime("%H:%M")
        day = c["start"].strftime("%Y-%m-%d")
        mapped = mappings.get(c["task_id"]) or {}
        status = "update" if mapped else "create"
        if mapped and mapped.get("fingerprint") == c["fingerprint"]:
            status = "ok"
        lines.append(f"  · [{status}] {day} {kind} — {c['title'][:60]}")
        lines.append(f"    {c['url']}")
    if stale_ids:
        lines.append(f"- 削除候補（@{label}外/完了等）: {len(stale_ids)}件")
        lines.extend(f"  · delete event for task {tid}" for tid in stale_ids[:10])

    if not args.apply:
        lines.append("- 実行するとき: --apply（yaml enabled:true または --force）")
        print("\n".join(lines))
        return 0

    print("\n".join(lines))
    try:
        service = _calendar_service()
    except PermissionError:
        print(f"ERROR: {TOKEN_NAME} が無いか更新できません（--auth で認可し直す）", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: Calendar 認証失敗: {_reason(exc)}", file=sys.stderr)
        return 1

    counts, failures = _apply(
        service, calendar_id=opts["calendar_id"], cands=cands, stale_ids=stale_ids, state=state
    )
    state["last_run_at"] = datetime.now(JST).isoformat(timespec="seconds")
    state["last_counts"] = {**counts, "candidates": len(cands)}
    _save_state(state)
    for line in failures:
        print(line)
    print(
        f"- 結果: create={counts['created']} update={counts['updated']} "
        f"delete={counts['deleted']} skip={counts['skipped']} fail={len(failures)}"
    )
    print(f"- state: {STATE_NAME}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Todoist @cal → Google カレンダー同期")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="設定の確認だけ（通信・書き込みなし）")
    mode.add_argument("--dry-run", action="store_true", help="変更せず候補だけ表示（既定）")
    mode.add_argument("--json", action="store_true", help="候補を JSON で表示（変更しない）")
    mode.add_argument("--apply", action="store_true", help="作成／更新／削除を実行")
    mode.add_argument("--auth", action="store_true", help="Google の認可だけ（ブラウザを開く）")
    ap.add_argument("--force", action="store_true", help="yaml enabled=false でも apply 可")
    ap.add_argument("--ensure-label", action="store_true", help="ラベルが無ければ Todoist に作成")
    args = ap.parse_args(argv)
    if args.ensure_label and (args.check or args.auth or args.json):
        ap.error("--ensure-label は --check・--auth・--json と一緒に使えません")

    if args.check:
        return check()
    if args.auth:
        try:
            _calendar_creds(allow_browser=True)
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR: 認可できません: {_reason(exc)}（credentials.json の場所は {CREDENTIALS_ENV}）", file=sys.stderr)
            return 1
        print("認可 OK")
        return 0
    if setting(DISABLE_ENV) == "1":
        print(f"📎 Todoist Calendar同期\n- 停止: {DISABLE_ENV}=1")
        return 0
    try:
        return run(args)
    except SetupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
