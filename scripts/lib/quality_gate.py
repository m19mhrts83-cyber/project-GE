"""Observe selected output rules. The caller retains ownership of every external action.

mode: off = no check, observe = record only, enforce = record, and the caller may withhold
its own action when the result is NG (the gate itself never acts)."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / "config/quality_gate.yaml"
EXIT_CODES = {"OK": 0, "要確認": 11, "NG": 10}
SEVERITY = {"OK": 0, "要確認": 1, "NG": 2}


@dataclass(frozen=True)
class Finding:
    rule_id: str
    status: str
    reason_code: str
    count: int


@dataclass(frozen=True)
class Result:
    employee: str
    outlet: str
    version: str
    target_id: str
    findings: tuple[Finding, ...]
    mode: str = "observe"

    @property
    def status(self) -> str:
        return max((f.status for f in self.findings), key=SEVERITY.__getitem__)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.status]


def _nonempty_draft(facts):
    if not facts["send_action"]:
        return "OK", "no_send_action", 0
    if facts["has_draft"]:
        return "OK", "draft_present", 1
    return "NG", "draft_empty", 0


def _readable_artifacts(facts, minimum):
    if type(minimum) is not int or minimum < 1:
        raise ValueError("invalid minimum")
    count = facts["readable_count"]
    required = facts["required"]
    if required is None:
        return "要確認", "requirement_unknown", count
    if not required:
        return "OK", "artifact_optional", count
    if count < minimum:
        return "NG", "artifact_missing", count
    return "OK", "artifact_present", count


CHECKS = {"nonempty_draft": _nonempty_draft, "readable_artifacts": _readable_artifacts}


@lru_cache(maxsize=1)
def _config():
    import yaml

    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def evaluate(employee: str, outlet: str, target_id: str, facts: dict) -> Result | None:
    """Only registered Python checks may run. A disabled outlet produces no observation."""
    version = "unknown"
    mode = "observe"
    try:
        config = _config()
        version = config["version"]
        policy = config["outlets"][outlet]
        if policy["employee"] != employee or policy["mode"] not in ("observe", "enforce", "off"):
            raise ValueError("invalid outlet")
        if policy["mode"] == "off":
            return None
        mode = policy["mode"]
        findings = tuple(
            Finding(rule["id"], *CHECKS[rule["check"]](facts, **rule["args"]))
            for rule in policy["rules"]
        )
        if not findings:
            raise ValueError("empty rules")
    except Exception:
        # An unavailable rule must not appear to pass, or interrupt the existing outlet.
        findings = (Finding("gate_config", "要確認", "evaluation_unavailable", 0),)
    return Result(employee, outlet, version, target_id, findings, mode)


def blocks_action(result: Result | None) -> bool:
    """True only for an enforce outlet whose result is NG. Unavailable rules (要確認) never block."""
    return result is not None and result.mode == "enforce" and result.status == "NG"


def observe(employee: str, outlet: str, target_id: str, facts: dict) -> Result | None:
    result = evaluate(employee, outlet, target_id, facts)
    if result is None:
        return None
    try:
        directory = Path(os.environ.get("JARVIS_QUALITY_GATE_DIR") or
                         Path.home() / ".jarvis_state" / "quality_gate")
        directory = directory / employee
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # One append per evaluation. Retry attempts remain visible without storing identifiers.
        record = [{"rule_id": f.rule_id, "status": f.status, "count": f.count}
                  for f in result.findings]
        line = json.dumps(record, ensure_ascii=False) + "\n"
        fd = os.open(directory / f"{date.today().isoformat()}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "ab") as stream:
            stream.write(line.encode("utf-8"))
    except OSError:
        print("quality_gate: observation log unavailable", file=sys.stderr)
    return result
