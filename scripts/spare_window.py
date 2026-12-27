#!/usr/bin/env python3
"""余り枠の共通の窓（AI を呼ばない）。

`status --engine claude|codex [--json]`: 週枠の回復に向けた「余り枠の窓」が開いているかを返す。
開いていれば exit 0、閉じていれば exit 1。

窓の開き方:
  開始 = min(回復時刻 − 幅, 回復日の 0:00 JST)  ※最低線＝回復の前夜 0:00 より遅くは開かない
  終了 = 回復時刻。使用率が上限（claude 95%・codex 90%）以上なら閉じる。
幅は ~/.jarvis_state/spare_window/config.json（既定 24 時間）。

改善ループ: status のたびに回復時刻が前回から進んでいたら（＝回復が起きた）、直前に見えた使用率を
history.jsonl に残し、幅を自動調整する。
  最後の使用率 < 93% → +6 時間（上限 72）／回復の3時間以上前に上限へ届いた → −3 時間（下限は最低線）。
秘密・取引先名などは扱わない。状態はすべてリポの外（~/.jarvis_state/spare_window/）。
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
ENGINES = ("claude", "codex")
DEFAULT_MAX_USED = {"claude": 95.0, "codex": 90.0}
DEFAULT_WIDTH_HOURS = 24.0
MAX_WIDTH_HOURS = 72.0
UNDERUSED_BELOW = 93.0   # 回復時の最後の使用率がこれ未満なら窓を広げる
WIDEN_STEP_HOURS = 6.0
NARROW_STEP_HOURS = 3.0
CAP_EARLY_HOURS = 3.0    # 回復のこれ以上前に上限へ届いたら窓を狭める
RECOVERY_JUMP_SECONDS = 3600  # 回復時刻がこれ以上進んだら「回復が起きた」
MAX_AGE_MIN = 15
USAGE_BIN = Path.home() / ".local/bin/ai-usage"


def state_dir():
    return Path(os.environ.get("SPARE_WINDOW_DIR", str(Path.home() / ".jarvis_state/spare_window"))).expanduser()


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_usage(raw, reference):
    """ai-usage --json を優先し、日本語の表示形式も読む。engine ごとに (parsed, errors)。"""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    parsed, errors = {}, {}
    for engine in ENGINES:
        try:
            if isinstance(data, dict):
                item = data[engine]
                if not isinstance(item, dict):
                    raise ValueError("usage JSON item unrecognized")
                if item.get("error") or item.get("limited") or item.get("live_error"):
                    raise ValueError("usage unavailable or limited")
                age = item.get("age_min")
                if not finite_number(age) or not 0 <= age <= MAX_AGE_MIN:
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
                if age and int(age[1]) > MAX_AGE_MIN:
                    raise ValueError("usage snapshot stale")
                used = float(match[1])
                local = reference.astimezone(JST)
                candidates = [datetime(year, *map(int, match.groups()[1:]), tzinfo=JST)
                              for year in (local.year - 1, local.year, local.year + 1)]
                reset = min(candidates, key=lambda date: abs((date - local).total_seconds()))
            else:
                raise ValueError("usage JSON shape unrecognized")
            if not finite_number(used) or not 0 <= used <= 100:
                raise ValueError("invalid usage percent")
            parsed[engine] = {"used_percent": float(used), "reset_at": reset.astimezone(timezone.utc).isoformat()}
        except (ValueError, KeyError, TypeError, OverflowError, OSError) as exc:
            errors[engine] = str(exc)
    return parsed, errors


def read_usage(timeout=10):
    result = subprocess.run([str(USAGE_BIN), "--json"], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise ValueError("ai-usage failed with exit " + str(result.returncode))
    return result.stdout


# ---- 状態ファイル ----------------------------------------------------------

def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=str(path.parent), delete=False, encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        temporary = Path(handle.name)
    temporary.replace(path)


def load_config(root):
    config = read_json(root / "config.json", {})
    if not isinstance(config, dict):
        config = {}
    widths = config.get("width_hours", DEFAULT_WIDTH_HOURS)
    if not isinstance(widths, dict):
        widths = {engine: widths for engine in ENGINES}
    clean = {}
    for engine in ENGINES:
        value = widths.get(engine, DEFAULT_WIDTH_HOURS)
        clean[engine] = float(value) if finite_number(value) and value > 0 else DEFAULT_WIDTH_HOURS
    maxima = config.get("max_used_percent", {})
    maxima = maxima if isinstance(maxima, dict) else {}
    return {"width_hours": clean,
            "max_used_percent": {e: float(maxima[e]) if finite_number(maxima.get(e)) and 0 < maxima[e] <= 100
                                 else DEFAULT_MAX_USED[e] for e in ENGINES}}


# ---- 窓の計算 --------------------------------------------------------------

def floor_hours(reset):
    """最低線: 回復時刻の日付の 0:00（JST）から回復までの時間。"""
    local = reset.astimezone(JST)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return (local - midnight).total_seconds() / 3600


def window_open_time(reset, width_hours):
    local = reset.astimezone(JST)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return min(reset - timedelta(hours=width_hours), midnight)


def adjust_width(width, last_used, cap_hit_at, reset, floor):
    """回復が起きた時の幅の調整。(新しい幅, 理由) を返す。"""
    if cap_hit_at is not None and (reset - cap_hit_at).total_seconds() >= CAP_EARLY_HOURS * 3600:
        new = max(width - NARROW_STEP_HOURS, floor)
        return new, "cap_hit_early: 回復の3時間以上前に上限へ届いたので窓を狭める"
    if last_used < UNDERUSED_BELOW:
        new = min(width + WIDEN_STEP_HOURS, MAX_WIDTH_HOURS)
        return new, "underused: 最後の使用率が{:g}%未満だったので窓を広げる".format(UNDERUSED_BELOW)
    return width, "kept: 使い切れた（調整なし）"


def record_cycle(root, engine, item, now, max_used, config):
    """status のたびの記録。回復が起きていれば history を書き、幅を調整する。"""
    seen_path = root / "last_seen.json"
    seen = read_json(seen_path, {})
    prev = seen.get(engine) if isinstance(seen, dict) else None
    reset = datetime.fromisoformat(item["reset_at"])
    adjustment = None
    if isinstance(prev, dict) and finite_number(prev.get("reset_ts")) and finite_number(prev.get("used_percent")):
        old_reset = datetime.fromtimestamp(prev["reset_ts"], timezone.utc)
        if (reset - old_reset).total_seconds() >= RECOVERY_JUMP_SECONDS:
            width = config["width_hours"][engine]
            cap_hit = prev.get("cap_hit_at")
            cap_hit_at = datetime.fromisoformat(cap_hit) if isinstance(cap_hit, str) else None
            new_width, why = adjust_width(width, prev["used_percent"], cap_hit_at, old_reset, floor_hours(old_reset))
            line = {"recorded_at": now.isoformat(), "engine": engine, "recovered_reset_at": old_reset.isoformat(),
                    "last_used_percent": prev["used_percent"], "width_hours": width,
                    "new_width_hours": new_width, "reason": why}
            with (root / "history.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
            if new_width != width:
                config["width_hours"][engine] = new_width
                stored = read_json(root / "config.json", {})
                stored = stored if isinstance(stored, dict) else {}
                stored_widths = stored.get("width_hours")
                stored_widths = stored_widths if isinstance(stored_widths, dict) else {}
                stored_widths.update(config["width_hours"])
                stored["width_hours"] = stored_widths
                write_json(root / "config.json", stored)
            adjustment = line
            prev = None  # 新しい周期として数え直す
    cap_hit_at = prev.get("cap_hit_at") if isinstance(prev, dict) else None
    if item["used_percent"] >= max_used and not cap_hit_at:
        cap_hit_at = now.isoformat()
    entry = {"reset_ts": reset.timestamp(), "used_percent": item["used_percent"], "seen_at": now.isoformat()}
    if cap_hit_at:
        entry["cap_hit_at"] = cap_hit_at
    if not isinstance(seen, dict):
        seen = {}
    seen[engine] = entry
    write_json(seen_path, seen)
    return adjustment


def evaluate(engine, raw, now=None, root=None, record=True, max_used=None):
    """窓の判定。AI を呼ばない。raw は ai-usage の出力。"""
    now = now or datetime.now(timezone.utc)
    root = Path(root) if root else state_dir()
    config = load_config(root)
    maximum = max_used if max_used is not None else config["max_used_percent"][engine]
    result = {"engine": engine, "open": False, "max_used_percent": maximum,
              "width_hours": config["width_hours"][engine], "checked_at": now.isoformat()}
    parsed, errors = parse_usage(raw, now)
    if engine not in parsed:
        result["reason"] = "usage_unavailable: " + errors.get(engine, "unknown")
        return result
    item = parsed[engine]
    reset = datetime.fromisoformat(item["reset_at"])
    adjustment = None
    if record:
        try:
            adjustment = record_cycle(root, engine, item, now, maximum, config)
        except OSError as exc:
            result["record_error"] = str(exc)[:200]
        result["width_hours"] = config["width_hours"][engine]
    opens_at = window_open_time(reset, result["width_hours"])
    seconds = (reset - now).total_seconds()
    result.update(used_percent=item["used_percent"], remaining_percent=100 - item["used_percent"], reset_at=reset.astimezone(JST).isoformat(),
                  opens_at=opens_at.astimezone(JST).isoformat(), hours_to_reset=round(seconds / 3600, 2),
                  floor_hours=round(floor_hours(reset), 2),
                  effective_width_hours=round((reset - opens_at).total_seconds() / 3600, 2))
    if adjustment:
        result["adjusted"] = adjustment
    if seconds <= 0:
        result["reason"] = "reset_passed"
    elif now <= opens_at:  # ちょうど幅の境目は「切った」にならないので閉じたまま
        result["reason"] = "before_window"
    elif item["used_percent"] >= maximum:
        result["reason"] = "usage_at_or_above_cap"
    else:
        result.update(open=True, reason="window_open")
    # 週の判定・改善ループは従来どおり。短期枠は新鮮な JSON の値だけを使う。
    weekly_open = result["open"]
    short = {"open": False, "reason": "five_hour_unavailable"}
    try:
        snapshot = json.loads(raw)[engine]
        five = snapshot["five_hour"]
        used, reset_ts = five["used_percent"], five["resets_at_ts"]
        if not finite_number(used) or not 0 <= used <= 100 or not finite_number(reset_ts):
            raise ValueError("invalid five-hour usage")
        short_reset = datetime.fromtimestamp(reset_ts, timezone.utc)
        minutes = (short_reset - now).total_seconds() / 60
        short.update(used_percent=used, reset_at=short_reset.astimezone(JST).isoformat(),
                     minutes_to_reset=round(minutes, 2))
        if seconds <= 0:
            short["reason"] = "weekly_reset_passed"
        elif item["used_percent"] >= min(maximum, DEFAULT_MAX_USED[engine]):
            short["reason"] = "weekly_usage_at_or_above_cap"
        elif not 0 < minutes <= 60:
            short["reason"] = "outside_five_hour_window"
        elif used >= 50:
            short["reason"] = "five_hour_usage_at_or_above_cap"
        else:
            short.update(open=True, reason="five_hour_window_open")
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        pass
    sources = (["weekly"] if weekly_open else []) + (["five_hour"] if short["open"] else [])
    result.update(weekly_open=weekly_open, five_hour=short, open_windows=sources,
                  weekly_reason=result["reason"])
    if short["open"]:
        result.update(open=True, reason="window_open" if weekly_open else "five_hour_window_open")
    # 利用側が回復の近い順に選べるよう、週枠のフィールドは残し別名で出す。
    use_short = short["open"] and (not weekly_open or short_reset < reset)
    result["active_reset_at"] = short["reset_at"] if use_short else result["reset_at"]
    result["active_hours_to_reset"] = short["minutes_to_reset"] / 60 if use_short else result["hours_to_reset"]
    return result


def status(engine, now=None, root=None, record=True, max_used=None):
    try:
        raw = read_usage()
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return {"engine": engine, "open": False, "reason": "usage_unavailable: " + type(exc).__name__ + ": " + str(exc)[:200]}
    return evaluate(engine, raw, now=now, root=root, record=record, max_used=max_used)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("status")
    p.add_argument("--engine", required=True, choices=ENGINES)
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-record", action="store_true", help="履歴・幅の調整を書かない（見るだけ）")
    args = parser.parse_args(argv)
    result = status(args.engine, record=not args.no_record)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        head = "開" if result["open"] else "閉"
        if "hours_to_reset" in result:
            print("{} 窓{}（{}）回復まで{}時間・使用{:g}%／上限{:g}%・幅{:g}時間（開始{}）".format(
                args.engine, head, result["reason"] + ":" + "+".join(result.get("open_windows", [])), result["hours_to_reset"], result["used_percent"],
                result["max_used_percent"], result["effective_width_hours"], result["opens_at"][5:16].replace("T", " ")))
        else:
            print("{} 窓{}（{}）".format(args.engine, head, result["reason"]))
    return 0 if result["open"] else 1


if __name__ == "__main__":
    sys.exit(main())
