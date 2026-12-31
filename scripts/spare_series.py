#!/usr/bin/env python3
"""余り枠④⑤⑥。precheck --series handover|tools|kpi で1件だけ選ぶ（AI・更新・送信なし）。

next は窓によらず候補を見るだけ。precheck は共通の窓が開いた時だけ exit 0。
完了後 mark --series ... --id ... --evidence ... で記録する（kpi は --result も）。設定・状態はリポ外。
⑥ kpi は Jarvis ダッシュボードの /kpi/all（カードの並ぶ画面。/kpi はボード）と /kpi/red をボット用ログインで読み、直す KPI を1件選ぶ。
"""
import argparse
import base64
import html as htmllib
from html.parser import HTMLParser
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
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

import spare_window

REPO = Path(__file__).resolve().parents[1]
SERIES = ("handover", "tools", "kpi")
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


# ---------- ⑥ KPI の直し（/kpi/all・/kpi/red を読むだけ。値はこの端末の出力にだけ出す） ----------

KPI_CARDS_PAGE = "/kpi/all"  # 12/23 PR #1315 から /kpi はボード。カードはここ（アイテム589）
KPI_RED_PAGE = "/kpi/red"
KPI_NO_RED_TEXT = "今赤の信号はありません"  # /kpi/red が0件の時に出す文
KPI_PAGES = (KPI_CARDS_PAGE, KPI_RED_PAGE)
KPI_TIERS = {"red": 0, "red_streak": 1, "yellow": 2, "unconnected": 3}
KPI_COLOR = {"red": "赤", "red_streak": "続く赤", "yellow": "黄", "unconnected": "未接続"}
KPI_HOLD_DAYS = {"fixed": 3, "waiting": 7, "skipped": 7}  # 直した物は値が動くのを3日待つ。人待ち・見送りは7日で戻す
KPI_RESULT_LABEL = {"fixed": "直した（PR）", "waiting": "人待ち", "skipped": "見送り"}
KPI_ENV_KEYS = ("JARVIS_DASHBOARD_URL", "JARVIS_SUPABASE_URL", "JARVIS_DASHBOARD_LOGIN_EMAIL", "JARVIS_DASHBOARD_PASSWORD")
COOKIE_CHUNK = 3180  # @supabase/ssr の Cookie の分割の大きさ


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def text_of(fragment):
    """タグとコメントを外した文字。空白は1つにまとめる。"""
    if fragment is None:
        return None
    parser = _Text()
    parser.feed(fragment)
    parser.close()
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip() or None


def element(body, tag, cls):
    """class に cls を含む最初の <tag> の中身（同じタグの入れ子を数える）。無ければ None。"""
    start = re.search(r"<%s\b[^>]*\bclass=\"(?:[^\"]*\s)?%s(?:\s[^\"]*)?\"[^>]*>" % (tag, re.escape(cls)), body)
    if not start:
        return None
    depth, pos = 1, start.end()
    pattern = re.compile(r"<(/?)%s\b[^>]*>" % tag)
    while depth:
        m = pattern.search(body, pos)
        if not m:
            return body[start.end():]
        depth += -1 if m[1] else 1
        pos = m.end()
        if not depth:
            return body[start.end():m.start()]


def attr(attrs, name):
    """開始タグの属性の値。順番や他の属性（data-* など）によらない。無ければ空。"""
    m = re.search(r"(?:^|\s)%s=\"([^\"]*)\"" % re.escape(name), attrs)
    return htmllib.unescape(m[1]) if m else ""


def fact(body, label):
    """<dt>目標</dt><dd ...>…</dd> の dd の中身と class。"""
    m = re.search(r"<dt>%s</dt>\s*<dd(?:\s+class=\"([^\"]*)\")?[^>]*>(.*?)</dd>" % re.escape(label), body, re.S)
    return (text_of(m[2]), m[1] or "") if m else (None, "")


