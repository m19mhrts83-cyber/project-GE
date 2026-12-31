#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.32", "markdown>=3.7"]
# ///
"""年の総括など、公開しない資料を Jarvis ダッシュボードの資料ハブへ載せる（アイテム788）。

資料の本体と題名は Supabase の非公開バケット private-materials にだけ置く。公開リポには入れない。
開く所は /materials/year/<年>（ログインした人だけ）。

  uv run --script scripts/private_materials_publish.py <並び.json>            # 点検だけ（何も書かない）
  uv run --script scripts/private_materials_publish.py <並び.json> --apply    # 載せる

並び.json（非公開。資料と同じ所に置く）:
  {"year": "2026", "title": "...", "note": "...", "src": "<資料のフォルダ。並び.json から見た場所>",
   "sections": [{"id": "...", "title": "...", "note": "...", "collapsed": false,
                 "items": [{"path": "v3/a.html", "src": "a.html", "title": "...", "note": "..."}]}],
   "extra": [{"path": "v3/b.png", "src": "b.png"}]}      # 一覧に出さず、リンク先としてだけ置く物

- path は URL になる。HTML 同士の相対リンクが切れないよう、元のフォルダの形に合わせる。切れるリンクがあれば止まる。
- HTML の中の画像・CSS・スクリプトは、ファイルに埋め込む（data: にする）。別ファイルのままだと画面に出ないので止まる。
- .md は読みやすい HTML にして載せる。
- 本体の名前は中身のハッシュ。差し替えても古い本体は残り、台帳（manifest.json）を最後に入れ替える。消す処理は無い。
- 要: JARVIS_SUPABASE_URL と JARVIS_SUPABASE_SERVICE_ROLE_KEY（~/git-repos/.env.jarvis_private）。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import posixpath
import re
import unicodedata
from html.parser import HTMLParser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

BUCKET = "private-materials"
MAX_BYTES = 50 * 1024 * 1024  # Supabase 側の1ファイルの上限
TYPES = {
    ".html": "text/html",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".zip": "application/zip",
}
ENV_FILE = Path.home() / "git-repos" / ".env.jarvis_private"
CSS_URL_RE = re.compile(r"""url\(\s*["']?([^"')]+)""", re.I)
MD_CSS = (
    "body{font-family:-apple-system,'Hiragino Sans',sans-serif;line-height:1.8;max-width:920px;"
    "margin:0 auto;padding:20px;color:#1f2937;overflow-wrap:anywhere}"
    "h1,h2,h3{line-height:1.4}table{border-collapse:collapse;display:block;overflow-x:auto}"
    "th,td{border:1px solid #cbd5e1;padding:6px 10px;vertical-align:top;min-width:5em}"
    "th{background:#f1f5f9}code{background:#f1f5f9;padding:1px 4px}pre{overflow-x:auto}"
)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def md_to_html(text: str, title: str) -> bytes:
    import markdown

    body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    return (
        '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{MD_CSS}</style></head><body>{body}</body></html>"
    ).encode("utf-8")


class _Refs(HTMLParser):
    """HTML が指す先。links＝押して開く先、parts＝表示に要る部品（画像・CSS・スクリプトなど）"""

    def __init__(self, body: str) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.parts: list[str] = []
        self._style = False
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        self._style = tag == "style"
        for name, value in attrs:
            v = (value or "").strip()
            if not v:
                continue
            if name in ("href", "xlink:href"):
                (self.links if tag in ("a", "area") else self.parts).append(v)
            elif name in ("src", "poster"):
                self.parts.append(v)
            elif name in ("srcset", "imagesrcset") and "data:" not in v:
                self.parts += [c.split()[0] for c in v.split(",") if c.strip()]
            elif name == "style":
                self.parts += CSS_URL_RE.findall(v)

    def handle_endtag(self, tag):
        if tag == "style":
            self._style = False

    def handle_data(self, data):
        if self._style:
            self.parts += CSS_URL_RE.findall(data)


def _relative(raw: str) -> str:
    """相対の指し先なら、その path。外の URL・data:・ページ内（#）は空"""
    u = urlsplit(raw)
    return "" if u.scheme or u.netloc else u.path


def broken_links(path: str, body: str, known: set[str]) -> list[str]:
    """押して開く相対リンクのうち、一緒に載せない物"""
    out = set()
    for raw in _Refs(body).links:
        rel = _relative(raw)
        if rel and nfc(posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(rel)))) not in known:
            out.add(raw)
    return sorted(out)


def outside_parts(body: str) -> list[str]:
    """別ファイルのままの部品。sandbox の中からはログインの印が付かず、読み込めない"""
    return sorted({raw for raw in _Refs(body).parts if _relative(raw)})


