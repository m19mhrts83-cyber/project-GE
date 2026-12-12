"""回答済み（answered）は判断済み（take）側に数え、見送り（ng）・回答不要（done）とは別の値。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jarvis_owner_decision_log as log  # noqa: E402
import jarvis_loopware_weekly as weekly  # noqa: E402


def test_answered_is_take_not_ng():
    assert log.outcome_of("answered") == "take"
    assert log.outcome_of("answered") != log.outcome_of("skipped")
    assert "answered" in weekly.TAKE_ACTIONS