def parse_kpi_cards(page):
    """/kpi/all の HTML からカードを読む。印は画面と同じ（sig-red/yellow/green/none）。"""
    cards = []
    for m in re.finditer(r"<article\b([^>]*)>(.*?)</article>", page, re.S):
        classes, elem_id, body = attr(m[1], "class").split(), attr(m[1], "id"), m[2]
        signal = next((c[4:] for c in classes if c.startswith("sig-")), "")
        if "kpi-card" not in classes or not signal or not elem_id.startswith("kpi-"):
            continue
        card_id = elem_id[4:]
        target, _ = fact(body, "目標")
        fresh, fresh_cls = fact(body, "鮮度")
        definition = element(body, "details", "kpi-def") or ""
        paragraphs = re.findall(r"<p(?:\s+class=\"([^\"]*)\")?>(.*?)</p>", definition, re.S)
        href = re.search(r"<a class=\"kpi-more\" href=\"([^\"]+)\"", body)
        cards.append({
            "card_id": card_id,
            "signal": signal,
            "name": text_of((re.search(r"<h3>(.*?)</h3>", body, re.S) or [None, None])[1]),
            "label": text_of(element(body, "span", "kpi-sig")),
            "value": text_of(element(body, "span", "kpi-big")),
            "value_label": text_of(element(body, "p", "kpi-value-label")),
            "goal": text_of(element(body, "span", "kpi-meter-text") or element(body, "p", "kpi-gap")),
            "target": target,
            "updated": fresh,
            "stale": "kpi-stale" in fresh_cls,
            "issue": text_of(element(body, "p", "kpi-issue")),
            "owner_wait": text_of(element(body, "a", "kpi-owner") or element(body, "p", "kpi-owner")),
            "definition": " ".join(t for c, p in paragraphs if "meta" not in (c or "") for t in [text_of(p)] if t) or None,
            "source": next((text_of(p) for c, p in paragraphs if "meta" in (c or "")), None),
            "href": htmllib.unescape(href[1]) if href else None,
        })
    return cards


