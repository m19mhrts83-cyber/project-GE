"""One replaceable, pure gate. There is deliberately no AI execution command.

Snapshot contract: checked_at, engines.{name}.{available, weekly.{used_percent,
reset_at}, short.{used_percent,reset_at}}. The shared precheck can replace only
check_ai_window once its contract is settled; never call YouTube's whole precheck.
"""
from datetime import datetime

from .model import finite, stamp


def check_ai_window(now, usage_snapshot, pending_count):
    result = dict(open=False, engine=None, checked_at=None, reset_at=None,
                  remaining_percent=None, reason="invalid_or_closed", policy_version="earnings-gate-v1")
    try:
        result["checked_at"] = stamp(now.isoformat())
        checked = datetime.fromisoformat(stamp(usage_snapshot["checked_at"]))
        age = (now - checked).total_seconds()
        if not 0 <= age <= 900 or not isinstance(pending_count, int) or pending_count <= 0:
            return result
        candidates = []
        for engine, threshold in (("claude", 95), ("codex", 90)):
            item = usage_snapshot.get("engines", {}).get(engine, {})
            if item.get("available") is not True or item.get("error") or item.get("limited"):
                continue
            week, short = item["weekly"], item["short"]
            if not all(finite(v) and 0 <= v <= 100 for v in (week["used_percent"], short["used_percent"])):
                continue
            reset = datetime.fromisoformat(stamp(week["reset_at"]))
            short_reset = datetime.fromisoformat(stamp(short["reset_at"]))
            delta = (reset - now).total_seconds()
            if 0 < delta < 86400 and week["used_percent"] < threshold and short["used_percent"] < 90 and short_reset > now:
                candidates.append((delta, engine, week, reset))
        if candidates:
            _, engine, week, reset = min(candidates)
            result.update(open=True, engine=engine, reset_at=stamp(reset.isoformat()),
                          remaining_percent=100 - week["used_percent"], reason="eligible_weekly_spare_window")
    except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
        pass
    return result
