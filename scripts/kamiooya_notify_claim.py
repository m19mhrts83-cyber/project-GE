#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""神大家AIナビ: 登録・承認メールの GAS を事務局アカウントへ移す時の、こちら側の設定（2026-12-23、案A）。

運営は、こちらが用意した Apps Script を「コピーを作成」してウェブアプリとしてデプロイし、URL を送るだけ。
合言葉（SHARED_SECRET）は運営に見せない・打たせない。ここで作って、新しい GAS に一度だけ入れる（Code.gs の claim）。

  check   … 新しい URL が動いているか・合言葉が入っているかだけ見る（何も書かない）
  claim   … 合言葉を作って新しい GAS に入れ、.env.jarvis_private の NOTIFY_WEBHOOK_URL_NEXT / NOTIFY_SHARED_SECRET_NEXT に保存
            （今使っている NOTIFY_WEBHOOK_URL / NOTIFY_SHARED_SECRET は変えない＝まだ切り替わらない）
  promote … NEXT を本番の名前へ移し、今の値は *_PREV に残す（松野さんの了承と試し送信の後。publish_raimo_1346.py で反映）

値（URL・合言葉）は画面にもログにも出さない。メールは送らない（試し送信は別に手で行う）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import urllib.request
from pathlib import Path

ENV_FILE = Path.home() / "git-repos" / ".env.jarvis_private"
URL_RE = re.compile(r"^https://script\.google\.com/macros/s/[A-Za-z0-9_\-]{20,}/exec$")
SENDER_NAME = "神・大家さん倶楽部 事務局"


def read_env(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def set_env(path: Path, values: dict[str, str]) -> None:
    """既存の行は書き換え、無ければ末尾に足す。ほかの行はそのまま。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    done = set()
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip() if "=" in line and not line.strip().startswith("#") else None
        if k in values:
            lines[i] = f"{k}={values[k]}"
            done.add(k)
    rest = [k for k in values if k not in done]
    if rest:
        lines.append("# 神大家AIナビ 登録・承認メールの GAS（事務局アカウント、kamiooya_notify_claim.py）")
        lines += [f"{k}={values[k]}" for k in rest]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def call(url: str, data: dict | None, opener=urllib.request.urlopen) -> dict:
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    with opener(req, timeout=60) as r:
        return json.loads(r.read().decode() or "{}")


def check(url: str, opener=urllib.request.urlopen) -> dict:
    if not URL_RE.match(url):
        raise SystemExit("URL の形が違います（https://script.google.com/macros/s/…/exec）")
    got = call(url, None, opener)
    if got.get("service") != "kamiooya-qa-registration-notify":
        raise SystemExit("この URL は登録・承認メールの GAS ではないようです")
    return {"claimed": bool(got.get("claimed"))}


def claim(url: str, env: dict[str, str], opener=urllib.request.urlopen) -> tuple[dict, dict[str, str]]:
    if check(url, opener)["claimed"]:
        raise SystemExit("この GAS にはもう合言葉が入っています（作り直すならコピーからやり直し）")
    secret = secrets.token_urlsafe(48)
    settings = {"ADMIN_TO": env.get("NOTIFY_ADMIN_TO", ""), "APP_URL": env.get("NOTIFY_APP_URL", ""), "SENDER_NAME": SENDER_NAME,
                # 事務局アカウントから送るので返信先は送信元と同じ。空にしておく
                "REPLY_TO": ""}
    if not settings["APP_URL"]:
        raise SystemExit("NOTIFY_APP_URL が未設定です（値は表示しません）")
    got = call(url, {"type": "claim", "new_secret": secret, "settings": settings}, opener)
    if not got.get("ok"):
        raise SystemExit(f"claim が通りませんでした: {got.get('error', '?')}")
    if not check(url, opener)["claimed"]:
        raise SystemExit("claim の後も合言葉が入っていません")
    return got, {"NOTIFY_WEBHOOK_URL_NEXT": url, "NOTIFY_SHARED_SECRET_NEXT": secret}


def promote(env: dict[str, str]) -> dict[str, str]:
    nu, ns = env.get("NOTIFY_WEBHOOK_URL_NEXT", ""), env.get("NOTIFY_SHARED_SECRET_NEXT", "")
    if not nu or not ns:
        raise SystemExit("NOTIFY_*_NEXT がありません（先に claim）")
    return {"NOTIFY_WEBHOOK_URL_PREV": env.get("NOTIFY_WEBHOOK_URL", ""), "NOTIFY_SHARED_SECRET_PREV": env.get("NOTIFY_SHARED_SECRET", ""),
            "NOTIFY_WEBHOOK_URL": nu, "NOTIFY_SHARED_SECRET": ns}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("check", "claim", "promote"))
    ap.add_argument("--url", help="運営から届いたウェブアプリの URL（check / claim）")
    a = ap.parse_args()
    env = read_env(ENV_FILE)
    if a.action == "promote":
        set_env(ENV_FILE, promote(env))
        print("NOTIFY_WEBHOOK_URL / NOTIFY_SHARED_SECRET を新しい GAS に切り替えました（前の値は *_PREV）。次に publish_raimo_1346.py")
        return 0
    url = (a.url or env.get("NOTIFY_WEBHOOK_URL_NEXT", "")).strip()
    if a.action == "check":
        print("新しい GAS: 動いています・合言葉 " + ("入っています" if check(url)["claimed"] else "まだです"))
        return 0
    got, values = claim(url, env)
    set_env(ENV_FILE, values)
    print("新しい GAS に合言葉と設定を入れ、.env.jarvis_private の NOTIFY_*_NEXT に保存しました（入れた項目: "
          + ",".join(got.get("set", [])) + "）。まだ切り替えていません")
    return 0


if __name__ == "__main__":
    sys.exit(main())
