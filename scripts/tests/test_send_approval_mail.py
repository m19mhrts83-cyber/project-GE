"""送信の承認のメール（アイテム835）: 版・機械欄・1回だけ送る・unknown で止まる・読み戻し。架空の値だけ、外へは繋がない。"""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from email import message_from_bytes, policy
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import send_approval as sa  # noqa: E402
import send_approval_mail as sam  # noqa: E402

ENV = {"SEND_APPROVAL_ACTION_TOKEN": "sa-key", "MAIL_ACTION_TOKEN": "ma-key"}
ADDR = {"estate": "estate@example.com", "admin": "admin@example.com", "m19m": "me@example.com"}
ORIGINAL = "<original@example.com>"
NEVER = float("inf")
NOW_MS = 1_900_000_000_000  # 案件の最初の版（2026-12-31）より後


class FakeBox(sam.Mailbox):
    """Gmail の代わり。送った物は messages に入り、読み戻せる。"""

    def __init__(self, account):
        super().__init__(account, google=object())
        self.messages: dict[str, dict] = {}
        self.sends = 0
        self.fail: Exception | None = None
        self.lose = False  # 送れたのに返事だけ失う
        self.unreadable = False

    def put(self, gid, headers, *, thread="t1", labels=("INBOX",), at=NOW_MS, raw=b""):
        self.messages[gid] = {"id": gid, "threadId": thread, "labels": list(labels), "at": at, "h": {k.lower(): v for k, v in headers.items()}, "raw": raw}

    def get(self, path, **params):
        if self.unreadable:
            raise sam.MailUnreadable("読めません")
        if path == "profile":
            return {"emailAddress": ADDR[self.account]}
        if path.startswith("threads/"):
            tid = path.split("/")[1]
            return {"messages": [{"id": m["id"], "labelIds": m["labels"]} for m in self.messages.values() if m["threadId"] == tid]}
        raise AssertionError(path)

    def headers(self, gid):
        m = self.messages[gid]
        return {k: m[k] for k in ("id", "threadId", "labels", "at", "h")}

    def search(self, q):
        if self.unreadable:
            raise sam.MailUnreadable("読めません")
        hits = []
        for m in self.messages.values():
            if "in:sent" in q and "SENT" not in m["labels"]:
                continue
            mid = next((w[len("rfc822msgid:"):] for w in q.split() if w.startswith("rfc822msgid:")), None)
            if mid and m["h"].get("message-id", "").strip("<>") != mid:
                continue
            hits.append(m["id"])
        return hits

    def raw(self, gid):
        m = self.messages[gid]
        return {"id": gid, "threadId": m["threadId"], "internalDate": str(m["at"])}, m["raw"]

    def send(self, raw, thread_id, before):
        if sam.time.time() > before:
            raise sam.SendLate("時間がたっていたため、送っていません")
        self.sends += 1
        if self.fail:
            raise self.fail
        gid = f"sent{self.sends}"
        msg = message_from_bytes(raw, policy=policy.default)
        # Gmail は Message-ID を付け直す
        self.put(gid, {**{k: str(v) for k, v in msg.items()}, "Message-ID": f"<{gid}@mail.example>"}, thread=thread_id or "tnew", labels=("SENT",), raw=raw, at=int(sam.time.time() * 1000))
        if self.lose:
            raise sam.SendUncertain("返事を受け取れませんでした")
        return {"id": gid, "threadId": thread_id}


