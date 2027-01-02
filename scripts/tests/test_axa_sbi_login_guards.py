"""AXA のログイン拒否検知・SBI証券のメンテナンス検知（ブラウザ・金融機関には触れない。ページは差し替え）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import jarvis_axa_balance as axa
except ImportError:  # CI などで playwright が無い時
    axa = None


class _Page:
    def __init__(self, body: str):
        self.body = body

    def inner_text(self, _sel: str) -> str:
        return self.body


@unittest.skipIf(axa is None, "playwright が無い環境")
class AxaLoginRejectedTest(unittest.TestCase):
    def test_visible_error_is_login_rejected(self) -> None:
        page = _Page("ログインID(メールアドレス）またはパスワードが正しくありません。(code:LG-020)")
        self.assertTrue(axa.login_rejected(page))

    def test_always_visible_2fa_notice_does_not_hide_rejection(self) -> None:
        body = "【お知らせ】ログイン時の2段階認証について\nログインID(メールアドレス）またはパスワードが正しくありません。"
        self.assertTrue(axa.login_rejected(_Page(body)))

    def test_mfa_screen_is_not_rejection(self) -> None:
        self.assertFalse(axa.login_rejected(_Page("認証コードの送信先選択 またはパスワードが正しくありません")))

    def test_plain_page_is_not_rejection(self) -> None:
        self.assertFalse(axa.login_rejected(_Page("積立金の状況")))


if __name__ == "__main__":
    unittest.main()
