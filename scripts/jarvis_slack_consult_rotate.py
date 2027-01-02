#!/usr/bin/env python3
"""#consult の通知先（Incoming Webhook）の作り直しを、値を出さずに進める（2027-01-03 アイテム622）。

順番（1つずつ動かす。どれも値は表示しない。起動引数にも載せない）:
  store      クリップボードの新しい Webhook を 1Password（エージェント保管庫）へ入れる。人の Touch ID で動く。
             入れたらクリップボードを空にする。既に同じ題名の項目があれば何もしない。
  check-new  1Password の新しい値が読めて、Slack が有効と返すか（空の中身を送り invalid_payload なら有効）。
  check-old  .env.jarvis_private に残っている古い値へ空の中身を送り、失効したか（no_service／404 等）を見る。
  gha        GitHub Actions の secret SLACK_WEBHOOK_AI_TEAM_CONSULT を 1Password の新しい値で上書きする。
  retire-env .env.jarvis_private の CONSULT 行を消し、移した先を書いた注記に置き換える（.bak は触らない）。
  ps         いま動いている全プロセスの起動引数と環境に、新旧どちらの値も無いかを数だけで見る。

空の中身を送るのは Slack が「中身が無い」と断るだけで、チャンネルには何も出ない。
差し替え（相手の環境で変える所）: config/op/slack_consult.env の保管庫ID、--repo、--env-file
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

KEY = "SLACK_WEBHOOK_AI_TEAM_CONSULT"
ROOT = Path(__file__).resolve().parent.parent
OP_ENV = ROOT / "config" / "op" / "slack_consult.env"
OP = os.environ.get("OP_BIN") or "/usr/local/bin/op"
PRIVATE_ENV = Path(os.environ.get("JARVIS_PRIVATE_ENV_FILE") or Path.home() / "git-repos" / ".env.jarvis_private")
PREFIX = "https://hooks.slack.com/services/"
KEYCHAIN_SERVICE = os.environ.get("JARVIS_OP_KEYCHAIN_SERVICE") or "op-sa-jarvis-agents"


def _ref() -> str:
    for line in OP_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith(KEY + "="):
            return line.split("=", 1)[1].strip()
    raise SystemExit(f"{OP_ENV} に {KEY} がありません")


def _vault() -> str:
    return _ref().split("/")[2]


def _sa_env() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("OP_SERVICE_ACCOUNT_TOKEN"):
        tok = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-a", os.environ.get("USER", ""), "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True, text=True,
        ).stdout.strip()
        if not tok:
            raise SystemExit(f"キーチェーン {KEYCHAIN_SERVICE} からトークンを読めない")
        env["OP_SERVICE_ACCOUNT_TOKEN"] = tok
    return env


def _read_new() -> str:
    r = subprocess.run([OP, "read", _ref()], capture_output=True, text=True, env=_sa_env())
    if r.returncode != 0:
        raise SystemExit("1Password から読めない（項目がまだ無い・権限が無い）")
    return r.stdout.strip()


def _read_env_value() -> str:
    if not PRIVATE_ENV.is_file():
        return ""
    for line in PRIVATE_ENV.read_text(encoding="utf-8").splitlines():
        m = re.match(rf"^\s*(?:export\s+)?{KEY}=(.*)$", line)
        if m:
            return m.group(1).strip().strip("'\"")
    return ""


def _probe(url: str) -> str:
    """空の中身を送って Slack の返事の文だけ返す（値は返さない）。"""
    if not url.startswith(PREFIX):
        return "形が Webhook でない"
    req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as res:  # noqa: S310
            return f"HTTP {res.status} {res.read(200).decode('utf-8', 'replace').strip()}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code} {e.read(200).decode('utf-8', 'replace').strip()}"
    except Exception as e:  # noqa: BLE001
        return f"通信エラー {type(e).__name__}"


def cmd_store(_: argparse.Namespace) -> int:
    env = {k: v for k, v in os.environ.items() if k not in ("OP_SERVICE_ACCOUNT_TOKEN", "OP_CONNECT_HOST", "OP_CONNECT_TOKEN")}
    listed = subprocess.run([OP, "item", "list", "--vault", _vault(), "--format", "json"], capture_output=True, text=True, env=env)
    if listed.returncode != 0:
        print("1Password に入れない（アプリのロック解除・Touch ID を確かめる）", file=sys.stderr)
        return 3
    if any(i.get("title") == KEY for i in json.loads(listed.stdout or "[]")):
        print(f"{KEY} は既に保管庫にある。何もしない（作り直す時は先に古い項目を人が消す）")
        return 0
    value = subprocess.run(["/usr/bin/pbpaste"], capture_output=True, text=True).stdout.strip()
    if not value.startswith(PREFIX):
        print("クリップボードが Slack の Webhook の形でない。コピーし直して、もう一度", file=sys.stderr)
        return 2
    item = {"title": KEY, "category": "PASSWORD",
            "fields": [{"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "value": value}]}
    r = subprocess.run([OP, "item", "create", "--vault", _vault(), "-"], input=json.dumps(item),
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        print("1Password に入れられなかった（値は出していない）", file=sys.stderr)
        return 1
    subprocess.run(["/usr/bin/pbcopy"], input="", text=True)
    print(f"入れた: 保管庫「エージェント」の {KEY}。クリップボードは空にした")
    return 0


def cmd_check_new(_: argparse.Namespace) -> int:
    res = _probe(_read_new())
    ok = "invalid_payload" in res or "no_text" in res
    print(f"新しい値: {res} → {'有効' if ok else '要確認'}")
    return 0 if ok else 1


def cmd_check_old(_: argparse.Namespace) -> int:
    old = _read_env_value()
    if not old:
        print(".env に古い値が無い（retire-env 済み）。確かめるなら retire-env の前に動かす")
        return 2
    res = _probe(old)
    dead = any(w in res for w in ("no_service", "invalid_token", "channel_not_found", "HTTP 404", "HTTP 410", "HTTP 403"))
    print(f"古い値: {res} → {'失効' if dead else 'まだ生きている（Slack の画面で古い Webhook を消す）'}")
    return 0 if dead else 1


def cmd_gha(a: argparse.Namespace) -> int:
    value = _read_new()
    r = subprocess.run(["gh", "secret", "set", KEY, "-R", a.repo], input=value, capture_output=True, text=True)
    print(f"GHA secret {KEY}（{a.repo}）: {'上書きした' if r.returncode == 0 else '失敗'}")
    return r.returncode


def cmd_retire_env(_: argparse.Namespace) -> int:
    text = PRIVATE_ENV.read_text(encoding="utf-8")
    note = f"# {KEY} は 2027-01-03 に作り直して 1Password へ移した（config/op/slack_consult.env・アイテム622）"
    new, n = re.subn(rf"^\s*(?:export\s+)?{KEY}=.*$", note, text, flags=re.M)
    if n == 0:
        print(".env に CONSULT 行は無い。何もしない")
        return 0
    mode = PRIVATE_ENV.stat().st_mode
    tmp = PRIVATE_ENV.with_name(PRIVATE_ENV.name + ".item622.tmp")
    tmp.write_text(new, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, PRIVATE_ENV)
    print(f".env の CONSULT 行 {n} 件を注記に置き換えた（.bak は触っていない）")
    return 0


def cmd_ps(_: argparse.Namespace) -> int:
    vals = []
    try:
        vals.append(("新", _read_new()))
    except SystemExit:
        print("新しい値: 1Password から読めない（数えない）")
    old = _read_env_value()
    if old:
        vals.append(("旧", old))
    out = subprocess.run(["/bin/ps", "-axww", "-o", "command="], capture_output=True, text=True).stdout
    out_e = subprocess.run(["/bin/ps", "-E", "-axww", "-o", "command="], capture_output=True, text=True).stdout
    ng = 0
    for name, v in vals:
        a = out.count(v) if v else 0
        e = max(out_e.count(v) - a, 0) if v else 0
        print(f"{name}: 起動引数 {a} 件／環境 {e} 件")
        ng |= a > 0
    print(f"起動引数に {KEY}= の形: {out.count(KEY + '=')} 件")
    return 1 if ng else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("store", cmd_store), ("check-new", cmd_check_new), ("check-old", cmd_check_old),
                     ("retire-env", cmd_retire_env), ("ps", cmd_ps)):
        sub.add_parser(name).set_defaults(fn=fn)
    g = sub.add_parser("gha")
    g.add_argument("--repo", default="m19mhrts83-cyber/project-GE")
    g.set_defaults(fn=cmd_gha)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
