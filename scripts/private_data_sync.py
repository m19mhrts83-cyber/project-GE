# -*- coding: utf-8 -*-
"""公開リポに入れないファイルを非公開リポ project-GE-private と行き来させる（Mac 用・2026-11-14）。

公開リポ（~/git-repos）では config/private_paths.txt の場所を .gitignore で外している。
ファイル自体は Mac の同じ場所に置いたままにして、スクリプトのパスは変えない。
非公開リポの clone（既定 ~/git-repos-private/project-GE-private）に同じ相対パスで写して push する。
写す範囲は config/private_sync_paths.txt（.jarvis_state/ は名前を出した小さな記録だけ。
ブラウザのプロファイル・Cookie・キャッシュは写さない）。1 ファイル 20MB を超えるものも写さない。

  push    : 非公開 clone を最新にしてから、公開側の作業フォルダと見比べる（2026-12-06 直し）
            - Mac 側だけ変わった（または非公開側に無い）→ 非公開へ写し、commit・push
            - 非公開側だけ変わった（PR でマージした等）→ 非公開を正として Mac 側へ戻す
            - 両方で変わった・判断できない → どちらも触らず残し、#ai-hub に1行（同じ衝突は1回だけ）
            「変わった」は前回そろった時の中身（基準。clone の .git/jarvis_private_sync_state.json）と比べる。
            基準が無いファイルは、Mac 側の中身が非公開側の過去版と一致すれば非公開側が新しい、
            非公開側の最後のコミットが「sync from Mac」なら Mac 側の編集、それ以外は判断できないとする。
            pull できない時は何も写さない（古い非公開側に対して判断しない）
  restore : 非公開 clone → 公開側の作業フォルダへ、無いファイルだけ戻す（上書きしない）

消したファイルは非公開側では消さない（誤って消したときに戻せるように）。整理は非公開リポで手で行う。
main の自動追従（launchd/main_checkout_sync_runner.sh）が 30 分ごとに push → ff → restore の順で呼ぶ。
"""
from __future__ import annotations

import argparse
import filecmp
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PATTERNS = REPO / "config" / "private_sync_paths.txt"
MAX_BYTES = 20 * 1024 * 1024
DEFAULT_PRIVATE = Path.home() / "git-repos-private" / "project-GE-private"


def private_dir() -> Path:
    return Path(os.environ.get("PRIVATE_DATA_REPO_DIR") or DEFAULT_PRIVATE).expanduser()


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, check=check,
                          capture_output=True, text=True)


def public_files() -> list[str]:
    """公開側の作業フォルダにある、private_sync_paths に当たるファイル（追跡中・未追跡とも）。"""
    out = _git(REPO, "ls-files", "-z", "--cached", "--others", "--ignored",
               f"--exclude-from={PATTERNS}").stdout
    return sorted({p for p in out.split("\0") if p and small_file(REPO / p)})


def small_file(p: Path) -> bool:
    return p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_BYTES


def private_files(dst: Path) -> list[str]:
    out = []
    for p in dst.rglob("*"):
        if p.is_file() and ".git" not in p.relative_to(dst).parts:
            rel = p.relative_to(dst).as_posix()
            if rel != "README.md":
                out.append(rel)
    return sorted(out)


def copy_newer(src_root: Path, dst_root: Path, rels: list[str], *, overwrite: bool, dry: bool) -> list[str]:
    done = []
    for rel in rels:
        s, d = src_root / rel, dst_root / rel
        if d.exists() and (not overwrite or filecmp.cmp(s, d, shallow=False)):
            continue
        done.append(rel)
        if not dry:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
    return done


SYNC_MSG = "sync from Mac"
STATE_NAME = "jarvis_private_sync_state.json"
POST = REPO / "scripts" / "jarvis_slack_webhook_post.py"


