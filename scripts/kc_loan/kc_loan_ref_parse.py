"""手本の月次の表（preview.json か PDF）を行に分け、<PRIVATE_DIR>/ref_src/<月>.rows.json に保存する。中身は表示しない。

使い方: python kc_loan_ref_parse.py <入力> <出力rows.json> [07|08]（7・8月は PDF の列位置が違う）
"""
import json, re, sys, os
COLS = [("kubun",0,80),("lender",80,265),("amount",265,380),("rate",380,465),("term",465,565),("purpose",565,665),("note",665,1000),("time",1000,2000)]
TIME = re.compile(r"^(p\.\d+.*|(\d{1,2}:)?\d{1,2}:\d{2}(～|~)?(\s*[-－～~].*)?)$")
SECTION = re.compile(r"(実績|ヒアリング結果|一覧)$")
def els_from_preview(path):
    d = json.load(open(path))
    for pn in sorted(d['text']['pages'], key=int):
        for e in d['text']['pages'][pn]:
            x, y, w, h = e['r']; yield int(pn), x, y, e['t']
# pypdf 6.18.1 より前は visitor_text に渡る文字の位置（tm）が同じ行の2つ目以降で 0 になり、
# 列が全部 kubun に寄る（#4062。6.13.0 で確認）。黙ってずれた行を作らないよう止める。
MIN_PYPDF = (6, 18, 1)
def pypdf_version_ok(ver):
    nums = []
    for part in ver.split(".")[:3]:
        digits = re.match(r"\d+", part)
        nums.append(int(digits.group()) if digits else 0)
    return tuple(nums + [0] * (3 - len(nums))) >= MIN_PYPDF
def els_from_pdf(path):
    import pypdf
    if not pypdf_version_ok(pypdf.__version__):
        raise RuntimeError(f"pypdf {pypdf.__version__} では位置がずれる。6.18.1 以上を入れる（pip install -U pypdf）")
    r = pypdf.PdfReader(path)
    for pn, page in enumerate(r.pages):
        out = []
        def v(text, cm, tm, fd, fs):
            t = text.strip()
            if t: out.append((tm[4]*cm[0]+cm[4], tm[5]*cm[3]+cm[5], t))
        page.extract_text(visitor_text=v)
        H = float(page.mediabox.height)
        for x, y, t in out: yield pn, x, y, t
EDGES = {"preview":[0,80,265,380,465,565,665,1000], "07":[0,50,160,215,260,315,370,515], "08":[0,70,220,300,370,440,520,740]}
NAMES = ["kubun","lender","amount","rate","term","purpose","note","time"]
LAYOUT = "preview"
GAP = 13.5
def col_of(x):
    e = EDGES[LAYOUT]
    for i in range(len(e)-1, -1, -1):
        if x >= e[i]: return NAMES[i]
    return "kubun"
    for name, a, b in COLS:
        if a <= x < b: return name
    return "note"
def parse(path, scale=1.0):
    src = els_from_preview(path) if path.endswith(".json") else els_from_pdf(path)
    pages = {}
    for pn, x, y, t in src:
        pages.setdefault(pn, []).append((x*scale, y, t))
    rows = []; section = None
    for pn in sorted(pages):
        els = pages[pn]
        header = [e for e in els if e[2] in ("区分",)]
        hy = max((e[1] for e in header), default=None)
        # section markers: x<40, alone on its line, matches pattern
        bylines = {}
        for x, y, t in els: bylines.setdefault(round(y), []).append((x, t))
        markers = sorted([(y, l[0][1]) for y, l in bylines.items() if len(l) == 1 and l[0][0] < 40 and SECTION.search(l[0][1])], reverse=True)
        body = [(x, y, t) for x, y, t in els if (hy is None or y < hy - 3) and not (len(bylines[round(y)]) == 1 and bylines[round(y)][0][0] < 40 and SECTION.search(t))]
        anchors = sorted([y for x, y, t in body if col_of(x) == "time" and TIME.match(t)], reverse=True)
        # blocks per column
        percol = {}
        for x, y, t in body: percol.setdefault(col_of(x), []).append((y, x, t))
        prow = {a: {} for a in anchors}
        for c, items in percol.items():
            items.sort(reverse=True)
            blocks = []; cur = []
            for it in items:
                if cur and (cur[-1][0] - it[0] > GAP or (cur and any(it[0] < a <= cur[-1][0] - 0 and False for a in anchors))):
                    blocks.append(cur); cur = []
                cur.append(it)
            if cur: blocks.append(cur)
            for b in blocks:
                if not anchors: break
                center = (b[0][0] + b[-1][0]) / 2
                a = min(anchors, key=lambda a: abs(a - center))
                # merge lines on same y by x
                lines = {}
                for y, x, t in b: lines.setdefault(round(y), []).append((x, t))
                text = "".join("".join(t for x, t in sorted(lines[y])) for y in sorted(lines, reverse=True))
                prow[a][c] = (prow[a].get(c, "") + text)
        for a in anchors:
            above = [m for m in markers if m[0] > a and "融資情報一覧" not in m[1]]
            sec = min(above)[1] if above else section
            r = prow[a]; r["section"] = sec; r["page"] = pn; rows.append(r)
        mk = [m for m in markers if "融資情報一覧" not in m[1]]
        if mk: section = min(mk)[1]
    return rows
if __name__ == "__main__":
    if len(sys.argv) > 3: LAYOUT = sys.argv[3]; GAP = 9.5
    rows = parse(sys.argv[1])
    out = sys.argv[2]
    json.dump(rows, open(out, "w"), ensure_ascii=False, indent=0); os.chmod(out, 0o600)
    print(os.path.basename(out), "rows=", len(rows))