def build(plan: dict, base: Path) -> tuple[dict, dict[str, bytes], list[str]]:
    """(台帳, {本体の名前: 中身}, 困りごと)"""
    year = str(plan["year"])
    if not re.fullmatch(r"20\d{2}", year):
        raise SystemExit("year は 2026 のような4桁")
    src = (base / plan.get("src", ".")).resolve()
    entries = [it for s in plan["sections"] for it in s["items"]] + plan.get("extra", [])
    files: dict[str, dict] = {}
    sources: dict[str, str] = {}
    blobs: dict[str, bytes] = {}
    problems: list[str] = []
    pages: list[tuple[str, str]] = []
    for it in entries:
        path = nfc(it["path"])
        if path in sources:
            if sources[path] != it["src"]:
                problems.append(f"同じ path に別のファイル: {path} ← {sources[path]} と {it['src']}")
            continue
        sources[path] = it["src"]
        f = src / it["src"]
        if not f.is_file():
            problems.append(f"ファイルが無い: {it['src']}")
            continue
        data = f.read_bytes()
        if f.suffix.lower() == ".md":
            data = md_to_html(data.decode("utf-8"), it.get("title") or f.stem)
        ext = posixpath.splitext(path)[1].lower()
        if ext not in TYPES:
            problems.append(f"載せられない種類: {path}")
            continue
        if len(data) > MAX_BYTES:
            problems.append(f"50MB を超える: {path}（{len(data) / 1048576:.1f}MB）")
            continue
        key = f"{year}/{hashlib.sha256(data).hexdigest()[:32]}{ext}"
        files[path] = {"key": key, "type": TYPES[ext], "size": len(data)}
        blobs[key] = data
        if ext == ".html":
            pages.append((path, data.decode("utf-8")))
    for path, body in pages:
        for link in broken_links(path, body, set(files)):
            problems.append(f"リンク切れ: {path} → {link}")
        for part in outside_parts(body):
            problems.append(f"別ファイルの部品は画面に出ない（埋め込みにする）: {path} → {part}")
        n = body.count('href="file:')
        if n:
            print(f"注意: {path} に、この Mac のファイルへのリンクが {n} 件（ダッシュボードからは開かない）")
    jst = datetime.now(timezone(timedelta(hours=9)))
    manifest = {
        "title": plan["title"],
        "note": plan.get("note", ""),
        "updated": jst.strftime("%Y-%m-%d %H:%M"),
        "sections": [
            {
                **{k: s[k] for k in ("id", "title", "note", "collapsed") if k in s},
                "items": [
                    {**{k: it[k] for k in ("title", "note") if k in it}, "path": nfc(it["path"])}
                    for it in s["items"]
                ],
            }
            for s in plan["sections"]
        ],
        "files": files,
    }
    return manifest, blobs, problems


def load_env() -> tuple[str, str]:
    env = dict(os.environ)
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z0-9_]+)=(.*)", line)
            if m:
                env.setdefault(m[1], m[2].strip().strip("\"'"))
    url = env.get("JARVIS_SUPABASE_URL", "").rstrip("/")
    key = env.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or env.get("JARVIS_SUPABASE_SECRET_KEY", "")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が無い")
    return url, key


class Store:
    def __init__(self) -> None:
        import requests

        self.url, key = load_env()
        self.s = requests.Session()
        self.s.headers.update({"apikey": key, "Authorization": f"Bearer {key}"})

    def call(self, method: str, path: str, **kw):
        r = self.s.request(method, f"{self.url}/storage/v1{path}", timeout=300, **kw)
        if not r.ok:
            raise SystemExit(f"Storage が {r.status_code} を返した: {method} {path}")
        return r

    def ensure_bucket(self) -> None:
        """無ければ非公開で作る。公開になっていたら何も書かずに止まる"""
        found = next((b for b in self.call("GET", "/bucket").json() if b["id"] == BUCKET), None)
        if not found:
            self.call("POST", "/bucket", json={
                "id": BUCKET, "name": BUCKET, "public": False, "file_size_limit": MAX_BYTES,
            })
            found = self.call("GET", f"/bucket/{BUCKET}").json()
        if found.get("public"):
            raise SystemExit(f"バケット {BUCKET} が公開になっている。何も載せずに止めた")

    def names(self, year: str) -> set[str]:
        out: set[str] = set()
        while True:
            rows = self.call("POST", f"/object/list/{BUCKET}", json={
                "prefix": year, "limit": 100, "offset": len(out),
            }).json()
            out |= {f"{year}/{r['name']}" for r in rows}
            if len(rows) < 100:
                return out

    def put(self, key: str, data: bytes, ctype: str) -> None:
        self.call("POST", f"/object/{BUCKET}/{quote(key)}", data=data,
                  headers={"Content-Type": ctype, "x-upsert": "true", "Cache-Control": "max-age=0"})


def main() -> int:
    ap = argparse.ArgumentParser(description="公開しない資料を資料ハブへ載せる")
    ap.add_argument("plan", type=Path)
    ap.add_argument("--apply", action="store_true", help="実際に載せる（無ければ点検だけ）")
    args = ap.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    manifest, blobs, problems = build(plan, args.plan.resolve().parent)
    total = sum(len(b) for b in blobs.values())
    print(f"資料 {len(manifest['files'])} 件・本体 {len(blobs)} 個・{total / 1048576:.1f}MB")
    if problems:
        print("\n".join(problems))
        return 1
    if not args.apply:
        print("点検だけ。載せる時は --apply")
        return 0
    year = str(plan["year"])
    types = {f["key"]: f["type"] for f in manifest["files"].values()}
    store = Store()
    store.ensure_bucket()
    have = store.names(year)
    new = [k for k in blobs if k not in have]
    for k in new:
        store.put(k, blobs[k], types[k])
    missing = set(blobs) - store.names(year)
    if missing:
        raise SystemExit(f"載っていない本体が {len(missing)} 個。台帳は変えていない")
    store.put(f"{year}/manifest.json",
              json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8"), "application/json")
    print(f"載せた: 新しい本体 {len(new)} 個・台帳を更新（/materials/year/{year}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
