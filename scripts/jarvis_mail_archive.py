"""メール控えルールの既存正本への入口（認証・送信は行わない）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "215_kamiooya/C1_cursor/1b_Cursorマニュアル"))
from gmail_archive_bcc import apply_archive_bcc, assert_archive_bcc  # noqa: E402,F401
