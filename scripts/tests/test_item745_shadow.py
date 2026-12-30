"""アイテム745 の並行照合。数はすべて架空。"""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_item745_shadow_compare as cmp  # noqa: E402
import jarvis_item745_shadow_fetch as fetch  # noqa: E402

REPORT_A = """1. **登録人数（今朝7:05）**
   全体90人。有効80・承認待ち7・停止3。前日比は全体±0、有効+2、承認待ち-2。
2. **自動承認**
   累計2人。直近24時間で2人。設定は on のままだ。
3. **承認待ちの7人**"""
REPORT_B = """1. **登録人数**
   90人（有効80・承認待ち7・停止3）。昨日より1人増えた。
3. **自動承認**
   これまでの合計は2人で、設定は on のままだ。"""


def snap(total=90, recorded="2030-01-02T07:05:00+09:00"):
    row = {"total": total, "active": 80, "pending": 7, "stopped": 3, "recorded_at": recorded}
    return {
        "as_of": "2030-01-02T09:06:00+09:00", "mode": "on",
        "days": [{**row, "day": "2030-01-02"},
                 {"day": "2030-01-01", "total": 90, "active": 78, "pending": 9, "stopped": 3, "recorded_at": "2030-01-01T23:05:00+09:00"}],
        "sheet_approvals": [{"status": "approved", "created_at": f"2030-01-0{d}T08:00:00+09:00"} for d in (1, 2, 3)],
    }


def old(text=REPORT_A):
    return {"at": "2030-01-02T09:01:00+09:00", "numbers": cmp.parse_old(text)}


class CompareTest(unittest.TestCase):
    def test_parse_both_wordings(self):
        a, b = cmp.parse_old(REPORT_A), cmp.parse_old(REPORT_B)
        for k, v in {"total": 90, "active": 80, "pending": 7, "stopped": 3, "auto_total": 2, "mode": "on"}.items():
            self.assertEqual((a[k], b[k]), (v, v), k)
        self.assertEqual((a["diff_total"], a["diff_active"], a["diff_pending"]), (0, 2, -2))
        self.assertNotIn("diff_total", b)

    def test_match_uses_old_report_time(self):
        self.assertEqual(cmp.judge(old(), snap(), "2030-01-02")["verdict"], "一致")

    def test_mismatch_and_late_update(self):
        self.assertEqual(cmp.judge(old(), snap(total=91), "2030-01-02")["verdict"], "不一致")
        late = snap(total=91, recorded="2030-01-02T09:05:00+09:00")
        self.assertEqual(cmp.judge(old(), late, "2030-01-02")["verdict"], "保留（時刻ずれ）")

    def test_unreadable_and_missing_are_not_match(self):
        self.assertEqual(cmp.judge(old("今日は読めなかった"), snap(), "2030-01-02")["verdict"], "読めず")
        self.assertEqual(cmp.judge(old(), snap(), "2030-01-09")["verdict"], "読めず")
        self.assertEqual(cmp.judge(None, snap(), "2030-01-02")["verdict"], "欠測")
        self.assertEqual(cmp.judge(old(), None, "2030-01-02")["verdict"], "欠測")


class FetchTest(unittest.TestCase):
    def test_repo_cert_is_public_only(self):
        # .gitignore の *.pem で抜けたことがある。証明書があり、秘密鍵が混ざっていないこと
        text = fetch.CERT.read_text(encoding="ascii")
        self.assertIn("BEGIN CERTIFICATE", text)
        self.assertNotIn("PRIVATE KEY", text)

    def test_rejected_key_raises(self):
        opener = lambda req, timeout: io.BytesIO(json.dumps({"ok": False, "kind": "not_authorized"}).encode())
        with self.assertRaises(RuntimeError):
            fetch.fetch("https://db.test", "a", "t", opener=opener)

    def test_encrypt_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            key, cert, out = (str(Path(d) / n) for n in ("k.pem", "c.pem", "o.p7m"))
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=t",
                            "-keyout", key, "-out", cert], check=True, capture_output=True)
            fetch.encrypt(b'{"total": 90}', Path(out), Path(cert))
            self.assertNotIn(b"total", Path(out).read_bytes())
            plain = subprocess.run(["openssl", "smime", "-decrypt", "-inform", "DER", "-binary", "-in", out, "-inkey", key],
                                   check=True, capture_output=True).stdout
            self.assertEqual(plain, b'{"total": 90}')


if __name__ == "__main__":
    unittest.main()
