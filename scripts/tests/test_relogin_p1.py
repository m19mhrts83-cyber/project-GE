#!/usr/bin/env python3
"""再ログイン P1（アイテム321）：1Password（エージェント保管庫）への保存・一報・移行。架空の値だけ。

実際の op・キーチェーン・Slack には触れない（偽の op・偽の通知）。
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_credential_migrate as mig  # noqa: E402
import jarvis_credential_store as store  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402

FAKE_PW = "Zq7!fake-pass-Word"
FAKE_TOKEN = "ops_fake_write_token_000"


class FakeOp:
    """op と security の代わり。保管庫の中身を辞書で持つ。"""

    def __init__(self, *, fail: str | None = None) -> None:
        self.items: dict[str, dict] = {}
        self.calls: list[list[str]] = []
        self.envs: list[dict | None] = []
        self.template_modes: list[int] = []
        self.template_paths: list[str] = []
        self.fail = fail

    def __call__(self, cmd, input=None, capture_output=True, text=True, env=None):  # noqa: A002
        self.calls.append(list(cmd))
        self.envs.append(env)
        res = mock.Mock(returncode=0, stdout="", stderr="")
        if cmd[0] == "security":
            res.stdout = FAKE_TOKEN + "\n"
            return res
        args = cmd[1:]
        if self.fail and args[0] == self.fail:
            res.returncode = 1
            res.stderr = f"[ERROR] boom {FAKE_PW}"
            return res
        if args[:2] == ["item", "list"]:
            res.stdout = json.dumps([{"title": t} for t in self.items])
        elif args[:2] == ["item", "get"] and "--fields" in args:
            title = args[2]
            label = args[args.index("--fields") + 1].split("=", 1)[1]
            fields = {f["label"]: f["value"] for f in (self.items.get(title) or {}).get("fields", [])}
            if label not in fields:
                res.returncode = 1
                res.stderr = f'"{label}" isn\'t a field in the "{title}" item'
            else:
                res.stdout = json.dumps({"id": label, "label": label, "value": fields[label]})
        elif args[:2] == ["item", "get"]:
            res.stdout = json.dumps(self.items[args[2]])
        elif args[:2] in (["item", "create"], ["item", "edit"]):
            path = args[args.index("--template") + 1]
            self.template_paths.append(path)
            self.template_modes.append(stat.S_IMODE(os.stat(path).st_mode))
            tpl = json.loads(Path(path).read_text(encoding="utf-8"))
            title = tpl["title"] if args[1] == "create" else args[2]
            self.items[title] = tpl
        return res


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ, {"JARVIS_RELOGIN_STATE_DIR": str(self.tmp), "USER": "tester"}
        )
        self._env.start()
        audit.clear_secrets()
        store.set_notifier(None)

    def tearDown(self) -> None:
        store.set_notifier(None)
        self._env.stop()
        self._tmp.cleanup()
        audit.clear_secrets()

    def audit_text(self) -> str:
        p = self.tmp / "relogin_audit.jsonl"
        return p.read_text(encoding="utf-8") if p.is_file() else ""


class OnePasswordBackendTest(_Tmp):
    def be(self, fake: FakeOp | None = None) -> tuple[store.OnePasswordBackend, FakeOp]:
        fake = fake or FakeOp()
        return store.OnePasswordBackend(runner=fake, vault="エージェント", op_bin="/usr/local/bin/op"), fake

    def test_create_then_edit_roundtrip(self) -> None:
        be, fake = self.be()
        self.assertIsNone(be.get("nomura_mochikabu", "password", "current"))
        be.set("nomura_mochikabu", "password", "current", "cur-VALUE")
        be.set("nomura_mochikabu", "password", "next", FAKE_PW)
        self.assertEqual(be.get("nomura_mochikabu", "password", "current"), "cur-VALUE")
        self.assertEqual(be.get("nomura_mochikabu", "password", "next"), FAKE_PW)
        self.assertEqual(list(fake.items), ["relogin_nomura_mochikabu"])
        labels = [f["label"] for f in fake.items["relogin_nomura_mochikabu"]["fields"]]
        self.assertEqual(labels, ["password_current", "password_next"])

    def test_value_never_on_argv_and_token_only_in_env(self) -> None:
        be, fake = self.be()
        be.set("nomura_mochikabu", "password", "next", FAKE_PW)
        be.get("nomura_mochikabu", "password", "next")
        for cmd in fake.calls:
            for part in cmd:
                self.assertNotIn(FAKE_PW, part)
                self.assertNotIn(FAKE_TOKEN, part)
        op_envs = [e for c, e in zip(fake.calls, fake.envs) if c[0] != "security"]
        self.assertTrue(op_envs)
        for e in op_envs:
            self.assertEqual(e["OP_SERVICE_ACCOUNT_TOKEN"], FAKE_TOKEN)
        # 書込み用の鍵（-rw）だけを読む
        sec = [c for c in fake.calls if c[0] == "security"]
        self.assertTrue(all("op-sa-jarvis-agents-rw" in c for c in sec))

    def test_template_file_is_0600_and_removed(self) -> None:
        be, fake = self.be()
        be.set("nomura_mochikabu", "password", "next", FAKE_PW)
        be.set("nomura_mochikabu", "password", "current", "x")
        self.assertEqual(set(fake.template_modes), {0o600})
        for p in fake.template_paths:
            self.assertFalse(Path(p).exists())

    def test_missing_field_is_none_but_read_failure_raises(self) -> None:
        be, fake = self.be()
        be.set("s", "password", "current", "v")
        self.assertIsNone(be.get("s", "password", "previous"))  # 欄なし＝無い
        bad, _ = self.be(FakeOp(fail="item"))
        bad._titles = lambda: {"relogin_s"}  # type: ignore[method-assign]
        with self.assertRaises(store.CredentialStoreError) as cm:
            bad.get("s", "password", "current")
        self.assertEqual(str(cm.exception), "op_read_failed")
        self.assertNotIn(FAKE_PW, str(cm.exception))

    def test_write_failure_has_no_stderr_leak(self) -> None:
        be, _ = self.be(FakeOp(fail="item"))
        with self.assertRaises(store.CredentialStoreError) as cm:
            be.set("s", "password", "next", FAKE_PW)
        self.assertNotIn(FAKE_PW, str(cm.exception))

    def test_token_missing(self) -> None:
        def runner(cmd, **kw):
            return mock.Mock(returncode=44, stdout="", stderr="")

        be = store.OnePasswordBackend(runner=runner, vault="v", op_bin="op")
        with self.assertRaises(store.CredentialStoreError) as cm:
            be.get("s", "password", "current")
        self.assertEqual(str(cm.exception), "op_write_token_missing")

    def test_delete_blanks_but_never_removes(self) -> None:
        be, fake = self.be()
        be.set("s", "password", "next", FAKE_PW)
        be.delete("s", "password", "next")
        self.assertIsNone(be.get("s", "password", "next"))
        item = fake.items["relogin_s"]
        self.assertEqual([f["value"] for f in item["fields"]], [""])  # 欄は残る
        self.assertFalse(any(c[1:3] in (["item", "delete"],) for c in fake.calls if c[0] != "security"))
        be.delete("s", "password", "current")  # 無い欄は何もしない

    def test_full_flow_on_1password_keeps_previous(self) -> None:
        be, fake = self.be()
        be.set("nomura_mochikabu", "password", "current", "old-VALUE")
        store.save_next("nomura_mochikabu", "password", FAKE_PW, run_id="r1", backend=be)
        self.assertEqual(store.read("nomura_mochikabu", "password", backend=be), "old-VALUE")
        store.promote("nomura_mochikabu", "password", run_id="r1", backend=be)
        self.assertEqual(store.read("nomura_mochikabu", "password", backend=be), FAKE_PW)
        self.assertEqual(store.read("nomura_mochikabu", "password", slot="previous", backend=be), "old-VALUE")
        self.assertFalse(store.exists("nomura_mochikabu", "password", slot="next", backend=be))
        text = self.audit_text()
        for v in (FAKE_PW, "old-VALUE", FAKE_TOKEN):
            self.assertNotIn(v, text)

    def test_registered_as_backend_name(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_CRED_BACKEND": "1password"}):
            self.assertEqual(store.default_backend().name, "1password")


class NoticeTest(_Tmp):
    def test_notice_after_save_and_promote_without_values(self) -> None:
        events: list[dict] = []
        store.set_notifier(events.append)
        fake = FakeOp()
        be = store.OnePasswordBackend(runner=fake, vault="v", op_bin="op")
        be.set("nomura_mochikabu", "password", "current", "old-VALUE")
        store.save_next("nomura_mochikabu", "password", FAKE_PW, run_id="r1", backend=be)
        store.promote("nomura_mochikabu", "password", run_id="r1", backend=be)
        self.assertEqual([e["event"] for e in events], ["save_next", "promote"])
        for e in events:
            self.assertEqual((e["site"], e["field"], e["store"]), ("nomura_mochikabu", "password", "1password"))
            self.assertRegex(e["time"], r"^\d\d/\d\d \d\d:\d\d$")
            self.assertNotIn(FAKE_PW, json.dumps(e))

    def test_notifier_failure_does_not_fail_save_and_is_audited(self) -> None:
        def boom(_e):
            raise RuntimeError("slack down")

        store.set_notifier(boom)
        be = store.OnePasswordBackend(runner=FakeOp(), vault="v", op_bin="op")
        store.save_next("s", "password", FAKE_PW, backend=be)  # 例外にならない
        self.assertIn('"cred_notice"', self.audit_text())
        self.assertIn('"result": "failed"', self.audit_text())

    def test_memory_backend_is_silent(self) -> None:
        events: list[dict] = []
        store.set_notifier(events.append)
        store.save_next("s", "password", FAKE_PW, backend=store.MemoryBackend())
        self.assertEqual(events, [])

    def test_slack_text_has_item_time_but_no_value(self) -> None:
        captured: list[list[str]] = []

        def fake_run(cmd, **kw):
            captured.append(list(cmd))
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(store.subprocess, "run", fake_run):
            store.slack_notifier(
                {"event": "promote", "site": "nomura_mochikabu", "field": "password", "store": "1password", "time": "12/06 23:40"}
            )
        cmd = captured[0]
        self.assertIn("jarvis_slack_webhook_post.py", " ".join(cmd))
        self.assertEqual(cmd[cmd.index("--channel") + 1], "hub")
        text = cmd[cmd.index("--text") + 1]
        self.assertTrue(text.startswith("【613 財務ログイン】"))
        for needle in ("nomura_mochikabu", "password", "1Password", "12/06 23:40", "値は書きません"):
            self.assertIn(needle, text)

    def test_slack_failure_exit_code_is_not_reported_as_sent(self) -> None:
        def fake_run(cmd, **kw):
            return mock.Mock(returncode=2, stdout="", stderr="")

        with mock.patch.object(store.subprocess, "run", fake_run):
            with self.assertRaises(RuntimeError):
                store.slack_notifier({"event": "promote", "site": "s", "field": "password", "store": "1password", "time": "12/06 23:40"})
        store.set_notifier(store.slack_notifier)
        with mock.patch.object(store.subprocess, "run", fake_run):
            store.save_next("s", "password", FAKE_PW, backend=store.OnePasswordBackend(runner=FakeOp(), vault="v", op_bin="op"))
        self.assertIn('"cred_notice"', self.audit_text())
        self.assertIn('"result": "failed"', self.audit_text())

    def test_webhook_env_is_sourced_from_private_env_when_missing(self) -> None:
        captured: list[list[str]] = []

        def fake_run(cmd, **kw):
            captured.append(list(cmd))
            return mock.Mock(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home}, clear=False):
            for k in ("SLACK_WEBHOOK_AI_TEAM_HUB", "SLACK_WEBHOOK_AI_TEAM_REPORT"):
                os.environ.pop(k, None)
            (Path(home) / "git-repos").mkdir()
            (Path(home) / "git-repos" / ".env.jarvis_private").write_text("X=1\n", encoding="utf-8")
            with mock.patch.object(store.subprocess, "run", fake_run), mock.patch.object(Path, "home", return_value=Path(home)):
                store.slack_notifier({"event": "promote", "site": "s", "field": "password", "store": "1password", "time": "t"})
        self.assertEqual(captured[0][0], "/bin/zsh")
        self.assertIn("jarvis_slack_webhook_post.py", " ".join(captured[0]))

    def test_use_slack_notice_can_be_disabled(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_CRED_NOTIFY": "0"}):
            store.use_slack_notice()
        self.assertIsNone(store._notifier)
        store.use_slack_notice()
        self.assertIs(store._notifier, store.slack_notifier)


class ImportCurrentTest(_Tmp):
    def test_statuses(self) -> None:
        be = store.MemoryBackend()
        self.assertEqual(store.import_current("s", "password", FAKE_PW, backend=be), "imported")
        self.assertEqual(be.get("s", "password", "current"), FAKE_PW)
        self.assertEqual(store.import_current("s", "password", FAKE_PW, backend=be), "same")
        self.assertEqual(store.import_current("s", "password", "other", backend=be), "conflict")
        self.assertEqual(be.get("s", "password", "current"), FAKE_PW)  # 上書きしない
        self.assertNotIn(FAKE_PW, self.audit_text())

    def test_readback_mismatch_raises(self) -> None:
        class Flaky(store.MemoryBackend):
            def get(self, site, field, slot):
                v = super().get(site, field, slot)
                return None if v is None else v + "x"

        with self.assertRaises(store.CredentialStoreError):
            store.import_current("s", "password", FAKE_PW, backend=Flaky())


class MigrateTest(_Tmp):
    def kw(self, **over):
        base = dict(
            site="nomura_mochikabu", field="password", legacy_service="nomura-mochikabu-pw",
            legacy_account="nomura-mochikabu", to="memory", apply=False,
        )
        base.update(over)
        return base

    def test_plan_does_not_read_legacy(self) -> None:
        def reader(_s, _a):
            raise AssertionError("計画では旧項目を読まない")

        res = mig.plan_or_apply(**self.kw(), backend=store.MemoryBackend(), legacy_reader=reader)
        self.assertEqual(res["status"], "planned")
        self.assertFalse(res["dest_has_current"])

    def test_apply_moves_value_and_keeps_legacy(self) -> None:
        be = store.MemoryBackend()
        calls: list[tuple[str, str]] = []

        def reader(s, a):
            calls.append((s, a))
            return FAKE_PW

        res = mig.plan_or_apply(**self.kw(apply=True), backend=be, legacy_reader=reader)
        self.assertEqual(res["status"], "imported")
        self.assertEqual(calls, [("nomura-mochikabu-pw", "nomura-mochikabu")])
        self.assertEqual(be.get("nomura_mochikabu", "password", "current"), FAKE_PW)
        self.assertNotIn(FAKE_PW, json.dumps(res))
        self.assertNotIn(FAKE_PW, self.audit_text())

    def test_apply_conflict_and_missing(self) -> None:
        be = store.MemoryBackend()
        be.set("nomura_mochikabu", "password", "current", "someone-else")
        res = mig.plan_or_apply(**self.kw(apply=True), backend=be, legacy_reader=lambda s, a: FAKE_PW)
        self.assertEqual(res["status"], "conflict")
        self.assertEqual(be.get("nomura_mochikabu", "password", "current"), "someone-else")
        res = mig.plan_or_apply(**self.kw(apply=True), backend=store.MemoryBackend(), legacy_reader=lambda s, a: None)
        self.assertEqual(res["status"], "legacy_missing")

    def test_legacy_keychain_reader_uses_find_and_returns_none_when_absent(self) -> None:
        seen: list[list[str]] = []

        def runner(cmd, **kw):
            seen.append(cmd)
            return mock.Mock(returncode=44, stdout="", stderr="")

        self.assertIsNone(mig.read_legacy_keychain("svc", "acct", runner=runner))
        self.assertEqual(seen[0][:2], ["security", "find-generic-password"])

    def test_cli_plan_prints_status_and_exits_zero(self) -> None:
        import contextlib
        import io

        buf = io.StringIO()
        with mock.patch.dict(store._BACKENDS, {"keychain": store.MemoryBackend}), contextlib.redirect_stdout(buf):
            rc = mig.main(["--site", "s", "--legacy-service", "a", "--legacy-account", "b", "--to", "keychain"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual((out["ok"], out["status"], out["apply"]), (True, "planned", False))


if __name__ == "__main__":
    unittest.main()
