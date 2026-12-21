"""神大家AIナビ: 申込シートの取り込みのたびの自動承認（kamiooya_application_auto_approve）。
データはすべて作り物（実在の会員の番号・メールは使わない）。Raimo と DB は偽物で、外へは出ない。"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import kamiooya_application_auto_approve as aa  # noqa: E402
import kamiooya_application_sync as sync  # noqa: E402

H = {"normalize_member_no": sync.normalize_member_no, "normalize_email": sync.normalize_email,
     "application_key": sync.application_key, "now_iso": "2026-12-22T00:05:00+00:00"}
ALL = {"stage": "all", "owner_ids": [], "reviewer_ids": []}


def k(no, mail):
    return sync.application_key(no, mail)


class FakeRaimo:
    def __init__(self, pending, approved=(), fail_approve=(), fail_mail=()):
        self._pending = [dict(u) for u in pending]
        self._approved = list(approved)
        self.fail_approve, self.fail_mail = set(fail_approve), set(fail_mail)
        self.approved_ids, self.mails = [], []

    def pending(self):
        return [dict(u) for u in self._pending]

    def approved(self):
        return list(self._approved)

    def approve(self, uid):
        if uid in self.fail_approve:
            raise RuntimeError("Raimo PUT admin: HTTP 500")
        self.approved_ids.append(uid)
        self._pending = [u for u in self._pending if str(u["id"]) != uid]

    def notify_approval(self, email):
        if email in self.fail_mail:
            raise RuntimeError("Raimo POST notify: HTTP 500")
        self.mails.append(email)


class FakeDB:
    """Management API の偽物。必要な SQL だけ真似る（承認の記録表・meta・スイッチ）。"""

    def __init__(self, flag=ALL, ready=True):
        self.flag, self.ready = flag, ready
        self.rows: dict[str, str] = {}
        self.summary = None

    def __call__(self, sql):
        if "from public.qa_feature_flags" in sql:
            return [self.flag] if self.flag else []
        if "to_regclass" in sql:
            return [{"t": self.ready, "c": self.ready}]
        if sql.startswith("insert into public.qa_application_auto_approvals"):
            uid = re.search(r"values \('([^']+)'", sql).group(1)
            if uid in self.rows:
                return []
            self.rows[uid] = "approving"
            return [{"ok": 1}]
        if sql.startswith("update public.qa_application_auto_approvals"):
            uid = re.search(r"user_id='([^']+)'", sql).group(1)
            self.rows[uid] = re.search(r"status='([a-z_]+)'", sql).group(1)
            return []
        if sql.startswith("delete from public.qa_application_auto_approvals"):
            uid = re.search(r"user_id='([^']+)'", sql).group(1)
            if self.rows.get(uid) == "approving":
                del self.rows[uid]
            return []
        if sql.startswith("update public.qa_application_meta set auto_approve"):
            self.summary = sql
            return []
        raise AssertionError("想定外の SQL: " + sql[:80])


STATES = {
    k("101", "a@example.test"): "paid",
    k("102", "b@example.test"): "unpaid",
    k("103", "c@example.test"): "paid",
    k("104", "d@example.test"): "paid",
    k("105", "e@example.test"): "paid",
}
PENDING = [
    {"id": "u1", "member_no": "０１０１", "email": " A@Example.test "},  # 表記ゆれ → 支払い済みに一致
    {"id": "u2", "member_no": "102", "email": "b@example.test"},         # シート一致・未払い
    {"id": "u3", "member_no": "103", "email": "c@example.test"},         # 同じ番号の承認待ちがもう1人 → 人の確認
    {"id": "u3b", "member_no": "103", "email": "other@example.test"},  # 同じ番号・シートに無いメール → シートになし（承認しない）
    {"id": "u4", "member_no": "104", "email": "d@example.test"},         # 同じ番号の承認済みがいる → 人の確認
    {"id": "u6", "member_no": "999", "email": "z@example.test"},         # シートになし
    {"id": "u7", "member_no": "", "email": "y@example.test"},            # 番号が空
    {"id": "u5", "member_no": "105", "email": "e@example.test"},         # 支払い済みに一致
]
APPROVED = [{"id": "x4", "member_no": "104", "email": "someone@example.test"}]


class PlanTest(unittest.TestCase):
    def test_decisions(self):
        got = {d["id"]: d["decision"] for d in aa.plan(PENDING, APPROVED, STATES, ALL, sync.normalize_member_no,
                                                       sync.normalize_email, sync.application_key)}
        self.assertEqual(got, {"u1": "approve", "u2": "unpaid", "u3": "review_duplicate", "u3b": "none",
                               "u4": "review_approved", "u6": "none", "u7": "missing", "u5": "approve"})

    def test_feature_switch_same_as_registration(self):
        self.assertFalse(aa.feature_allowed(None, "a@example.test"))
        self.assertFalse(aa.feature_allowed({"stage": "off"}, "a@example.test"))
        self.assertFalse(aa.feature_allowed({"stage": "bogus"}, "a@example.test"))
        self.assertTrue(aa.feature_allowed({"stage": "owner", "owner_ids": ["A@example.test"]}, "a@example.test"))
        self.assertFalse(aa.feature_allowed({"stage": "owner", "reviewer_ids": ["a@example.test"]}, "a@example.test"))
        self.assertTrue(aa.feature_allowed({"stage": "reviewers", "reviewer_ids": ["a@example.test"]}, "a@example.test"))
        # 役割は渡さない（登録時と同じ）ので admins の段階では効かない
        self.assertFalse(aa.feature_allowed({"stage": "admins"}, "a@example.test"))
        d = aa.plan(PENDING[:1], [], STATES, {"stage": "owner", "owner_ids": []}, sync.normalize_member_no,
                    sync.normalize_email, sync.application_key)
        self.assertEqual(d[0]["decision"], "switch_off")


class RunTest(unittest.TestCase):
    def test_dry_run_never_approves_or_mails(self):
        r, db = FakeRaimo(PENDING, APPROVED), FakeDB()
        line = aa.run("dry-run", STATES, 2, r, db, H)
        self.assertEqual((r.approved_ids, r.mails, db.rows), ([], [], {}))
        self.assertIn("条件に合う 2 人", line)
        self.assertIn("人の確認へ 2 人", line)
        self.assertIn("今回新たに支払い済みになった行 2 件", line)
        self.assertNotRegex(line, r"@|example")  # メールは出さない
        self.assertIn('"mode": "dry-run"', db.summary)

    def test_cli_dry_run_writes_nothing(self):
        r = FakeRaimo(PENDING, APPROVED)
        line = aa.run("dry-run", STATES, None, r, None, {**H, "flag": ALL})
        self.assertEqual(r.approved_ids, [])
        self.assertIn("条件に合う 2 人", line)

    def test_on_approves_and_mails_once(self):
        r, db = FakeRaimo(PENDING, APPROVED), FakeDB()
        line = aa.run("on", STATES, 1, r, db, H)
        self.assertEqual(sorted(r.approved_ids), ["u1", "u5"])
        self.assertEqual(sorted(r.mails), ["a@example.test", "e@example.test"])  # 正規化したメールへ
        self.assertEqual(db.rows, {"u1": "approved", "u5": "approved"})
        self.assertIn("承認 2 人", line)
        # 次の回: 承認済みは承認待ちに出ない → 二度目の承認・メールなし
        line2 = aa.run("on", STATES, 0, r, db, H)
        self.assertEqual(sorted(r.approved_ids), ["u1", "u5"])
        self.assertEqual(len(r.mails), 2)
        self.assertIn("承認 0 人", line2)

    def test_on_skips_already_recorded_user(self):
        # 前の回で記録済み（例: 承認後に Raimo の一覧の反映が遅れた）→ 承認もメールもしない
        r, db = FakeRaimo(PENDING, APPROVED), FakeDB()
        db.rows["u1"] = "approved"
        aa.run("on", STATES, 0, r, db, H)
        self.assertEqual(r.approved_ids, ["u5"])
        self.assertEqual(r.mails, ["e@example.test"])

    def test_on_skips_user_no_longer_pending(self):
        # 照らした後、承認の直前に運営が手で承認した（承認待ちから消えた）→ 飛ばす
        class Racy(FakeRaimo):
            def pending(self):
                p = super().pending()
                self.calls = getattr(self, "calls", 0) + 1
                return p if self.calls == 1 else [u for u in p if u["id"] != "u1"]
        r, db = Racy(PENDING, APPROVED), FakeDB()
        line = aa.run("on", STATES, 0, r, db, H)
        self.assertEqual(r.approved_ids, ["u5"])
        self.assertIn("済みのため飛ばした 1 件", line)

    def test_approve_failure_is_retried_next_time_mail_failure_is_not_resent(self):
        r, db = FakeRaimo(PENDING, APPROVED, fail_approve={"u1"}, fail_mail={"e@example.test"}), FakeDB()
        line = aa.run("on", STATES, 0, r, db, H)
        self.assertEqual(r.approved_ids, ["u5"])
        self.assertEqual(db.rows, {"u5": "mail_failed"})  # u1 は記録を消し、次の回にもう一度
        self.assertIn("承認失敗 1 件", line)
        self.assertIn("メール失敗 1 件", line)
        r.fail_approve.clear()
        r.fail_mail.clear()
        aa.run("on", STATES, 0, r, db, H)
        self.assertEqual(sorted(r.approved_ids), ["u1", "u5"])
        self.assertEqual(r.mails, ["a@example.test"])  # u5 にメールを二度は送らない

    def test_on_refuses_without_migration(self):
        r = FakeRaimo(PENDING, APPROVED)
        with self.assertRaises(RuntimeError):
            aa.run("on", STATES, 0, r, FakeDB(ready=False), H)
        self.assertEqual(r.approved_ids, [])

    def test_switch_off_blocks_everyone(self):
        r, db = FakeRaimo(PENDING, APPROVED), FakeDB(flag={"stage": "off"})
        line = aa.run("on", STATES, 0, r, db, H)
        self.assertEqual(r.approved_ids, [])
        self.assertIn("スイッチ外 2", line)

    def test_mode(self):
        self.assertEqual(aa.resolve_mode("on"), "on")
        with self.assertRaises(SystemExit):
            aa.resolve_mode("yes")


class SyncSqlTest(unittest.TestCase):
    def test_sql_counts_newly_paid_against_previous_state(self):
        sql = sync.sync_sql([{"key_hash": "a" * 64, "state": "paid", "status_label": "支払い済み", "applied_on": None}])
        self.assertIn("prev as (select key_hash,state from public.qa_application_entries)", sql)
        self.assertIn("as newly_paid", sql)


if __name__ == "__main__":
    unittest.main()