def blob_hash(p: Path) -> str:
    """git の blob と同じハッシュ（非公開側の過去版と見比べるため）。"""
    data = p.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def state_path(dst: Path) -> Path:
    gd = _git(dst, "rev-parse", "--absolute-git-dir", check=False).stdout.strip()
    return Path(gd or dst / ".git") / STATE_NAME


def load_state(dst: Path) -> dict:
    try:
        st = json.loads(state_path(dst).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    st.setdefault("base", {})
    st.setdefault("notified", {})
    return st


def save_state(dst: Path, st: dict) -> None:
    state_path(dst).write_text(json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True),
                                           encoding="utf-8")


def history_blobs(dst: Path, rel: str) -> set[str]:
    """非公開側でこのファイルが取ったことのある中身（blob ハッシュ）。"""
    out = _git(dst, "log", "--no-abbrev", "--raw", "--no-renames", "--format=", "--", rel, check=False).stdout
    blobs = set()
    for ln in out.splitlines():
        parts = ln.split("\t", 1)[0].split()
        if len(parts) >= 4 and ln.startswith(":"):
            blobs.update(b for b in parts[2:4] if b.strip("0"))
    return blobs


def last_commit_subject(dst: Path, rel: str) -> str:
    return _git(dst, "log", "-1", "--format=%s", "--", rel, check=False).stdout.strip()


def decide(dst: Path, rel: str, mac: str, prv: str, base: str | None) -> str:
    """中身が違う 1 ファイルの扱い: push（Mac→非公開）／pull（非公開→Mac）／conflict。"""
    if base == prv:
        return "push"  # 非公開側は前回のまま、Mac 側だけ変わった
    if base == mac:
        return "pull"  # Mac 側は前回のまま、非公開側だけ変わった
    if mac in history_blobs(dst, rel):
        return "pull"  # Mac 側は非公開側の過去版のまま＝非公開側が新しい
    if base is None and last_commit_subject(dst, rel).startswith(SYNC_MSG):
        return "push"  # 非公開側の今の版は Mac から来たもの＝Mac 側の編集
    return "conflict"


def notify_hub(text: str) -> None:
    """#ai-hub へ1行。失敗しても同期は止めない。"""
    try:
        subprocess.run([sys.executable, str(POST), "--channel", "hub", "--agent", "000", "--text", text],
                       cwd=REPO, check=False, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"private push: Slack へ出せず {e}", file=sys.stderr)


def notify_once(st: dict, key: str, sig: str, text: str) -> None:
    if st["notified"].get(key) == sig:
        return
    notify_hub(text)
    st["notified"][key] = sig


def plan_push(dst: Path, rels: list[str], st: dict) -> tuple[list[str], list[str], list[str]]:
    to_private, to_mac, conflicts = [], [], []
    for rel in rels:
        s, d = REPO / rel, dst / rel
        mac = blob_hash(s)
        if not d.exists():
            to_private.append(rel)  # 非公開側に無い（新しいファイル）。消したものは戻さない方針なのでそのまま上げる
            continue
        prv = blob_hash(d)
        if mac == prv:
            st["base"][rel] = mac
            st["notified"].pop(f"conflict:{rel}", None)
            continue
        way = decide(dst, rel, mac, prv, st["base"].get(rel))
        {"push": to_private, "pull": to_mac, "conflict": conflicts}[way].append(rel)
    return to_private, to_mac, conflicts