def parse_red_streaks(page):
    """/kpi/red の「今赤」の表（最初の表）。解消した赤（details の中）は読まない。"""
    # RSC の生データ（<script> の中の JSON）にも同じ語があるので、先に除いて日時の形だけ拾う
    head = re.sub(r"<script\b.*?</script>", "", page.split("<details", 1)[0], flags=re.S)
    table = element(head, "table", "prop-event-table") or ""
    collected = re.search(r"最後に集めた時刻\s*(?:<!-- -->)?\s*(\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2})", head)
    rows = []
    # 見出しの行は td が無いので下の数で落ちる。kr-label はスマホ用の項目名で、値ではないので外す
    table = re.sub(r"<span\b[^>]*\bclass=\"kr-label\"[^>]*>.*?</span>", "", table, flags=re.S)
    for m in re.finditer(r"<tr\b([^>]*)>(.*?)</tr>", table, re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", m[2], re.S)
        link = re.search(r"href=\"/kpi/red/([^\"]+)\"", m[2])
        if len(cells) < 7 or not link:
            continue
        stage = text_of(cells[5]) or ""
        rows.append({"red_id": htmllib.unescape(link[1]), "title": text_of(cells[0]), "captain": text_of(cells[1]),
                     "first_red": text_of(cells[2]), "days": text_of(cells[3]), "latest": text_of(cells[4]),
                     "stage": stage, "next_look": text_of(cells[6]), "over_line": "red-over" in attr(m[1], "class").split(),
                     "owner_wait": "判断待ち" in stage or "🙏" in stage,
                     "lowered": "黄に下げた" in stage})
    return rows, (collected[1].strip() if collected else None)


def kpi_items(cards, reds, red_collected, base_url=""):
    """赤 > 続く赤 > 黄 > 未接続 の順で直す候補。松野さんの判断待ちは飛ばす（skipped に理由）。"""
    items, skipped = [], []
    for c in cards:
        if c["card_id"] == "red_streaks" and reds:
            continue  # 中身の1件ずつを「続く赤」で出す
        if c["signal"] in ("red", "yellow"):
            tier = c["signal"]
        elif c["signal"] == "none" and "未接続" in (c["label"] or ""):
            tier = "unconnected"
        else:
            continue
        item = {"id": "card:" + c["card_id"], "kind": "card", "tier": tier, "color": KPI_COLOR[tier],
                "name": c["name"], "reason": c["label"], "value": c["value"], "value_label": c["value_label"],
                "goal": c["goal"], "target": c["target"], "updated": c["updated"], "stale": c["stale"],
                "issue": c["issue"], "owner_wait": c["owner_wait"], "definition": c["definition"],
                "source": c["source"], "url": base_url + "/kpi/all#kpi-" + c["card_id"],
                "detail_url": base_url + c["href"] if (c["href"] or "").startswith("/") else c["href"]}
        (skipped if c["owner_wait"] else items).append(item)
    for r in reds:
        tier = "yellow" if r["lowered"] else "red_streak"
        item = {"id": "red:" + r["red_id"], "kind": "red_streak", "tier": tier, "color": KPI_COLOR[tier],
                "name": r["title"], "reason": "続いた日数 " + (r["days"] or "?").replace("⚠", "").strip() + ("・線越え" if r["over_line"] else ""),
                "value": r["latest"], "target": "赤が消える（🟢 の投稿か、8日赤が来ない。516 は元の見張りの回復でも可）", "updated": red_collected,
                "first_red": r["first_red"], "stage": r["stage"], "captain": r["captain"], "next_look": r["next_look"],
                "definition": "Slack の 🔴 を信号ごとにまとめ、初めて赤の日から今日までの暦日を数える（/kpi/red の数え方）",
                "source": "Supabase red_signals・red_signal_stage（GHA red-streaks.yml・1日3回）",
                "url": base_url + "/kpi/red/" + r["red_id"]}
        if r["owner_wait"]:
            item["owner_wait"] = r["stage"]
        (skipped if r["owner_wait"] else items).append(item)
    order = {id(i): n for n, i in enumerate(items)}
    items.sort(key=lambda i: (KPI_TIERS[i["tier"]], order[id(i)]))
    return items, [{"id": i["id"], "name": i["name"], "why": "判断・操作待ち: " + str(i["owner_wait"]).rstrip(" →")}
                   for i in skipped]


def env_files():
    custom = os.environ.get("SPARE_KPI_ENV_FILE")
    if custom:
        return [Path(custom).expanduser()]
    return [REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"]


def kpi_env():
    """ダッシュボードのボット用ログイン。環境変数を先に、無ければ .env.jarvis_private。値は出力しない。"""
    keys = KPI_ENV_KEYS + ("JARVIS_SUPABASE_ANON_KEY", "JARVIS_SUPABASE_PUBLISHABLE_KEY", "JARVIS_SUPABASE_PROJECT_REF")
    env = {k: os.environ[k] for k in keys if os.environ.get(k)}
    for path in env_files():
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*(.*)$", line)
            if m and m[1] in keys and m[1] not in env:
                value = m[2].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                if value:
                    env[m[1]] = value
        break
    if any(not env.get(k) for k in KPI_ENV_KEYS) or not (env.get("JARVIS_SUPABASE_ANON_KEY") or env.get("JARVIS_SUPABASE_PUBLISHABLE_KEY")):
        raise ValueError("kpi_env_missing")
    return env


def auth_cookie(ref, session):
    """@supabase/ssr と同じ形（base64- ＋ base64url の JSON。大きければ .0 .1 … に分ける）。"""
    name = "sb-" + ref + "-auth-token"
    value = "base64-" + base64.urlsafe_b64encode(json.dumps(session).encode()).decode().rstrip("=")
    chunks = [value[i:i + COOKIE_CHUNK] for i in range(0, len(value), COOKIE_CHUNK)]
    if len(chunks) == 1:
        return name + "=" + value
    return "; ".join("%s.%d=%s" % (name, i, chunk) for i, chunk in enumerate(chunks))


def http(url, data=None, headers=None, limit=8_000_000):
    request = Request(url, data=data, headers={"User-Agent": "spare-series-kpi", **(headers or {})})
    with urlopen(request, timeout=60) as response:
        return response.geturl(), response.read(limit).decode("utf-8", errors="replace")


def fetch_kpi_pages(env):
    """Supabase のパスワード認証で Cookie を作り、/kpi/all と /kpi/red の HTML を取る（読むだけ）。"""
    supabase = env["JARVIS_SUPABASE_URL"].rstrip("/")
    key = env.get("JARVIS_SUPABASE_ANON_KEY") or env["JARVIS_SUPABASE_PUBLISHABLE_KEY"]
    body = json.dumps({"email": env["JARVIS_DASHBOARD_LOGIN_EMAIL"], "password": env["JARVIS_DASHBOARD_PASSWORD"]}).encode()
    _, raw = http(supabase + "/auth/v1/token?grant_type=password", body,
                  {"apikey": key, "Content-Type": "application/json"}, limit=200_000)
    session = json.loads(raw)
    if not session.get("access_token"):
        raise ValueError("kpi_login_failed")
    ref = env.get("JARVIS_SUPABASE_PROJECT_REF") or re.match(r"https://([^.]+)\.", supabase + ".")[1]
    cookie = auth_cookie(ref, session)
    base = env["JARVIS_DASHBOARD_URL"].rstrip("/")
    pages = {}
    for path in KPI_PAGES:
        final, text = http(base + path, headers={"Cookie": cookie})
        if final.rstrip("/") != (base + path).rstrip("/"):
            raise ValueError("kpi_redirected")  # ログイン画面へ戻された
        pages[path] = text
    return base, pages


def read_kpi():
    """(候補, 飛ばした物, 見た数)。読めない・カードが0枚は ValueError（基準なしと扱わない）。"""
    base, pages = fetch_kpi_pages(kpi_env())
    cards = parse_kpi_cards(pages[KPI_CARDS_PAGE])
    if not cards:
        raise ValueError("kpi_cards_not_found")
    reds, collected = parse_red_streaks(pages[KPI_RED_PAGE])
    if not reds and KPI_NO_RED_TEXT not in pages[KPI_RED_PAGE]:
        raise ValueError("kpi_reds_not_found")  # 表の形が変わって読めないのを「赤なし」にしない
    items, skipped = kpi_items(cards, reds, collected, base)
    return items, skipped, len(cards) + len(reds)


def kpi_hold(record, now):
    """mark の記録が今も効いているか（効いている間は候補にしない）。"""
    until = record.get("until") if isinstance(record, dict) else None
    try:
        return bool(until) and datetime.fromisoformat(until) > now
    except (TypeError, ValueError):
        return True  # 壊れた記録は、念のため飛ばしたままにする（同じカードを連打しない）


def select_kpi(items, state, exclude=(), now=None):
    now = now or datetime.now(timezone.utc)
    done = state.get("completed", {})
    held = []
    for item in items:
        record = done.get(item["id"])
        if item["id"] in exclude:
            held.append({"id": item["id"], "name": item["name"], "why": "config の kpi_exclude"})
        elif record and kpi_hold(record, now):
            held.append({"id": item["id"], "name": item["name"],
                         "why": KPI_RESULT_LABEL.get(record.get("result"), "記録あり") + "（" + str(record.get("until")) + " まで）"})
    held_ids = {h["id"] for h in held}
    eligible = [i for i in items if i["id"] not in held_ids]
    return eligible, held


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


def kpi_config(root):
    config = spare_window.read_json(root / "config.json", {})
    exclude = config.get("kpi_exclude", []) if isinstance(config, dict) else None
    if not isinstance(exclude, list) or any(not isinstance(value, str) for value in exclude):
        raise ValueError("invalid_kpi_exclude")
    return set(exclude)


def inspect_kpi(state, root, now=None):
    """⑥。読めない時は open 扱いの印（unreadable）を返し、呼び出し側が窓と合わせて起こす。"""
    exclude = kpi_config(root)
    if state.get("active"):
        # 工兵が直し中の1件を返す（読み直さない）
        return {"series": "kpi", "next": state["active"], "reason": "candidate", "seen": 0, "new": 1}
    try:
        items, owner_wait, seen = read_kpi()
    except Exception as exc:
        # 本文・資格情報は出さない。型だけ。
        return {"series": "kpi", "next": None, "reason": "kpi_unreadable", "error_type": type(exc).__name__,
                "error": str(exc) if isinstance(exc, ValueError) and str(exc).startswith("kpi_") else None,
                "seen": 0, "new": 0, "unreadable": True}
    eligible, held = select_kpi(items, state, exclude, now)
    return {"series": "kpi", "next": eligible[0] if eligible else None,
            "reason": "candidate" if eligible else "no_candidate", "seen": seen, "new": len(eligible),
            "candidates": [{"id": i["id"], "color": i["color"], "name": i["name"], "reason": i["reason"]} for i in eligible[:10]],
            "skipped": owner_wait + held}


def inspect(series, repo, root, claim=False, window=None):
    state_path = root / (series + ".json")
    state = read_state(state_path)
    observations = None
    if series == "kpi":
        result = inspect_kpi(state, root)
        item = result["next"]
        result["open"] = bool(item) or bool(result.get("unreadable"))
    else:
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
        wants = result["open"]
        result["open"] = wants and window.get("open", False)
        if not window.get("open"):
            result["reason"] = "window_closed"
        elif result.get("unreadable"):
            result["reason"] = "kpi_unreadable"  # 読めないのを「候補なし」にしない。起こして調べる
        else:
            result["reason"] = "work_available" if result["open"] else "no_candidate"
        if result["open"] and item:
            state["active"] = item
            spare_window.write_json(state_path, state)
    return result


def mark(series, root, item_id, evidence, result=None, now=None):
    path = root / (series + ".json")
    state = read_state(path)
    active = state.get("active")
    if series == "kpi":
        # ⑥ は着手していないカードにも「人待ち」「見送り」を残せる（大佐が見て判断した時）。
        if result not in KPI_HOLD_DAYS or not evidence.strip() or not re.fullmatch(r"(?:card|red):[\w.-]+", item_id):
            raise ValueError("kpi は --result fixed|waiting|skipped と card:/red: の ID と根拠が必要です")
        now = now or datetime.now(timezone.utc)
        item = active if active and active["id"] == item_id else {"id": item_id}
        state.setdefault("completed", {})[item_id] = {
            "item": item, "result": result, "evidence": evidence, "at": now.isoformat(),
            "until": (now + timedelta(days=KPI_HOLD_DAYS[result])).isoformat()}
        if active and active["id"] == item_id:
            state.pop("active")
        spare_window.write_json(path, state)
        return {"series": series, "marked": item_id, "result": result,
                "until": state["completed"][item_id]["until"]}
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
            p.add_argument("--result", choices=sorted(KPI_HOLD_DAYS),
                           help="kpi だけ: fixed=直した（PR・3日後に再対象）／waiting=人待ち・skipped=見送り（理由・7日後に再対象）")
    args = parser.parse_args(argv)
    root = state_dir()
    try:
        with locked(root):
            if args.command == "mark":
                result = mark(args.series, root, args.id, args.evidence, args.result)
            else:
                result = inspect(args.series, REPO, root, claim=args.command == "precheck")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.series == "kpi" and args.command != "mark":
            # 定時の見張り（jarvis_schedule_watch）が拾う最後の行
            line = "seen=%d new=%d" % (result.get("seen") or 0, result.get("new") or 0)
            if result.get("unreadable"):
                line += " error=" + (result.get("error") or result.get("error_type") or "unreadable")
            print(line)
        return 0 if args.command == "mark" or result["open"] else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"open": False, "reason": "state_or_selection_unavailable", "error_type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
