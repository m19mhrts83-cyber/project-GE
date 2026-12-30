#!/usr/bin/env python3
"""715 家族会議週次係 — ネットワーク不要のスモークテスト。

  cd ~/git-repos && ~/selenium_env/venv/bin/python \
    docs/AIエージェントチーム/700_コーチング支援室/715_家族会議週次係/tests/test_weekly.py
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO / "scripts"))

import friday_family_meeting_weekly as f  # noqa: E402
import friday_notion_ops as n  # noqa: E402


class TestDates(unittest.TestCase):
    def test_latest_sunday_from_monday(self) -> None:
        self.assertEqual(f.latest_sunday(date(2026, 10, 19)), date(2026, 10, 18))

    def test_latest_sunday_from_sunday(self) -> None:
        self.assertEqual(f.latest_sunday(date(2026, 10, 25)), date(2026, 10, 25))

    def test_parse_date(self) -> None:
        self.assertEqual(f.parse_date("2026/10/18"), date(2026, 10, 18))
        self.assertEqual(f.parse_date("20261018"), date(2026, 10, 18))


class TestCorrection(unittest.TestCase):
    def test_aliases(self) -> None:
        out, used = f.correct_text("さあちゃんとまーくん", {"さあちゃん": "さわ", "まーくん": "たまき"})
        self.assertEqual(out, "さわとたまき")
        self.assertEqual(len(used), 2)

    def test_no_op(self) -> None:
        out, used = f.correct_text("そのまま", {"さあ": "さわ"})
        self.assertEqual(out, "そのまま")
        self.assertEqual(used, [])


class TestMeetingSelection(unittest.TestCase):
    def test_business_group_call_with_two_incidental_words_is_rejected(self) -> None:
        note = {"title": "神大家グルコン 12月"}
        shaped = {"title": note["title"], "summary": "家族の話題と勉強の話題が一度出た"}
        self.assertFalse(f._is_family_candidate(note, shaped))

    def test_explicit_family_meeting_title_is_selected(self) -> None:
        title = "受験準備と日程確認・試験当日の対応に関する家族会議"
        self.assertTrue(f._is_family_candidate({"title": title}, {"title": title, "summary": ""}))

    def test_neutral_title_can_be_selected_from_multiple_family_cues(self) -> None:
        title = "週末の確認"
        summary = "家族で試験の日程と子どもの宿題を相談した"
        self.assertTrue(f._is_family_candidate({"title": title}, {"title": title, "summary": summary}))

    def test_business_only_week_is_normal_zero_without_red_post(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        old_state, old_slack = f.STATE_PATH, f.slack
        f.STATE_PATH = tmp / "state.json"
        posts: list[tuple[str, str]] = []
        f.slack = lambda channel, message: posts.append((channel, message))
        heartbeats: list[tuple] = []
        try:
            with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb"}), \
                 patch.object(f, "find_meeting", side_effect=f.NoMeetingRecord("業務会のみ")), \
                 patch.object(f, "_heartbeat", side_effect=lambda *a, **k: heartbeats.append((a, k))):
                result = f.run(SimpleNamespace(date="2026-12-27", retry=False, meeting_id=None, dry_run=False))
            self.assertEqual(result, 0)
            self.assertEqual(posts, [])
            self.assertEqual(heartbeats[0][0][1:3], ("zero", "今週は家族会議なし"))
        finally:
            f.STATE_PATH, f.slack = old_state, old_slack

    def test_fetch_failure_still_posts_red_and_returns_one(self) -> None:
        import tempfile
        from contextlib import nullcontext

        tmp = Path(tempfile.mkdtemp())
        old_state, old_slack, old_lock = f.STATE_PATH, f.slack, f.lock
        f.STATE_PATH = tmp / "state.json"
        posts: list[tuple[str, str]] = []
        f.slack = lambda channel, message: posts.append((channel, message))
        f.lock = lambda _: nullcontext()
        try:
            with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb"}), \
                 patch.object(f, "find_meeting", side_effect=RuntimeError("Genspark fetch failed")):
                result = f.main(["--date", "2026-12-27"])
            self.assertEqual(result, 1)
            self.assertEqual([channel for channel, _ in posts], ["ops"])
        finally:
            f.STATE_PATH, f.slack, f.lock = old_state, old_slack, old_lock

    def test_retry_rejects_saved_business_id_but_explicit_id_is_kept(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        original_state = f.STATE_PATH
        f.STATE_PATH = tmp / "state.json"
        try:
            f.save_state({"version": 1, "dates": {"2026-12-27": {"status": "pending", "meeting_id": "saved"}}})
            business = {"id": "saved", "title": "神大家グルコン 12月", "summary": "家族と勉強"}
            calls: list[str] = []
            def get(args: list[str]) -> dict:
                mid = args[args.index("--task_id") + 1]
                calls.append(mid)
                return business | {"id": mid}
            with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb", "keyword": "家族会議", "aliases": {}, "window_start": 17, "window_end": 24}), \
                 patch.object(f.gsk, "run_gsk", side_effect=get), \
                 patch.object(f.gsk, "shape_get", side_effect=lambda raw, _: raw), \
                 patch.object(f, "find_meeting", side_effect=f.NoMeetingRecord("なし")), \
                 patch.object(f, "_heartbeat_skip"):
                result = f.run(SimpleNamespace(date="2026-12-27", retry=True, meeting_id=None, dry_run=False))
                self.assertEqual(result, 0)
                self.assertEqual(calls, ["saved"])
                self.assertNotIn("meeting_id", f.load_state()["dates"]["2026-12-27"])

            f.save_state({"version": 1, "dates": {"2026-12-27": {"status": "pending", "meeting_id": "saved"}}})
            calls.clear()
            with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb", "keyword": "家族会議", "aliases": {}, "window_start": 17, "window_end": 24}), \
                 patch.object(f.gsk, "run_gsk", side_effect=get), \
                 patch.object(f.gsk, "shape_get", side_effect=lambda raw, _: raw), \
                 patch.object(f, "build_minutes_md", return_value=(tmp / "minutes.md", "", [])), \
                 patch.object(f, "summary_for_notion", return_value=("", [])), \
                 patch.object(f.nops, "find_dated_child", return_value=None):
                result = f.run(SimpleNamespace(date="2026-12-27", retry=True, meeting_id="manual", dry_run=True))
                self.assertEqual(result, 0)
                self.assertEqual(calls, ["manual"])
        finally:
            f.STATE_PATH = original_state

    def _run_pipeline(self, tmp: Path, initial: dict, args: SimpleNamespace, shaped_by_id: dict):
        f.save_state({"version": 1, "dates": {"2026-12-27": initial}})
        source_calls: list[str] = []
        infographic_calls: list[str] = []
        image = tmp / "new-image.png"

        def generate(_target, _settings, meeting_id):
            infographic_calls.append(meeting_id)
            image.write_bytes(b"test image")
            return image

        with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb", "keyword": "家族会議", "aliases": {}, "window_start": 17, "window_end": 24}), \
             patch.object(f, "load_yaml", return_value={"automation": {"enabled": True}}), \
             patch.object(f.gsk, "run_gsk", side_effect=lambda cmd: {"id": cmd[cmd.index("--task_id") + 1]}), \
             patch.object(f.gsk, "shape_get", side_effect=lambda raw, _: shaped_by_id[raw["id"]]), \
             patch.object(f, "build_minutes_md", return_value=(tmp / "minutes.md", "", [])), \
             patch.object(f, "summary_for_notion", return_value=("", [])), \
             patch.object(f, "add_notebook_source", side_effect=lambda *_: source_calls.append("source")), \
             patch.object(f, "generate_infographic", side_effect=generate), \
             patch.object(f, "insert_into_notion", return_value={"have_info": True, "have_minutes": True, "inserted": 0, "page_url": "local"}), \
             patch.object(f, "slack"), patch.object(f, "_heartbeat_done"):
            result = f.run(args)
        return result, source_calls, infographic_calls

    def test_manual_meeting_switch_repeats_source_and_infographic(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        old_state = f.STATE_PATH
        f.STATE_PATH = tmp / "state.json"
        try:
            old_image = tmp / "old-image.png"
            old_image.write_bytes(b"old")
            initial = {"meeting_id": "business", "meeting_title": "業務会", "source_added": True,
                       "infographic_png": str(old_image), "notion": {"old": True},
                       "notion_inserted": True, "md_path": str(tmp / "old.md"), "status": "pending"}
            family = {"id": "family-next", "title": "家族会議", "summary": ""}
            result, source_calls, infographic_calls = self._run_pipeline(
                tmp, initial,
                SimpleNamespace(date="2026-12-27", retry=False, meeting_id="family-next", dry_run=False, skip_source=False, skip_infographic=False),
                {"family-next": family},
            )
            self.assertEqual(result, 0)
            self.assertEqual(source_calls, ["source"])
            self.assertEqual(infographic_calls, ["family-next"])
            self.assertEqual(f.load_state()["dates"]["2026-12-27"]["meeting_id"], "family-next")
        finally:
            f.STATE_PATH = old_state

    def test_cleared_saved_id_then_manual_meeting_repeats_progress(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        old_state = f.STATE_PATH
        f.STATE_PATH = tmp / "state.json"
        try:
            old_image = tmp / "old-image.png"
            old_image.write_bytes(b"old")
            f.save_state({"version": 1, "dates": {"2026-12-27": {
                "meeting_id": "business", "meeting_title": "業務会", "status": "pending",
                "source_added": True, "infographic_png": str(old_image), "notion": {"old": True},
                "notion_inserted": True, "md_path": str(tmp / "old.md"),
            }}})
            business = {"id": "business", "title": "神大家グルコン 12月", "summary": "家族と勉強"}
            with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb", "keyword": "家族会議"}), \
                 patch.object(f, "load_yaml", return_value={"automation": {"enabled": True}}), \
                 patch.object(f.gsk, "run_gsk", return_value={"id": "business"}), \
                 patch.object(f.gsk, "shape_get", return_value=business), \
                 patch.object(f, "find_meeting", side_effect=f.NoMeetingRecord("業務会のみ")), \
                 patch.object(f, "_heartbeat_skip"):
                self.assertEqual(f.run(SimpleNamespace(date="2026-12-27", retry=True, meeting_id=None, dry_run=False)), 0)
            cleared = f.load_state()["dates"]["2026-12-27"]
            self.assertNotIn("meeting_id", cleared)
            self.assertNotIn("source_added", cleared)
            self.assertNotIn("infographic_png", cleared)
            family = {"id": "family-next", "title": "家族会議", "summary": ""}
            result, source_calls, infographic_calls = self._run_pipeline(
                tmp, cleared,
                SimpleNamespace(date="2026-12-27", retry=False, meeting_id="family-next", dry_run=False, skip_source=False, skip_infographic=False),
                {"family-next": family},
            )
            self.assertEqual(result, 0)
            self.assertEqual(source_calls, ["source"])
            self.assertEqual(infographic_calls, ["family-next"])
        finally:
            f.STATE_PATH = old_state

    def test_retry_same_meeting_skips_completed_source_and_infographic(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        old_state = f.STATE_PATH
        f.STATE_PATH = tmp / "state.json"
        try:
            existing_image = tmp / "same-image.png"
            existing_image.write_bytes(b"existing")
            initial = {"meeting_id": "family-same", "meeting_title": "家族会議", "status": "pending",
                       "source_added": True, "infographic_png": str(existing_image)}
            family = {"id": "family-same", "title": "家族会議", "summary": ""}
            result, source_calls, infographic_calls = self._run_pipeline(
                tmp, initial,
                SimpleNamespace(date="2026-12-27", retry=True, meeting_id=None, dry_run=False, skip_source=False, skip_infographic=False),
                {"family-same": family},
            )
            self.assertEqual(result, 0)
            self.assertEqual(source_calls, [])
            self.assertEqual(infographic_calls, [])
        finally:
            f.STATE_PATH = old_state

    def test_detail_fetch_failure_without_candidate_is_red(self) -> None:
        from contextlib import nullcontext
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        old_state, old_slack, old_lock = f.STATE_PATH, f.slack, f.lock
        f.STATE_PATH = tmp / "state.json"
        posts: list[tuple[str, str]] = []
        f.slack = lambda channel, message: posts.append((channel, message))
        f.lock = lambda _: nullcontext()
        target = date(2026, 12, 27)
        notes = [{"id": "unavailable-detail", "title": "業務の集まり", "created_at": "2026-12-27T12:00:00Z"}]
        try:
            with patch.object(f, "settings", return_value={"hub_page_id": "hub", "notebook_url": "nb", "keyword": "家族会議", "aliases": {}, "window_start": 17, "window_end": 24}), \
                 patch.object(f, "load_yaml", return_value={"automation": {"enabled": True}}), \
                 patch.object(f.gsk, "run_gsk", side_effect=[{}, {}]), \
                 patch.object(f.gsk, "shape_list_or_search", return_value={"notes": notes}), \
                 patch.object(f.gsk, "shape_get", side_effect=SystemExit("get failed")):
                result = f.main(["--date", "2026-12-27"])
            self.assertEqual(result, 1)
            self.assertEqual([channel for channel, _ in posts], ["ops"])
            self.assertIn("詳細を", posts[0][1])
        finally:
            f.STATE_PATH, f.slack, f.lock = old_state, old_slack, old_lock

    def test_infographic_output_is_scoped_to_meeting_and_preserves_old_file(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        old_repo, old_drive_root = f.REPO, f.fmw.DRIVE_ROOT
        repo = tmp / "repo"
        repo.mkdir()
        (repo / "prompt.md").write_text("local prompt", encoding="utf-8")
        output = tmp / "folder" / "★アウトプット"
        output.mkdir(parents=True)
        old_file = output / "20261227_家族会議_週次インフォ.png"
        old_file.write_bytes(b"previous meeting")

        def fake_run(cmd, **_kwargs):
            stem = cmd[cmd.index("--output-name") + 1]
            (output / f"{stem}.png").write_bytes(b"new meeting")

        f.REPO, f.fmw.DRIVE_ROOT = repo, tmp
        try:
            with patch.object(f, "_run", side_effect=fake_run):
                result = f.generate_infographic(
                    date(2026, 12, 27), {"prompt_file": "prompt.md", "notebook_key": "family", "drive_folder": "folder"}, "family-next"
                )
            self.assertNotEqual(result, old_file)
            self.assertIn("家族会議_週次インフォ_", result.name)
            self.assertTrue(old_file.is_file())
        finally:
            f.REPO, f.fmw.DRIVE_ROOT = old_repo, old_drive_root


class TestBlocks(unittest.TestCase):
    def test_md_to_blocks(self) -> None:
        blocks = n.md_to_blocks("## 見出し\n- 箇条書き\n1. 番号\n\n段落")
        types = [b["type"] for b in blocks]
        self.assertEqual(types, ["heading_3", "bulleted_list_item", "numbered_list_item", "paragraph"])

    def test_bold(self) -> None:
        rt = n.rich_text("**太字**と通常")
        self.assertTrue(any((it.get("annotations") or {}).get("bold") for it in rt))

    def test_dated_title(self) -> None:
        m = n.DATED_TITLE_RE.match("(2026/10/18) 家族会議")
        self.assertIsNotNone(m)
        self.assertEqual(m.groups(), ("2026", "10", "18"))


# 2026-11-08 / 11-01 / 10-25 に実際に #ops へ出たエラー文
ERR_1108 = (
    "gsk meeting 失敗: [WARN] API token rejected (HTTP 401) — invalid or expired. "
    "Server-provided commands were NOT loaded; if the command you need is missing, run `gsk login` to re-authenticate.\n"
    "error: unknown command 'meeting'\n\nUsage: gsk [options] [command]\n\n"
    "Genspark Tool CLI - Search, crawl, analyze, and generate media\n\nOptions:\n  -v, --version  output the version number"
)
ERR_1101 = (
    "NotebookLM source failed exit=1: # 候補ボタン: /tmp/notebooklm_add_source/no_add_source_button.buttons.txt"
    " / # debug: /tmp/notebooklm_add_source/no_add_source_button.png / .html"
)
ERR_1025 = "Notion に (2026/10/25) のページがありません。 先に前週ページを複製して日付を変えてください。"


class TestFailureHandoff(unittest.TestCase):
    def test_auth_expired_needs_human(self) -> None:
        info = f.classify_failure(ERR_1108, date(2026, 11, 8))
        self.assertEqual(info["cause"], "Genspark の認証切れ")
        self.assertTrue(info["human"])
        self.assertIn("gsk login", info["action"])

    def test_credit_shortage_needs_human(self) -> None:
        for err in ("gsk meeting 失敗: クレジット不足です", "gsk meeting 失敗: Insufficient credits"):
            info = f.classify_failure(err, date(2026, 11, 8))
            self.assertIn("クレジット不足", info["cause"])
            self.assertTrue(info["human"])

    def test_page_missing_needs_human(self) -> None:
        info = f.classify_failure(ERR_1025, date(2026, 10, 25))
        self.assertTrue(info["human"])
        self.assertIn("(2026/10/25)", info["action"])

    def test_notebooklm_waits_for_retry(self) -> None:
        info = f.classify_failure(ERR_1101, date(2026, 11, 1))
        self.assertFalse(info["human"])
        self.assertIn("NotebookLM", info["cause"])

    def test_unknown(self) -> None:
        self.assertEqual(f.classify_failure("boom", date(2026, 11, 8))["cause"], "原因不明の失敗")

    def test_short_error_drops_cli_noise(self) -> None:
        out = f.short_error(ERR_1108)
        self.assertIn("HTTP 401", out)
        self.assertNotIn("Usage", out)
        self.assertNotIn("Options", out)
        self.assertLessEqual(len(out), 240)


class TestReportFailure(unittest.TestCase):
    """#ai-hub へは同じ原因で1回だけ。人の手当てが要るものは初回から。"""

    def setUp(self) -> None:
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        self.orig_state = f.STATE_PATH
        self.orig_slack = f.slack
        f.STATE_PATH = self.tmp / "state.json"
        self.posts: list[tuple[str, str]] = []
        f.slack = lambda ch, text: self.posts.append((ch, text))

    def tearDown(self) -> None:
        f.STATE_PATH = self.orig_state
        f.slack = self.orig_slack

    def channels(self) -> list[str]:
        return [ch for ch, _ in self.posts]

    def test_human_cause_escalates_once(self) -> None:
        d = date(2026, 11, 8)
        f.report_failure(d, ERR_1108, retry=False, stopped=True)
        f.report_failure(d, ERR_1108, retry=True, stopped=True)
        self.assertEqual(self.channels(), ["ops", "hub", "ops"])
        hub = self.posts[1][1]
        self.assertIn("【要手当て】715 家族会議週次 2026-11-08", hub)
        self.assertIn("715＝家族会議週次係", hub)
        self.assertIn("715＝家族会議週次係", self.posts[0][1])
        self.assertIn("番頭さん", hub)
        self.assertIn("ホーク", hub)
        state = f.load_state()["dates"]["2026-11-08"]
        self.assertEqual(state["status"], "pending")
        self.assertEqual(state["escalated_causes"], ["Genspark の認証切れ"])

    def test_machine_cause_waits_for_monday_retry(self) -> None:
        d = date(2026, 11, 1)
        f.report_failure(d, ERR_1101, retry=False)
        self.assertEqual(self.channels(), ["ops"])
        f.report_failure(d, ERR_1101, retry=True)
        self.assertEqual(self.channels(), ["ops", "ops", "hub"])