class FakeStore:
    """20270110 のトリガーと同じ動きのうち、道具側の試しに要る分だけ（本物の守りは PGlite のテスト）。"""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.desk: dict[str, dict] = {}
        self.rights: dict[str, dict] = {}

    def insert(self, row):
        prev = self.case(row.get("case_key") or "-")
        if prev and prev[0]["state"] in ("pressed", "sending", "unknown", "sent"):
            raise sa.SendApprovalError(f"case is {prev[0]['state']}")
        if prev and prev[0]["state"] == "waiting":
            self.rows[prev[0]["id"]]["state"] = "superseded"
        r = {"state": "waiting", "created_at": "2026-12-31T00:00:00.09432+00:00", "version": len(prev) + 1, "supersedes": prev[0]["id"] if prev else None,
             "pressed_hash": None, "evidence": None, "result_note": None, "case_key": None, "mail": None, **row}
        r["content_hash"] = sam.content_hash(r)
        self.rows[row["id"]] = r
        return {k: r[k] for k in ("id", "version", "supersedes", "content_hash")}

    def press(self, aid):
        r = self.rows[aid]
        assert r["state"] == "waiting"
        r.update(state="pressed", pressed_hash=r["content_hash"])

    def get(self, aid, cols="*"):
        return json.loads(json.dumps(self.rows[aid]))

    def case(self, key):
        return sorted((json.loads(json.dumps(r)) for r in self.rows.values() if r.get("case_key") == key), key=lambda r: -r["version"])

    def list(self, states, cols=""):
        return [{"id": r["id"], "state": r["state"], "trial": (r["mail"] or {}).get("trial")} for r in self.rows.values() if r["state"] in states]

    def move(self, aid, frm, fields, cols=""):
        r = self.rows[aid]
        if r["state"] not in frm:
            return None
        if fields["state"] == "sent" and r["mail"] and not (fields.get("evidence") or {}).get("gmail_message_id"):
            raise sa.SendApprovalError("sent mail needs evidence")
        if r["mail"] and r["state"] == "sending" and not (fields["state"] == "unknown" and r["claimed_at"] < sa.utc_now(-9)):
            raise sa.SendApprovalError("still sending (only the sender can finish)")
        r.update(fields)
        return self.get(aid)

    def finish_claimed(self, aid, mark, state, note, evidence):
        r = self.rows[aid]
        if r["claimed_by"] != mark or not (r["state"] == "sending" or (r["state"] == "unknown" and state != "unknown")):
            return False
        r.update(state=state, result_note=note, finished_at=sa.utc_now(), **({"evidence": evidence} if evidence else {}))
        return True

    def triage(self, tid):
        return self.desk.get(tid)

    def set_draft(self, tid, body):
        self.desk[tid]["draft_text"] = body
        return True

    def expire_waiting(self, now):
        return 0

    def stop_stuck(self, before):
        n = 0
        for r in self.rows.values():
            if r["state"] == "sending" and r["mail"] and r["claimed_at"] < before:
                r.update(state="unknown", result_note=sa.STUCK_NOTE, finished_at=sa.utc_now())
                n += 1
        return n

    def right(self, holder):
        if holder not in self.rights:
            raise sa.SendApprovalError("見つかりません")
        return self.rights[holder]

    def resolve_right(self, holder, state, evidence, note):
        r = self.rights[holder]
        assert r["state"] == "unknown"
        r.update(state=state, evidence=evidence, note=note)

    def open_direct(self, after=""):
        return [{"id": h, "state": r["state"]} for h, r in self.rights.items() if r["state"] == "unknown" and r["finished_at"] > after]

    def recent_stuck(self, after):
        return [{"id": r["id"], "state": "unknown", "trial": r["mail"]["trial"]} for r in self.rows.values() if r["state"] == "unknown" and r["result_note"] == sa.STUCK_NOTE and r["finished_at"] > after]


