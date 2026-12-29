#!/usr/bin/env python3
"""アイテム745: 登録人数の集計を読むだけで取り、暗号化して置く（GitHub Actions 用・AI なし・送信なし）。

公開リポなので、件数はログにも平文の artifact にも出さない。開ける鍵は Mac の ~/.jarvis_state/item745/。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ENV = ("KAMIOOYA_QA_SHADOW_URL", "KAMIOOYA_QA_SHADOW_ANON_KEY", "KAMIOOYA_QA_SHADOW_TOKEN")
CERT = Path(__file__).resolve().parents[1] / "config" / "item745" / "shadow_cert.pem"


def fetch(url: str, anon: str, token: str, opener=urllib.request.urlopen) -> dict:
    req = urllib.request.Request(
        url.rstrip("/") + "/rest/v1/rpc/qa_registration_shadow_read",
        data=b"{}", method="POST",
        headers={"apikey": anon, "Authorization": f"Bearer {anon}", "Content-Type": "application/json",
                 "x-shadow-token": token, "User-Agent": "item745-shadow"},
    )
    with opener(req, timeout=60) as res:
        body = json.load(res)
    if not isinstance(body, dict) or body.get("ok") is not True:
        raise RuntimeError("読み口が拒否しました（鍵を確認してください）")
    if not body.get("days") or "sheet_approvals" not in body or not body.get("as_of"):
        raise RuntimeError("返事の形が足りません")
    return body


def encrypt(data: bytes, out: Path, cert: Path = CERT) -> None:
    subprocess.run(["openssl", "smime", "-encrypt", "-aes256", "-binary", "-outform", "DER", "-out", str(out), str(cert)],
                   input=data, check=True)


def main() -> int:
    missing = [n for n in ENV if not os.environ.get(n)]
    if len(missing) == len(ENV):
        print("::warning::secret が未登録のため、今日は集計していません（照合では欠測になります）")
        return 0
    if missing:
        print(f"::error::secret が足りません: {', '.join(missing)}")
        return 1
    try:
        body = fetch(*(os.environ[n] for n in ENV))
    except Exception as e:  # 例外の文には URL などが入り得るので型だけ出す
        print(f"::error::集計を読めませんでした（{type(e).__name__}）")
        return 1
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "shadow.p7m")
    encrypt(json.dumps(body, ensure_ascii=False).encode(), out)
    print("集計を暗号化して保存しました")
    return 0


if __name__ == "__main__":
    sys.exit(main())
