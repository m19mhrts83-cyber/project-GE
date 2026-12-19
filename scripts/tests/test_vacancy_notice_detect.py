"""vacancy_notice_detect.py（解約通知メールの見張り）。架空のメールだけ。Gmail には触れない。"""
import os
import sys
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vacancy_notice_detect as vn  # noqa: E402

CFG = {
    "self_senders": ["owner@example.com"],
    "managers": [{"name": "管理A", "from": ["kanri-a.example.jp"], "properties": ["ハイツ山"]},
                 {"name": "管理B", "from": ["b@example.net"], "properties": ["コーポ川I", "コーポ川II"]}],
    "properties": [{"name": "ハイツ山", "aliases": []},
                   {"name": "コーポ川I", "aliases": ["コーポ川Ⅰ"]},
                   {"name": "コーポ川II", "aliases": ["コーポ川Ⅱ"]}],
}


def mail(subject, body="", frm="担当 <tanto@kanri-a.example.jp>", id="m1", at="2026-06-01T10:00+09:00"):
    return {"id": id, "subject": subject, "body": body, "from": frm, "received_at": at}


class ClassifyTests(unittest.TestCase):
    def test_strong_notice_from_manager(self):
        h = vn.classify(mail("【ハイツ山】203号室 解約届受理のご連絡", "退去予定日は7月31日です"), CFG)
        self.assertEqual((h["kind"], h["score"]), ("解約通知", 3))
        self.assertEqual((h["property"], h["room"]), (["ハイツ山"], ["203"]))

    def test_unknown_sender_and_self_are_ignored(self):
        self.assertIsNone(vn.classify(mail("解約通知", frm="x@other.example"), CFG))
        self.assertIsNone(vn.classify(mail("解約通知", frm="owner@example.com"), CFG))

    def test_roman_numeral_two_is_not_one(self):
        h = vn.classify(mail("≪解約精算のご報告≫コーポ川Ⅱ 105", "退去立会が完了", frm="b@example.net"), CFG)
        self.assertEqual(h["property"], ["コーポ川II"])
        self.assertEqual(h["score"], 2)

    def test_recruiting_thread_is_not_a_start(self):
        h = vn.classify(mail("Re: 【ハイツ山】101号室 募集のご案内", "退去日は未定"), CFG)
        self.assertEqual(h["score"], 0)

    def test_words_only_in_quote_do_not_count(self):
        body = "承知しました。 -----Original message----- From: owner 解約届 の件"
        self.assertIsNone(vn.classify(mail("Re: 鍵の件", body), CFG))

    def test_no_body_text_in_result(self):
        h = vn.classify(mail("解約のお知らせ 102号室", "契約者名：山田太郎 退去日 8/1"), CFG)
        self.assertNotIn("山田", str(h))


class RunTests(unittest.TestCase):
    def test_groups_first_mail_per_room(self):
        msgs = [mail("【ハイツ山】203号室 解約通知", id="a", at="2026-06-01T10:00+09:00"),
                mail("Re: 【ハイツ山】203号室 解約通知", "退去日の件", id="b", at="2026-06-05T10:00+09:00"),
                mail("【ハイツ山】105号室 解約通知", id="c", at="2026-06-06T10:00+09:00")]
        res = vn.run(CFG, date(2026, 5, 1), None, 1, fetch=lambda q: msgs)
        self.assertIn("from:kanri-a.example.jp", res["query"])
        self.assertEqual([(g["key"], g["first_id"], len(g["ids"])) for g in res["groups"]],
                         [("ハイツ山|203", "a", 2), ("ハイツ山|105", "c", 1)])

    def test_missing_config_is_an_error_not_empty(self):
        with mock.patch.dict(os.environ, {"VACANCY_NOTICE_CONFIG": ""}), self.assertRaises(RuntimeError):
            vn.load_config("")


class NotifyTests(unittest.TestCase):
    def _cfg(self):
        return dict(CFG, properties=[dict(p, short="山") if p["name"] == "ハイツ山" else p for p in CFG["properties"]])

    def test_slack_line_is_one_line_without_subject(self):
        items = [{"property": ["ハイツ山"], "room": ["203"], "best_score": 3, "first_at": "2026-06-01T10:00+09:00",
                  "first_subject": "【ハイツ山】203号室 解約届 家賃52,000円 山田様", "draft": {"status": "下書きできた"}},
                 {"property": ["コーポ川II"], "room": [], "best_score": 2, "first_at": "2026-06-03T09:00+09:00"}]
        line = vn.slack_line(items, self._cfg())
        self.assertEqual(line, "【515 空室検知】山 203号室・解約通知（6/1）・下書きあり／コーポ川II 号室不明・退去後の精算（6/3）")
        self.assertNotIn("\n", line)
        self.assertNotIn("山田", line)
        self.assertNotIn("円", line)
        many = [dict(items[1], room=[str(100 + i)]) for i in range(5)]
        self.assertTrue(vn.slack_line(many, CFG).endswith("／ほか2件"))

    def _precheck(self, td, msgs, posts, ok=True, extra=()):
        def fake_post(ch, text):
            posts.append((ch, text))
            return ok
        cfgp = Path(td) / "cfg.json"
        cfgp.write_text(__import__("json").dumps(CFG, ensure_ascii=False), encoding="utf-8")
        with mock.patch.dict(os.environ, {"VACANCY_NOTICE_STATE_DIR": td}), \
                mock.patch.object(vn, "gmail_search", side_effect=lambda q: msgs), \
                mock.patch.object(vn, "post_slack", side_effect=fake_post), \
                mock.patch("sys.stdout", new=__import__("io").StringIO()):
            return vn.main(["--precheck", "--notify", "--config", str(cfgp), "--since", "2026-05-01", *extra])

    def test_precheck_notify_only_on_hits_and_retries(self):
        import tempfile

        hit = [mail("【ハイツ山】203号室 解約通知", id="a")]
        with tempfile.TemporaryDirectory() as td:
            posts = []
            self.assertEqual(self._precheck(td, [], posts), 1)
            self.assertEqual(posts, [])  # 外れは何も出さない
            self.assertEqual(self._precheck(td, hit, posts, ok=False), 0)
            self.assertEqual(len(posts), 1)  # 出せなかった
            self.assertEqual(self._precheck(td, hit, posts), 1)  # 同じ部屋は新しくないが、出し直す
            self.assertEqual([c for c, _ in posts], ["hub", "hub"])
            self.assertTrue(posts[-1][1].startswith("【515 空室検知】ハイツ山 203号室・解約通知"))
            self.assertEqual(self._precheck(td, hit, posts), 1)
            self.assertEqual(len(posts), 2)  # 出せた後は出さない

    def test_failure_goes_to_ops_once(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            posts = []
            with mock.patch.object(vn, "run", side_effect=RuntimeError("admin token が無い")):
                self.assertEqual(self._precheck(td, [], posts), 2)
                self.assertEqual(self._precheck(td, [], posts), 2)
            self.assertEqual([c for c, _ in posts], ["ops"])
            self.assertNotIn("token", posts[0][1])


if __name__ == "__main__":
    unittest.main()