class Case(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.boxes = {a: FakeBox(a) for a in ADDR}
        self.store = FakeStore()
        self.boxes["admin"].put("g1", {"Message-ID": ORIGINAL, "Subject": "試しの件", "From": "相手 <partner@example.net>", "To": ADDR["m19m"]})
        self.store.desk["triage-1"] = {"id": "triage-1", "status": "pending", "kind": "mail", "channel": "Gmail", "account": "m19m", "gmail_message_id": "g1", "payload": {"mailbox_account": "admin"}}
        self.closed: list[str] = []
        p = patch.object(sa, "close_desk", lambda row: self.closed.append(row["id"]) or "片付けた")
        p.start()
        self.addCleanup(p.stop)

    def run_cli(self, *argv):
        o, e = io.StringIO(), io.StringIO()
        with patch.object(sa, "load_private_env"), patch.dict(sa.os.environ, ENV), patch.object(sa.signal, "signal"), redirect_stdout(o), redirect_stderr(e):
            rc = sa.main(list(argv), store=self.store, box_of=self.boxes.__getitem__)
        return rc, [json.loads(x) for x in o.getvalue().splitlines()], e.getvalue()

    def create(self, *extra, body="本文です\n", how=("--reply-triage", "triage-1")):
        f = self.dir / "b.txt"
        f.write_text(body, encoding="utf-8")
        rc, o, e = self.run_cli("create", "--by", "001", "--body-file", str(f), *how, *extra)
        self.assertEqual(rc, 0, e)
        return o[0]

    def pressed(self, *extra, **k):
        r = self.create("--from-account", "estate", *extra, **k)
        self.store.press(r["id"])
        return r["id"]

    def send(self, aid, **k):
        return sa.send(self.store, aid, "工兵", self.boxes.__getitem__, sleep=lambda s: None, **k)


class HashTest(unittest.TestCase):
    def test_same_as_db(self):
        f = json.loads((REPO / "apps/jarvis-dashboard/tests/fixtures/sendApprovalHash.json").read_text(encoding="utf-8"))
        self.assertEqual(sam.content_hash(f["row"]), f["hash"])
        f["row"]["mail"]["cc"], f["row"]["mail"]["bcc"] = f["row"]["mail"]["bcc"], f["row"]["mail"]["cc"]
        self.assertNotEqual(sam.content_hash(f["row"]), f["hash"])


class CreateTest(Case):
    def test_reply_from_desk_fills_machine_fields_and_card(self):
        r = self.create("--card-file", str(self.dir / "c.json"))
        row = self.store.rows[r["id"]]
        m = row["mail"]
        self.assertEqual(row["case_key"], f"mid:{ORIGINAL}")
        self.assertEqual((m["from_account"], m["from"], m["to"], m["subject"], m["in_reply_to"]), ("m19m", ADDR["m19m"], ["partner@example.net"], "Re: 試しの件", ORIGINAL))
        self.assertIsNone(m["thread_id"])  # 差出人の箱に元のメールが無い
        self.assertEqual(self.store.desk["triage-1"]["draft_text"], "本文です\n")
        card = json.loads((self.dir / "c.json").read_text(encoding="utf-8"))
        self.assertEqual(card["blocks"][0]["links"][0]["url"], r["url"])
        self.assertIn("v1", card["subtitle"])

    def test_both_routes_make_versions_of_one_case(self):
        att = self.dir / "a.pdf"
        att.write_bytes(b"abc")
        a = self.create("--attach", str(att), "--cc", "cc@example.net")
        b = self.create(body="直した\n", how=("--reply-message", ORIGINAL, "--mailbox", "admin"))
        self.assertEqual((b["version"], b["supersedes"], b["attachments"], b["cc"]), (2, a["id"], ["a.pdf"], ["cc@example.net"]))
        c = self.create("--no-attach", body="もう一度\n", how=("--revise", b["id"]))
        self.assertEqual((c["version"], c["attachments"], c["cc"]), (3, [], ["cc@example.net"]))
        self.assertEqual([self.store.rows[x["id"]]["state"] for x in (a, b, c)], ["superseded", "superseded", "waiting"])
        rc, _, e = self.run_cli("create", "--by", "001", "--body-file", str(self.dir / "b.txt"), "--revise", a["id"])
        self.assertEqual(rc, 2)
        self.assertIn("もう新しい版", e)

    def test_thread_is_used_only_in_the_senders_mailbox(self):
        self.boxes["estate"].put("e1", {"Message-ID": ORIGINAL}, thread="et")
        self.assertEqual(self.store.rows[self.create("--from-account", "estate")["id"]]["mail"]["thread_id"], "et")

    def test_desk_row_is_answered_from_the_address_it_was_sent_to(self):
        for received, now_in, want in (("m19m", "admin", "m19m"), ("admin", "admin", "admin"), ("mail_estate", "estate", "estate"), (None, None, "admin")):
            with self.subTest(received):
                self.setUp()
                self.boxes[now_in or "admin"].put("g1", {"Message-ID": ORIGINAL, "Subject": "件", "From": "partner@example.net"})
                self.store.desk["triage-1"].update(account=received, payload={"mailbox_account": now_in} if now_in else {})
                self.assertEqual(self.store.rows[self.create()["id"]]["mail"]["from_account"], want)
        self.setUp()
        self.store.desk["triage-1"].update(account="info", payload={"mailbox_account": "admin"})
        (self.dir / "b.txt").write_text("x", encoding="utf-8")
        rc, _, e = self.run_cli("create", "--by", "001", "--body-file", str(self.dir / "b.txt"), "--reply-triage", "triage-1")
        self.assertEqual((rc, self.store.rows), (2, {}))
        self.assertIn("--from-account", e)

    def test_sender_defaults_to_the_mailbox_that_received_it(self):
        def sender(r):
            m = self.store.rows[r["id"]]["mail"]
            return m["from_account"], m["from"], bool(m["thread_id"])
        a = self.create(how=("--reply-message", ORIGINAL, "--mailbox", "admin"))
        self.assertEqual(sender(a), ("admin", ADDR["admin"], True))
        # 違う箱を書いた時はそちら。その箱に元のメールが無ければスレッドは空
        b = self.create("--from-account", "estate", how=("--revise", a["id"]))
        self.assertEqual(sender(b), ("estate", ADDR["estate"], False))
        # 次の版は、決めた差出人を黙って戻さない
        # スレッドも、その差出人の箱の物だけを使う（元のメールがある admin の thread_id を混ぜない）
        self.assertEqual(sender(self.create()), ("estate", ADDR["estate"], False))
        self.boxes["estate"].put("e1", {"Message-ID": ORIGINAL}, thread="estate-thread")
        c = self.create()
        self.assertEqual((sender(c), self.store.rows[c["id"]]["mail"]["thread_id"]), (("estate", ADDR["estate"], True), "estate-thread"))
        d = self.create("--from-account", "admin")
        self.assertEqual((sender(d)[0], self.store.rows[d["id"]]["mail"]["thread_id"]), ("admin", "t1"))
        self.boxes["estate"].put("e2", {"Message-ID": ORIGINAL}, thread="other")  # 1つに決まらない
        e = self.create("--from-account", "estate")
        self.assertIsNone(self.store.rows[e["id"]]["mail"]["thread_id"])
        # 新しいメールは estate
        self.assertEqual(sender(self.create("--to", "new@example.net", "--subject", "s", how=())), ("estate", ADDR["estate"], False))

    def test_archive_copy_is_a_visible_bcc(self):
        got = sam.with_archive_bcc("matsuno.estate@gmail.com", ["a@example.com"], [], [])  # public-ok: 業務用アドレス（既存の控えの決まり）
        self.assertEqual(len(got), 1)
        self.assertEqual(sam.with_archive_bcc("matsuno.estate@gmail.com", got, [], []), [])  # public-ok: 同上
        self.assertEqual(sam.with_archive_bcc("x@example.com", ["a@example.com"], [], []), [])

    def test_trial_goes_only_to_own_address(self):
        r = self.create("--trial")
        m = self.store.rows[r["id"]]["mail"]
        self.assertEqual((m["to"], m["cc"], m["bcc"], m["trial"]), ([ADDR["m19m"]], [], [], True))
        for bad in (["--to", "x@example.net"], ["--to", ADDR["m19m"], "--to", "x@example.net"], ["--from-account", "admin"]):
            rc, _, e = self.run_cli("create", "--by", "001", "--body-file", str(self.dir / "b.txt"), "--reply-message", ORIGINAL, "--mailbox", "admin", "--trial", *bad)
            self.assertEqual(rc, 2, bad)
            self.assertIn("試し", e)

    def test_refuses(self):
        def no(*argv):
            rc, _, e = self.run_cli("create", "--by", "001", "--body-file", str(self.dir / "b.txt"), *argv)
            self.assertEqual(rc, 2, argv)
            return e
        (self.dir / "b.txt").write_text("x", encoding="utf-8")
        self.assertIn("--reply-triage", no("--channel", "mail", "--title", "t", "--destination", "d"))
        self.assertIn("noreply", no("--to", "no-reply@example.net", "--subject", "s"))
        self.store.desk["triage-1"]["status"] = "sent"
        self.assertIn("送信済み", no("--reply-triage", "triage-1"))
        self.store.desk["triage-1"].update(status="pending", gmail_message_id=None)
        self.assertIn("Gmail の id", no("--reply-triage", "triage-1"))
        self.assertEqual(self.store.rows, {})


class SendTest(Case):
    def test_sends_once_reads_back_and_keeps_evidence(self):
        att = self.dir / "資料.pdf"
        att.write_bytes(b"\x00abc" * 100)
        aid = self.pressed("--attach", str(att), body="一行目\n\n  字下げ 😀\n" + "長い" * 600 + "\n")
        rc, o, e = self.run_cli("send", aid, "--by", "工兵")
        self.assertEqual((rc, o[0]["state"], o[0]["gmail_message_id"], o[0]["account"]), (0, "sent", "sent1", "estate"), e)
        ev = self.store.rows[aid]["evidence"]
        self.assertTrue(ev["verified"])
        self.assertEqual(self.closed, [aid])
        h = self.boxes["estate"].messages["sent1"]["h"]
        self.assertEqual((h["in-reply-to"], h["subject"]), (ORIGINAL, "Re: 試しの件"))
        rc, _, e = self.run_cli("send", aid, "--by", "別の工兵")
        self.assertEqual((rc, self.boxes["estate"].sends), (2, 1))

    def test_only_one_claims_even_if_two_start_together(self):
        aid = self.pressed()
        real, seen = self.store.get, []

        def both(a, cols="*"):  # 2人とも、押された状態を読んだ後に取りに行く
            r = real(a)
            if cols == "*" and not seen:
                seen.append(1)
                self.send(aid)
            return r
        with patch.object(self.store, "get", both), self.assertRaises(sa.SendApprovalError):
            self.send(aid)
        self.assertEqual(self.boxes["estate"].sends, 1)

    def test_sleep_after_the_last_check_does_not_send(self):
        for swept in (False, True):  # 眠っている間に、見回りが unknown にしていない時・していた時
            with self.subTest(swept):
                self.setUp()
                aid = self.pressed()
                real_get, real_time, slept, reads = self.store.get, sam.time.time, [], []

                def get(a, cols="*"):
                    r = real_get(a, cols)
                    if r["state"] == "sending":
                        reads.append(1)
                    if len(reads) == 2 and not slept:  # 1回目は受け取った時。2回目（最後の確かめ）を読んだ直後に、2時間眠る
                        slept.append(7200)
                        if swept:
                            self.store.rows[aid].update(state="unknown", result_note=sa.STUCK_NOTE)
                    return r
                with patch.object(self.store, "get", get), patch.object(sam.time, "time", lambda: real_time() + sum(slept)):
                    if swept:
                        with self.assertRaises(sa.SendApprovalError):
                            self.send(aid)
                    else:
                        self.assertIn("送っていません", self.send(aid)["result_note"])
                self.assertEqual((slept, self.store.rows[aid]["state"], self.boxes["estate"].sends), ([7200], "unknown", 0))

    def test_not_pressed_or_old_version_does_not_send(self):
        a = self.create()
        self.create(body="直した")
        for aid in list(self.store.rows):
            with self.assertRaises(sa.SendApprovalError):
                self.send(aid)
        self.assertEqual((self.store.rows[a["id"]]["state"], self.boxes["estate"].sends), ("superseded", 0))

    def test_changed_content_is_not_sent(self):
        aid = self.pressed()
        self.store.rows[aid]["mail"]["to"] = ["evil@example.net"]
        r = self.send(aid)
        self.assertEqual((r["state"], self.boxes["estate"].sends), ("failed", 0))
        self.assertIn("印", r["result_note"])

    def test_db_refusal_of_changed_content_cancels(self):
        aid = self.pressed()
        real = self.store.move

        def move(a, frm, fields, cols=""):
            if fields["state"] == "sending":
                raise sa.SendApprovalError("Supabase が断りました（400）send_approvals: content differs from what was pressed")
            return real(a, frm, fields, cols)
        with patch.object(self.store, "move", move), self.assertRaises(sa.SendApprovalError):
            self.send(aid)
        self.assertEqual((self.store.rows[aid]["state"], self.boxes["estate"].sends), ("cancelled", 0))

    def test_stops_before_sending(self):
        att = self.dir / "a.pdf"
        att.write_bytes(b"abc")
        cases = {
            "添付": lambda: att.write_bytes(b"abd"),
            "行が見つかりません": lambda: self.store.desk.clear(),
        }
        for word, change in cases.items():
            with self.subTest(word):
                self.setUp()
                att = self.dir / "a.pdf"
                att.write_bytes(b"abc")
                aid = self.pressed("--attach", str(att))
                change()
                r = self.send(aid)
                self.assertEqual((r["state"], self.boxes["estate"].sends), ("failed", 0))
                self.assertIn(word, r["result_note"])

    def test_reply_to_another_mail_is_not_a_duplicate(self):
        aid = self.pressed()
        self.boxes["estate"].put("x", {"Subject": "Re: 試しの件", "To": "partner@example.net", "In-Reply-To": "<other@example.com>"}, labels=("SENT",))
        self.assertEqual(self.send(aid)["state"], "sent")

    def test_other_reply_fixes_the_case_or_waits_for_a_person(self):
        sent = {"labels": ("SENT",)}
        found = {
            "件名も宛先も違う": ("sent", {"Subject": "全く別の件名", "To": "someone@example.net", "In-Reply-To": ORIGINAL}, {}),
            "In-Reply-To が2つ": ("maybe", {"In-Reply-To": f"{ORIGINAL} <b@example.com>"}, {}),
            "In-Reply-To にコメントがくっつく": ("maybe", {"Subject": "別", "To": "someone@example.net", "In-Reply-To": f"{ORIGINAL}(comment)"}, {}),
            "In-Reply-To に空白なしで並ぶ": ("maybe", {"Subject": "別", "To": "someone@example.net", "In-Reply-To": f"<b@example.com>{ORIGINAL}<c@example.com>"}, {}),
            "In-Reply-To が id の形でなく、References に元がある": ("maybe", {"Subject": "別", "To": "someone@example.net", "In-Reply-To": "your message", "References": f"<b@example.com>{ORIGINAL}"}, {}),
            "References だけ・元が末尾": ("maybe", {"Subject": "別", "To": "someone@example.net", "References": f"<a@example.com> {ORIGINAL}"}, {}),
            "References だけ・元の後に別のメール": ("maybe", {"Subject": "別", "To": "someone@example.net", "References": f"{ORIGINAL} <b@example.com>"}, {}),
            "見出しなし・同じスレッド": ("maybe", {"Subject": "別", "To": "someone@example.net"}, {"thread": "t1"}),
            "見出しなし・相手は Cc": ("maybe", {"Subject": "RE:  試しの件", "To": "x@example.net", "Cc": "Partner <partner@example.net>"}, {"thread": "t9"}),
        }
        for name, (kind, h, extra) in found.items():
            with self.subTest(name):
                self.setUp()
                att = self.dir / "a.pdf"
                att.write_bytes(b"abc")
                aid = self.pressed("--attach", str(att))
                att.write_bytes(b"abd")  # ほかにも止まる理由がある時でも、返信が出ていることを先に見る
                for i in range(30):
                    self.boxes["admin"].put(f"n{i}", {"Subject": "無関係", "To": "z@example.net"}, thread=f"n{i}", **sent)
                self.boxes["admin"].put("x", h, **{"thread": "t9", **sent, **extra})
                rc, _, _ = self.run_cli("send", aid, "--by", "工兵")
                r = self.store.rows[aid]
                self.assertEqual((rc, r["state"]), (1, "failed") if kind == "sent" else (3, "unknown"))
                self.assertEqual((r["evidence"]["elsewhere"], r["evidence"]["other_gmail_message_id"], self.boxes["estate"].sends), (kind, "x", 0))
                self.assertIn("別の経路", r["result_note"])
                self.assertNotIn("gmail_message_id", r["evidence"])

    def test_sure_reply_wins_over_a_guess(self):
        aid = self.pressed()
        self.boxes["estate"].put("guess", {"Subject": "Re: 試しの件", "To": "partner@example.net"}, labels=("SENT",))
        self.boxes["m19m"].put("sure", {"In-Reply-To": ORIGINAL}, labels=("SENT",))
        self.assertEqual(self.send(aid)["evidence"]["other_gmail_message_id"], "sure")

    def test_desk_already_sent(self):
        for payload, state, kind in (({"gmail_sent_id": "g7"}, "failed", "sent"), ({"send_evidence": {"gmail_message_id": "g8"}}, "failed", "sent"), ({}, "unknown", "maybe")):
            with self.subTest(state):
                self.setUp()
                aid = self.pressed()
                self.store.desk["triage-1"].update(status="sent", payload=payload)
                r = self.send(aid)
                self.assertEqual((r["state"], r["evidence"]["elsewhere"], self.boxes["estate"].sends), (state, kind, 0))
                self.assertIn("デスクではもう", r["result_note"])

    def test_waiting_for_a_person_is_settled_by_hand(self):
        for flag, want in (([], None), (["--already-replied"], "sent")):
            self.setUp()
            aid = self.pressed()
            self.boxes["admin"].put("x", {"Subject": "Re: 試しの件", "To": "partner@example.net"}, labels=("SENT",))
            self.assertEqual(self.send(aid)["state"], "unknown")
            self.assertEqual(self.run_cli_nosleep("verify", aid)[0], 2)
            self.assertEqual(self.store.rows[aid]["state"], "unknown")
            self.assertEqual(self.run_cli("finish", aid, "--result", "failed", "--note", "人が確かめた", *flag)[0], 0)
            r = self.store.rows[aid]
            self.assertEqual((r["state"], r["result_note"]), ("failed", "人が確かめた"))
            if want:
                self.assertEqual((r["evidence"]["elsewhere"], r["evidence"]["confirmed"]), ("sent", "human"))

    def test_hand_finish_does_not_touch_a_running_send(self):
        aid = self.pressed()
        box, real = self.boxes["estate"], self.boxes["estate"].send
        seen = []

        def during(raw, thread, before):
            for result in ("failed", "unknown", "sent"):
                rc, _, e = self.run_cli("finish", aid, "--result", result)
                seen.append((rc, self.store.rows[aid]["state"]))
            with self.assertRaises(sa.SendApprovalError):  # CLI の検査を抜けても DB が断る
                sa.finish(self.store, aid, "failed", "")
            return real(raw, thread, before)
        with patch.object(box, "send", during):
            self.assertEqual(self.send(aid)["state"], "sent")
        self.assertEqual(seen, [(2, "sending")] * 3)

    def test_state_changed_just_before_sending_stops(self):
        aid = self.pressed()
        real = sam.build_mime

        def slow(row, files):  # 組み立てている間に Mac が眠り、見回りが unknown にした
            self.store.rows[aid].update(state="unknown")
            return real(row, files)
        with patch.object(sam, "build_mime", slow), self.assertRaises(sa.SendApprovalError):
            self.send(aid)
        self.assertEqual((self.store.rows[aid]["state"], self.boxes["estate"].sends), ("unknown", 0))

    def test_sent_before_the_first_version_and_the_original_itself_do_not_stop(self):
        aid = self.pressed()
        first = int(sam.parse_ts(self.store.rows[aid]["created_at"]).timestamp() * 1000)
        self.boxes["admin"].put("old", {"In-Reply-To": ORIGINAL}, labels=("SENT",), at=first - 61_000)
        self.boxes["estate"].put("o", {"Message-ID": ORIGINAL, "Subject": "試しの件"}, labels=("SENT",))
        self.assertEqual(self.send(aid)["state"], "sent")

    def test_direct_send_holds_the_right(self):
        for word, state, note in (("case is sent", "cancelled", "もう返信"), ("case is unknown", "pressed", "決着するまで")):
            with self.subTest(word):
                self.setUp()
                aid = self.pressed()
                real = self.store.move

                def move(a, frm, fields, cols="", word=word):
                    if fields["state"] == "sending":
                        raise sa.SendApprovalError(f"Supabase が断りました（400）send_approvals: {word} (another route)")
                    return real(a, frm, fields, cols)
                with patch.object(self.store, "move", move), self.assertRaises(sa.SendApprovalError) as c:
                    self.send(aid)
                self.assertIn(note, str(c.exception))
                self.assertEqual((self.store.rows[aid]["state"], self.boxes["estate"].sends), (state, 0))

    def test_verify_direct_send(self):
        h = "sd-0123456789abcdef"
        self.store.rights[h] = {"state": "unknown", "account": "mail_estate", "triage_id": "triage-1", "via": "loopware_desk", "taken_at": "2026-12-31T00:00:00+00:00", "finished_at": sa.utc_now()}
        self.assertEqual([(x["id"], x["next"]) for x in self.run_cli("pending")[1]], [(h, "verify")])
        self.boxes["estate"].put("x", {"To": "partner@example.net", "Subject": "Re: 試しの件"}, labels=("SENT",))
        rc, _, e = self.run_cli("verify", h)
        self.assertEqual((rc, self.store.rights[h]["state"]), (2, "unknown"), e)
        self.assertEqual(self.run_cli("finish", h, "--result", "sent")[0], 2)
        self.boxes["estate"].put("y", {"To": "partner@example.net", sam.MARK: h}, labels=("SENT",))
        rc, o, _ = self.run_cli("verify", h)
        self.assertEqual((rc, o[0]["gmail_message_id"], self.store.rights[h]["state"]), (0, "y", "sent"))
        self.store.rights[h]["state"] = "unknown"
        for result in ("failed", "sent"):
            rc, _, e = self.run_cli("finish", h, "--result", result, "--already-replied")
            self.assertEqual((rc, self.store.rights[h]["state"]), (2, "unknown"))
            self.assertIn("--already-replied", e)
        self.assertEqual(self.run_cli("finish", h, "--result", "failed", "--note", "無い")[0], 0)
        self.assertEqual((self.store.rights[h]["state"], self.boxes["estate"].sends), ("released", 0))

    def test_unreadable_check_leaves_it_pressed(self):
        aid = self.pressed()
        self.boxes["admin"].unreadable = True
        with self.assertRaises(sa.SendApprovalError):
            self.send(aid)
        self.assertEqual((self.store.rows[aid]["state"], self.boxes["estate"].sends), ("pressed", 0))

    def test_rejected_is_failed_and_next_version_is_allowed(self):
        aid = self.pressed()
        self.boxes["estate"].fail = sam.SendRejected("Gmail が断りました（400）")
        self.assertEqual(self.send(aid)["state"], "failed")
        self.assertEqual(self.create()["version"], 2)

    def test_no_answer_and_not_in_sent_stops_as_unknown(self):
        aid = self.pressed()
        self.boxes["estate"].fail = sam.SendUncertain("返事なし")
        rc, o, _ = self.run_cli_nosleep("send", aid, "--by", "工兵")
        self.assertEqual((rc, o[0]["state"], self.boxes["estate"].sends), (3, "unknown", 1))
        rc, _, _ = self.run_cli("send", aid, "--by", "工兵")
        self.assertEqual((rc, self.boxes["estate"].sends), (2, 1))
        rc, _, e = self.run_cli_nosleep("verify", aid)
        self.assertEqual((rc, self.store.rows[aid]["state"]), (2, "unknown"))
        rc, _, _ = self.run_cli("finish", aid, "--result", "sent")
        self.assertEqual(rc, 2)
        self.assertEqual(self.closed, [])

    def run_cli_nosleep(self, *argv):
        with patch.object(sa.time, "sleep"), patch.object(sa.send, "__kwdefaults__", {**sa.send.__kwdefaults__, "sleep": lambda s: None}), patch.object(sa.verify, "__kwdefaults__", {"sleep": lambda s: None}):
            return self.run_cli(*argv)

    def test_lost_answer_but_in_sent_is_sent(self):
        aid = self.pressed()
        self.boxes["estate"].lose = True
        self.assertEqual((self.send(aid)["state"], self.boxes["estate"].sends), ("sent", 1))

    def test_lost_answer_is_not_matched_to_the_same_text_sent_by_another(self):
        aid = self.pressed()
        box = self.boxes["estate"]
        same = {**self.store.rows[aid], "id": "sa-ffffffffffffffff"}  # 中身は全部同じで、別の回に送った物

        def lost(raw, thread, before):  # 送る前の確かめの後に、同じ文のメールが別に出た
            box.sends += 1
            for gid, mark in (("x", {}), ("y", {sam.MARK: same["id"]})):
                box.put(gid, {"To": "partner@example.net", "Subject": "Re: 試しの件", "In-Reply-To": ORIGINAL, **mark}, labels=("SENT",), at=int(sam.time.time() * 1000), raw=sam.build_mime(same, []))
            raise sam.SendUncertain("返事なし")
        with patch.object(box, "send", lost):
            r = self.send(aid)
        self.assertEqual((r["state"], r.get("evidence"), box.sends), ("unknown", None, 1))

    def test_trial_stop_before_and_after(self):
        aid = self.pressed("--trial")
        r = self.send(aid, trial_stop="before")
        self.assertEqual((r["state"], self.boxes["estate"].sends), ("unknown", 0))
        self.setUp()
        aid = self.pressed("--trial")
        r = self.send(aid, trial_stop="after")
        self.assertEqual((r["state"], self.boxes["estate"].sends), ("unknown", 1))
        rc, o, _ = self.run_cli("verify", aid)
        self.assertEqual((rc, o[0]["state"], self.boxes["estate"].sends, self.closed), (0, "sent", 1, [aid]))
        self.setUp()
        with self.assertRaises(sa.SendApprovalError):
            self.send(self.pressed(), trial_stop="before")

    def test_killed_process_is_stopped_by_the_watch(self):
        aid = self.pressed()
        self.store.rows[aid].update(state="sending", claimed_at=sa.utc_now(-sa.STUCK_MIN - 1))
        rc, _, _ = self.run_cli("check")
        self.assertEqual((rc, self.store.rows[aid]["state"]), (0, "unknown"))
        _, o, _ = self.run_cli("pending")
        self.assertEqual([(x["id"], x["next"]) for x in o], [(aid, "verify")])
        self.store.rows[aid]["finished_at"] = sa.utc_now(-60)
        self.assertEqual(self.run_cli("check")[0], 1)

    def test_terminated_process_stops_as_unknown(self):
        aid = self.pressed()
        self.boxes["estate"].fail = SystemExit(143)
        with self.assertRaises(SystemExit):
            self.send(aid)
        self.assertEqual(self.store.rows[aid]["state"], "unknown")

    def test_different_sent_copy_is_unknown(self):
        aid = self.pressed()
        box = self.boxes["estate"]
        real = box.raw
        with patch.object(box, "raw", lambda gid: (real(gid)[0], sam.build_mime({**self.store.rows[aid], "body": "別の文"}, []))):
            r = self.send(aid)
        self.assertEqual(r["state"], "unknown")
        self.assertEqual(r["evidence"]["gmail_message_id"], "sent1")

    def test_mail_built_wrong_is_not_sent(self):
        aid = self.pressed()
        with patch.object(sam, "build_mime", lambda row, files: sam.MIMEText("別の文", "plain", "utf-8").as_bytes()):
            r = self.send(aid)
        self.assertEqual((r["state"], self.boxes["estate"].sends), ("failed", 0))

    def test_mismatch_sees_every_field(self):
        data = b"abc"
        att = {"name": "資料.pdf", "mime": "application/pdf", "size": 3, "sha256": sam.hashlib.sha256(data).hexdigest(), "source": "file", "ref": "r"}
        row = {"id": "sa-0123456789abcdef", "body": "本文", "mail": {"from": "a@example.com", "to": ["b@example.com"], "cc": ["c@example.com"], "bcc": ["d@example.com"], "subject": "件名", "in_reply_to": ORIGINAL, "references": [ORIGINAL], "attachments": [att]}}
        raw = sam.build_mime(row, [(att, data)])
        self.assertEqual(sam.mismatch(row, raw), "")
        m = row["mail"]
        for word, other in {
            "版の印の見出し": {"id": "sa-ffffffffffffffff"}, "本文": {"body": "x"}, "差出人": {"mail": {**m, "from": "z@example.com"}}, "宛先": {"mail": {**m, "to": ["z@example.com"]}},
            "Cc": {"mail": {**m, "cc": []}}, "Bcc": {"mail": {**m, "bcc": []}}, "件名": {"mail": {**m, "subject": "x"}}, "返信先": {"mail": {**m, "in_reply_to": "<z@example.com>"}},
        }.items():
            self.assertEqual(sam.mismatch({**row, **other}, raw), word)
        for change in ({"name": "別.pdf"}, {"mime": "text/plain"}, {"sha256": "0" * 64}):
            self.assertEqual(sam.mismatch({**row, "mail": {**m, "attachments": [{**att, **change}]}}, raw), "添付")

    def test_claim_and_pending_point_to_send(self):
        aid = self.pressed()
        self.assertEqual(self.run_cli("claim", aid, "--by", "x")[0], 2)
        self.assertEqual(self.run_cli("pending")[1][0]["next"], "send")


class GmailTest(unittest.TestCase):
    def box(self, answer):
        g = sam.Google("x.json", opener=answer)
        g.access = "t"
        return sam.Mailbox("estate", g)

    def test_search_follows_every_page_or_stops(self):
        def pages(*sizes):
            def f(req, timeout=0):
                q = sam.urllib.parse.parse_qs(sam.urllib.parse.urlparse(req.full_url).query)
                n = int(q.get("pageToken", ["0"])[0])
                more = {"nextPageToken": str(n + 1)} if n + 1 < len(sizes) else {}
                return io.BytesIO(json.dumps({"messages": [{"id": f"{n}-{i}"} for i in range(sizes[n])], **more}).encode())
            return f
        for sizes, ok in (((100, 100, 100), True), ((100,) * 5, True), ((100, 100, 100, 100, 90, 10), True), ((100, 100, 100, 100, 90, 20), False), ((100,) * 5 + (1,), False), ((100,) * 5 + (0,), False), ((100,) * 9, False)):
            with self.subTest(sizes):
                if ok:
                    self.assertEqual(len(self.box(pages(*sizes)).search("in:sent")), sum(sizes))
                else:
                    with self.assertRaises(sam.MailUnreadable):
                        self.box(pages(*sizes)).search("in:sent")

    def test_late_request_is_not_made(self):
        def no(req, timeout=0):
            raise AssertionError("送る要求を出した")
        with self.assertRaises(sam.SendLate):
            self.box(no).send(b"x", None, sam.time.time() - 1)

    def test_errors_after_the_request_are_split(self):
        def http(code):
            def f(req, timeout=0):
                raise urllib.error.HTTPError("u", code, "x", {}, None)
            return f

        def cut(req, timeout=0):
            raise TimeoutError()
        for code, kind in ((400, sam.SendRejected), (403, sam.SendRejected), (429, sam.SendRejected), (408, sam.SendUncertain), (500, sam.SendUncertain), (503, sam.SendUncertain)):
            with self.subTest(code), self.assertRaises(kind):
                self.box(http(code)).send(b"x", None, NEVER)
        with self.assertRaises(sam.SendUncertain):
            self.box(cut).send(b"x", None, NEVER)
        with self.assertRaises(sam.SendUncertain):
            self.box(lambda req, timeout=0: io.BytesIO(b"{}")).send(b"x", None, NEVER)

    def test_send_puts_raw_and_thread(self):
        seen = {}

        def ok(req, timeout=0):
            seen.update(json.loads(req.data))
            return io.BytesIO(b'{"id":"a","threadId":"t"}')
        self.assertEqual(self.box(ok).send(b"x\xff", "t", NEVER)["id"], "a")
        self.assertEqual((base64.urlsafe_b64decode(seen["raw"]), seen["threadId"]), (b"x\xff", "t"))


class DeskTest(unittest.TestCase):
    def test_db_asks_to_wait(self):
        def refuse(req, timeout=0):
            raise urllib.error.HTTPError("u", 400, "x", {}, io.BytesIO(b'{"message":"send_rights: the sender may still be running (wait 30 minutes)"}'))
        store = sa.Store({"JARVIS_SUPABASE_URL": "https://x.example", "JARVIS_SUPABASE_SERVICE_ROLE_KEY": "k"}, opener=refuse)
        with self.assertRaises(sa.SendApprovalError) as c:
            store.resolve_right("sd-0123456789abcdef", "released", None, "")
        self.assertIn("30分", str(c.exception))

    def test_close_desk_reports_only_what_was_confirmed(self):
        row = {"id": "sa-0123456789abcdef", "mail": {"triage_id": "triage-1"}}
        with patch.dict(sa.os.environ, ENV):
            self.assertIn("送信済み", sa.close_desk(row, opener=lambda r, timeout=0: io.BytesIO(b'{"ok":true}')))
            self.assertIn("未確認", sa.close_desk(row, opener=lambda r, timeout=0: io.BytesIO(b'{"ok":false}')))
        self.assertEqual(sa.close_desk({"mail": {"triage_id": None}}), "")


if __name__ == "__main__":
    unittest.main()
