#!/usr/bin/env python3
"""余り枠④⑤。precheck --series handover|tools で1件だけ選ぶ（AI・更新・送信なし）。

next は窓によらず候補を見るだけ。precheck は共通の窓が開いた時だけ exit 0。
完了後 mark --series ... --id ... --evidence ... で記録する。設定・状態はリポ外。
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import getpass
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from urllib.request import Request, urlopen

import spare_window

REPO = Path(__file__).resolve().parents[1]
SERIES = ("handover", "tools")
HOME_PATH = re.compile(r"/(?:Users|home)/[^/\s\"']+")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
VERSION = re.compile(r"(?<![\d.])(\d+\.\d+(?:\.\d+)?)(?![\w.-])")


def state_dir():
    return Path(os.environ.get("SPARE_SERIES_DIR", str(Path.home() / ".jarvis_state/spare_series"))).expanduser()


def run(command):
    """stdout のみ。環境やエラー全文を出力しない。シェルは使わない。"""
    result = subprocess.run(command, capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise ValueError("command_failed")
    return result.stdout.strip()


def tracked(repo):
    return run(["git", "-C", str(repo), "ls-files", "-z"]).split("\0")


def handover_items(repo, files, personal_literals=()):
    """内容は返さず、パス・点数・理由だけ。個人名はローカル設定で補える。"""
    repo = Path(repo)
    known = set(files)
    basenames = {Path(f).name for f in known}
    items = []
    for name in sorted(known):
        path = repo / name
        if not name.startswith(("scripts/", "launchd/")) or path.suffix not in (".py", ".sh", ".plist", ".js"):
            continue
        if "/tests/" in name or path.is_symlink() or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        reasons = []
        def add(points, reason):
            reasons.append((points, reason))
        if HOME_PATH.search(text):
            add(5, "ホームの絶対パス")
        if EMAIL.search(text) or any(value and value in text for value in personal_literals):
            add(5, "個人情報らしき直書き（要目視確認）")
        if re.search(r"pyautogui|osascript|System Events|--headed|headless\s*[=:]\s*False|unlock-keychain", text):
            add(6, "画面・ロック解除への依存")
        if "selenium" in text.lower() and not re.search(r"--headless|headless\s*=\s*True", text):
            add(4, "Seleniumの画面不要動作が不明")
        if re.search(r"\.env|os\.environ|os\.getenv|load_dotenv|(?:TOKEN|PASSWORD|API_KEY)\s*=\s*[\"']", text) and not re.search(r"jarvis_env|jarvis_config|env_loader", text):
            add(2, "設定・秘密の読込方法を確認")
        stem = path.stem
        has_test = bool(basenames.intersection(("test_" + stem + ".py", stem + ".test.ts", stem + ".test.js")))
        if not has_test:
            add(2, "対応するテストが見つからない")
        documented = any(str(Path(name).parent / doc) in known for doc in ("README.md", stem + ".md"))
        if not documented and not re.search(r"argparse|--help|[Uu]sage:|使い方", text):
            add(2, "近くのREADME・使い方が見つからない")
        if reasons:
            items.append({"id": name, "path": name, "score": sum(p for p, _ in reasons),
                          "reasons": [r for _, r in reasons]})
    return sorted(items, key=lambda i: (-i["score"], i["path"]))


def version(text):
    match = VERSION.search(text)
    if not match:
        raise ValueError("version_unrecognized")
    return match[1]


def version_key(text):
    parts = tuple(int(n) for n in text.split("."))
    return parts + (0,) * (3 - len(parts))


def python_allows(requires, pyver):
    """PyPI の requires_python（例 ">=3.10" ">=3.7,!=3.8.*"）を今の Python が満たすか。読めない句は満たす扱い。"""
    py = tuple(pyver[:3])
    for clause in (requires or "").split(","):
        match = re.fullmatch(r"\s*(~=|==|!=|<=|>=|<|>)\s*(\d+(?:\.\d+)*)(\.\*)?\s*", clause)
        if not match:
            continue
        op, ver, star = match.groups()
        want = tuple(int(n) for n in ver.split("."))
        if star or op == "~=":
            prefix = want if star else want[:-1]
            head_ok = py[:len(prefix)] == prefix
            if op == "==" and not head_ok or op == "!=" and head_ok:
                return False
            if op == "~=" and (not head_ok or py < want):
                return False
            continue
        want = (want + (0, 0, 0))[:3]
        if not {"==": py == want, "!=": py != want, "<=": py <= want, ">=": py >= want,
                "<": py < want, ">": py > want}[op]:
            return False
    return True


def latest_for_python(data, pyver):
    """PyPI JSON の releases から、取り下げでない配布物があり今の Python で入る最新の安定版。"""
    ok = [v for v, files in (data.get("releases") or {}).items()
          if re.fullmatch(r"\d+\.\d+(?:\.\d+)?", v)
          and any(not f.get("yanked") and python_allows(f.get("requires_python"), pyver) for f in files)]
    return max(ok, key=version_key) if ok else None


def fetch(url):
    request = Request(url, headers={"User-Agent": "spare-series-version-check", "Accept": "application/json"})
    with urlopen(request, timeout=8) as response:
        return response.read(5_000_000).decode("utf-8")


def requirement_names(repo, files):
    names = {"pip", "selenium", "playwright", "requests"}
    for name in files:
        if not re.fullmatch(r"requirements[^/]*\.txt", Path(name).name):
            continue
        path = Path(repo) / name
        if path.is_symlink() or not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[.*?\])?\s*(?:[<>=!~;#]|$)", line)
            if match:
                names.add(re.sub(r"[-_.]+", "-", match[1]).lower())
    return sorted(names)


def tool_specs(repo, files):
    specs = [
        {"name": "python3", "command": [sys.executable, "--version"], "kind": "python",
         "source": "https://www.python.org/downloads/", "release_notes": "https://www.python.org/downloads/"},
        {"name": "claude", "command": ["claude", "--version"], "kind": "npm",
         "source": "https://registry.npmjs.org/@anthropic-ai%2Fclaude-code/latest",
         "release_notes": "https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md"},
        {"name": "orca", "command": [os.environ.get("ORCA_CLI_COMMAND", "orca"), "--version"], "kind": "github",
         "source": "https://api.github.com/repos/stablyai/orca/releases/latest",
         "release_notes": "https://github.com/stablyai/orca/releases"},
        {"name": "gh", "command": ["gh", "--version"], "kind": "github",
         "source": "https://api.github.com/repos/cli/cli/releases/latest", "release_notes": "https://github.com/cli/cli/releases"},
        {"name": "node", "command": ["node", "--version"], "kind": "node",
         "source": "https://nodejs.org/dist/index.json", "release_notes": "https://nodejs.org/en/blog/release"},
        {"name": "uv", "command": ["uv", "--version"], "kind": "github",
         "source": "https://api.github.com/repos/astral-sh/uv/releases/latest", "release_notes": "https://github.com/astral-sh/uv/releases"},
    ]
    for name in requirement_names(repo, files):
        specs.append({"name": "pip:" + name, "package": name, "kind": "pypi",
                      "source": "https://pypi.org/pypi/" + name + "/json",
                      "release_notes": "https://pypi.org/project/" + name + "/#history"})
    return specs


def inspect_tool(spec):
    name = spec["name"]
    installed = None
    try:
        if spec["kind"] == "pypi":
            installed = importlib.metadata.version(spec["package"])
        else:
            command = spec["command"]
            if not shutil.which(command[0]):
                return {"name": name, "status": "not_installed"}
            installed = version(run(command))
        raw = fetch(spec["source"])
        kind = spec["kind"]
        if kind == "python":
            versions = re.findall(r"Python (3\.\d+\.\d+)(?![\w.])", raw)
            latest = max(versions, key=version_key)
        else:
            data = json.loads(raw)
            if kind == "github":
                latest = version(data["tag_name"])
            elif kind == "node":
                stable = [row["version"].lstrip("v") for row in data
                          if re.fullmatch(r"v?\d+\.\d+\.\d+", row.get("version", ""))]
                latest = max(stable, key=version_key)
            else:
                latest = data["info"]["version"] if kind == "pypi" else data["version"]
        if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", installed) or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", latest):
            raise ValueError("non_stable_version")
        newer = version_key(latest) > version_key(installed)
        notes = spec["release_notes"]
        if kind == "python":
            notes = "https://www.python.org/downloads/release/python-" + latest.replace(".", "") + "/"
        elif kind == "node":
            notes = "https://nodejs.org/en/blog/release/v" + latest
        elif kind == "github" and str(data.get("html_url", "")).startswith("https://github.com/"):
            notes = data["html_url"]
        elif kind == "pypi":
            links = data["info"].get("project_urls") or {}
            notes = next((url for key, url in links.items()
                          if re.search(r"changelog|release.?notes|changes", key, re.I)
                          and isinstance(url, str) and url.startswith("https://")), notes)
        result = {"id": name + ":" + installed + "->" + latest, "name": name, "installed": installed,
                  "latest": latest, "status": "newer_available" if newer else "current_or_ahead",
                  "release_notes": notes, "source": spec["source"]}
        if kind == "pypi" and newer and data.get("releases"):
            # 最新版が今の Python を外していると、ここでは入らない（例: pip 26.1+ は 3.10+）。id は変えずに添える。
            reachable = latest_for_python(data, sys.version_info)
            if reachable != latest:
                result["latest_for_this_python"] = reachable
                result["python"] = "%d.%d.%d" % tuple(sys.version_info[:3])
        return result
    except importlib.metadata.PackageNotFoundError:
        return {"name": name, "status": "not_installed"}
    except Exception as exc:
        # HTTP本文やコマンドstderrは秘密を含み得るため表示しない。
        return {"name": name, "installed": installed, "status": "unavailable", "error_type": type(exc).__name__}


def tools_items(repo, files):
    with ThreadPoolExecutor(max_workers=6) as pool:
        observations = list(pool.map(inspect_tool, tool_specs(repo, files)))
    items = [i for i in observations if i["status"] == "newer_available"]
    # 順位は基盤CLI、次にrequirementsの名前順。最新版は安定版。変更はしない。
    return items, observations


def select(items, state):
    if state.get("active"):
        return state["active"]
    done = state.get("completed", {})
    return next((item for item in items if item["id"] not in done), None)


def read_state(path):
    """完了履歴が壊れた場合に空の履歴へ戻して再選択しない。"""
    if not path.exists():
        return {"completed": {}}
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("completed"), dict):
        raise ValueError("invalid_state")
    active = state.get("active")
    if active is not None and (not isinstance(active, dict) or not isinstance(active.get("id"), str)):
        raise ValueError("invalid_active")
    return state


@contextmanager
def locked(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "selection.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def inspect(series, repo, root, claim=False, window=None):
    state_path = root / (series + ".json")
    state = read_state(state_path)
    observations = None
    if state.get("active"):
        items = []
    else:
        files = tracked(repo)
        if series == "handover":
            config = spare_window.read_json(root / "config.json", {})
            extra = config.get("personal_literals", []) if isinstance(config, dict) else None
            if not isinstance(extra, list) or any(not isinstance(value, str) for value in extra):
                raise ValueError("invalid_personal_literals")
            literals = [Path.home().name, getpass.getuser()] + extra
            try:
                literals.append(run(["git", "-C", str(repo), "config", "--get", "user.name"]))
            except (ValueError, OSError, subprocess.TimeoutExpired):
                pass
            items = handover_items(repo, files, literals)
        else:
            items, observations = tools_items(repo, files)
    item = select(items, state)
    result = {"series": series, "open": bool(item), "next": item, "reason": "candidate" if item else "no_candidate"}
    if observations is not None:
        result["observations"] = observations
        result["python_environment"] = str(Path(sys.executable).resolve())
    if claim:
        window = window if window is not None else spare_window.status("claude", record=False)
        result["window"] = window
        result["open"] = bool(item) and window.get("open", False)
        result["reason"] = "work_available" if result["open"] else "window_closed" if not window.get("open") else "no_candidate"
        if result["open"]:
            state["active"] = item
            spare_window.write_json(state_path, state)
    return result


def mark(series, root, item_id, evidence):
    path = root / (series + ".json")
    state = read_state(path)
    active = state.get("active")
    if not active or active["id"] != item_id or not evidence.strip():
        raise ValueError("activeのIDと完了根拠が必要です")
    state.setdefault("completed", {})[item_id] = {"item": active, "evidence": evidence,
                                                   "at": datetime.now(timezone.utc).isoformat()}
    state.pop("active")
    spare_window.write_json(path, state)
    return {"series": series, "completed": item_id}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("precheck", "next", "mark"):
        p = sub.add_parser(command)
        p.add_argument("--series", required=True, choices=SERIES)
        if command == "mark":
            p.add_argument("--id", required=True)
            p.add_argument("--evidence", required=True, help="PR URL、確認結果と横展開案の所在（秘密は書かない）")
    args = parser.parse_args(argv)
    root = state_dir()
    try:
        with locked(root):
            if args.command == "mark":
                result = mark(args.series, root, args.id, args.evidence)
            else:
                result = inspect(args.series, REPO, root, claim=args.command == "precheck")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if args.command == "mark" or result["open"] else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"open": False, "reason": "state_or_selection_unavailable", "error_type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