class WatchJobIdTest(unittest.TestCase):
    """心拍の定時ID が、定時の見張りの収集と上書き（config/schedule_watch.yaml）の ID と同じであること。"""

    def test_ids_match_collector_and_overrides(self) -> None:
        import re

        text = (REPO / "config" / "schedule_watch.yaml").read_text(encoding="utf-8")
        keys = set(re.findall(r'^\s*"(launchd:[^"]+)":', text, re.M))
        for retry, label in ((False, "friday.family-meeting-weekly"), (True, "friday.family-meeting-weekly-retry")):
            # 収集は「launchd:」＋ラベルから launchd_prefix を外した残り
            self.assertEqual(f.WATCH_JOB_IDS[retry], f"launchd:{label}")
            self.assertIn(f.WATCH_JOB_IDS[retry], keys)

    def test_skip_on_retry_also_settles_the_failed_sunday_run(self) -> None:
        for retry, want in ((False, [f.WATCH_JOB_IDS[False]]), (True, list(f.WATCH_JOB_IDS.values()))):
            calls: list[tuple] = []
            with patch.object(f, "_heartbeat", side_effect=lambda *a, **k: calls.append(a)):
                f._heartbeat_skip(retry)
            self.assertEqual([c[0] for c in calls], want)
            self.assertEqual({c[1] for c in calls}, {"zero"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