def cmd_push(dst: Path, dry: bool) -> int:
    st = load_state(dst)
    r = _git(dst, "pull", "-q", "--ff-only", check=False)
    if r.returncode != 0:
        print(f"private push: 非公開側を最新にできないので写さない {r.stderr.strip()[:200]}", file=sys.stderr)
        if not dry:
            notify_once(st, "pull_failed", "1", "【要手当て】非公開同期: project-GE-private を pull できず、"
                        "Mac からの写しを止めている（~/Library/Logs/jarvis_main_checkout_sync/sync.log）")
            save_state(dst, st)
        return 1
    st["notified"].pop("pull_failed", None)
    rels = public_files()
    to_private, to_mac, conflicts = plan_push(dst, rels, st)
    print(f"private push: {len(rels)} 件中 非公開へ {len(to_private)} 件・Mac へ戻す {len(to_mac)} 件"
          f"・衝突 {len(conflicts)} 件" + ("（dry-run）" if dry else ""))
    for rel in to_mac:
        print(f"  Mac へ戻す（非公開側が新しい）: {rel}")
    for rel in conflicts:
        print(f"  衝突（両方で変更・触らない）: {rel}")
    if dry:
        return 0
    for rel in to_private:
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst / rel)
        st["base"][rel] = blob_hash(dst / rel)
    for rel in to_mac:
        shutil.copy2(dst / rel, REPO / rel)
        st["base"][rel] = blob_hash(REPO / rel)
    new_conf = {}
    for rel in conflicts:
        sig = f"{blob_hash(REPO / rel)}:{blob_hash(dst / rel)}"
        if st["notified"].get(f"conflict:{rel}") != sig:
            new_conf[rel] = sig
    if new_conf:
        first = next(iter(new_conf))
        more = f" ほか{len(new_conf) - 1}件" if len(new_conf) > 1 else ""
        notify_hub(f"【要判断】非公開同期: Mac と project-GE-private の両方で変わったので上書きせず残した "
                   f"{first}{more}（どちらかに揃えるまで止める・一覧は sync.log）")
        for rel, sig in new_conf.items():
            st["notified"][f"conflict:{rel}"] = sig
    save_state(dst, st)
    rc = 0
    if to_private:
        _git(dst, "add", "--", *to_private)
        if _git(dst, "diff", "--cached", "--quiet", check=False).returncode != 0:
            _git(dst, "commit", "-q", "-m", f"{SYNC_MSG} ({len(to_private)} files)")
    if _git(dst, "rev-list", "--count", "@{u}..HEAD", check=False).stdout.strip() not in ("", "0"):
        r = _git(dst, "push", "-q", check=False)
        if r.returncode != 0:
            print(f"private push: push 失敗 {r.stderr.strip()[:200]}", file=sys.stderr)
            rc = 1
    return rc


# 311 送信前品質係: input/ の依頼 MD は処理後 input/processed/ へ移る。非公開 clone には
# input/ 側が残るので、そのまま restore すると毎回 input/ へ戻って再判定・再通知が続く（2026-11-21）。
INBOX_311 = ("docs/AIエージェントチーム/300_品質・タスク運用管理室/311_送信前品質係/input/")


def already_processed(rel: str, repo: Path = REPO) -> bool:
    """311 の依頼 MD で、processed/ に同名（同名_時刻・error_ 付き含む）の処理済みがあるか。"""
    if not rel.startswith(INBOX_311):
        return False
    name = rel[len(INBOX_311):]
    if "/" in name or not name.startswith("2") or not name.endswith(".md"):
        return False
    processed = repo / INBOX_311 / "processed"
    if not processed.is_dir():
        return False
    stem = name[:-3]
    return (processed / name).exists() or (processed / f"error_{name}").exists() \
        or any(processed.glob(f"{stem}_*.md")) or any(processed.glob(f"error_{stem}_*.md"))


def cmd_restore(dst: Path, dry: bool) -> int:
    rels = [r for r in private_files(dst) if not already_processed(r)]
    back = copy_newer(dst, REPO, rels, overwrite=False, dry=dry)
    print(f"private restore: {len(back)} 件を戻す" + ("（dry-run）" if dry else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["push", "restore"])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    dst = private_dir()
    if not (dst / ".git").exists():
        print(f"private: {dst} に非公開リポの clone が無い（スキップ）")
        return 0
    if a.mode == "push":
        return cmd_push(dst, a.dry_run)
    return cmd_restore(dst, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
