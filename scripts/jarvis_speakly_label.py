#!/usr/bin/env python3
"""Speakly の録音に話者の名前を付ける（714 議事録整理係・手元 CPU のみ・外部 AI/API に音声や文字を送らない）。

素材: Speakly の meeting-recordings/*.opus と *.transcript.jsonl（読むだけ）。
保存: 声紋・名簿・state・名前入り書き起こし・聞く事項は ~/.jarvis_state/speaker_id/ 配下だけ（0700/0600）。
このファイルに人名・音声・メールの固定値は書かない（カレンダーの追加アカウントは config.json で渡す）。

サブコマンド:
  run      [--only <録音ID>] [--force]   … 未処理の録音だけ拾い、区間→声紋→名簿と照合→名前入り md を出力先へ
  answer   <qid> --name <名前> | --skip  … 知らない声に名前を入れて名簿へ足し、その録音（と未回答の録音）を付け直す
  pending                                 … 聞く事項（未回答）を表示
  roster                                  … 名簿を表示
  forget   <名前>                          … その人の声紋を名簿から消す
  import-legacy                           … PoC の voiceprints.npz を名簿へ移す（初回だけ）
  precheck                                … 定時用。未処理があれば run し、未回答の聞く事項が新しく増えた時だけ 0（他は 1）。件数だけ出す

出力先: --out-dir ＞ 環境変数 SPEAKER_ID_OUT_DIR ＞ config.json の out_dir ＞ ~/.jarvis_state/speaker_id/out/
依存（声紋を作る時だけ）: numpy soundfile torch speechbrain（venv ~/.venvs/speaker_id。環境変数 SPEAKER_ID_VENV で差し替え。
今の python に無ければ、その venv の python で自動で起動し直す）。名簿・md・質問の処理は標準ライブラリだけ。
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import datetime as dt
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

JST = dt.timezone(dt.timedelta(hours=9))

# 既定のしきい値（PoC 実録音 12 本の測定から。docs/…/714_議事録整理係/docs/話者声紋照合_PoC_20261208.md）
NAME_THR = 0.6  # 群の重心と声紋の類似度 ≥ これで名前を付ける
ASK_THR = 0.5  # これ以上・名前未満は「聞く」
SEG_THR = 0.35  # 名前の付いた群でも区間の類似度がこれ未満なら迷い
MARGIN = 0.1  # 区間の1位と2位の群の差がこれ未満なら迷い
MAX_GROUPS = 4
MIN_SHARE = 0.08  # 群を増やす時、どの群も時間の 8% 以上あること
MAX_CENTROID_COS = 0.45  # 群を増やす時、群どうしの重心の類似度がこれ未満であること
ASK_MIN_SEC = 30.0  # 知らない声の群を聞くのは、合計 30 秒以上・5 区間以上の時だけ
ASK_MIN_SEGS = 5
SETTLE_SEC = 300  # 書き込み中の録音（更新 5 分以内）は拾わない
CAL_PAD_MIN = 15


# ---------- 場所 ----------
def state_dir() -> Path:
    return Path(os.environ.get("SPEAKER_ID_STATE") or Path.home() / ".jarvis_state" / "speaker_id")


def speakly_dir() -> Path:
    return Path(
        os.environ.get("SPEAKLY_RECORDINGS_DIR")
        or Path.home() / "Library" / "Application Support" / "Speakly" / "meeting-recordings"
    )


def load_config(st: Path) -> dict:
    p = st / "config.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def out_dir(st: Path, cli: str | None = None) -> Path:
    return Path(cli or os.environ.get("SPEAKER_ID_OUT_DIR") or load_config(st).get("out_dir") or st / "out").expanduser()


def private_mkdir(p: Path) -> Path:
    """無ければ 0700 で作る。既にある所（設定で差し替えた出力先など）の権限は変えない。"""
    if not p.exists():
        p.mkdir(parents=True, exist_ok=True)
        p.chmod(0o700)
    return p


def write_private(p: Path, text: str) -> None:
    private_mkdir(p.parent)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(p)


def read_json(p: Path, default):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))  # 壊れていたら止める（読めない＝空として扱わない）


def now_iso() -> str:
    return dt.datetime.now(JST).isoformat(timespec="seconds")


# ---------- ベクトル（標準ライブラリだけ）----------
def dot(a, b) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


def normalize(v) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [float(x) / n for x in v]


# ---------- 名簿（1人1ファイル＋roster.json）----------
class Roster:
    def __init__(self, st: Path):
        self.dir = st / "voiceprints"
        self.index = self.dir / "roster.json"
        self.data = read_json(self.index, {"people": []})

    @staticmethod
    def pid(name: str) -> str:
        return "p_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]

    def people(self) -> list[dict]:
        return self.data["people"]

    def find(self, name: str) -> dict | None:
        return next((p for p in self.people() if p["name"] == name), None)

    def vectors(self) -> list[tuple[str, list[float]]]:
        out = []
        for p in self.people():
            d = read_json(self.dir / p["file"], None)
            if d is None:
                raise SystemExit(f"声紋ファイルが読めない: {p['file']}（名簿と食い違い。forget して作り直す）")
            out.append((p["name"], d["vector"]))
        return out

    def add(self, name: str, vec, source: dict) -> dict:
        """新規は登録、既存は区間数で重み付けした平均へ寄せる。"""
        vec = normalize(vec)
        seg = int(source.get("segments", 1)) or 1
        p = self.find(name)
        if p:
            old = read_json(self.dir / p["file"], None)["vector"]
            w0 = max(1, int(p.get("segments", 1)))
            vec = normalize([(a * w0 + b * seg) for a, b in zip(old, vec)])
            p["segments"] = w0 + seg
            p["sources"].append(source)
            p["updated"] = now_iso()
        else:
            p = {"name": name, "file": self.pid(name) + ".json", "created": now_iso(), "updated": now_iso(),
                 "segments": seg, "sources": [source]}
            self.people().append(p)
        write_private(self.dir / p["file"], json.dumps({"name": name, "vector": [round(x, 6) for x in vec]}))
        self.save()
        return p

    def forget(self, name: str) -> bool:
        p = self.find(name)
        if not p:
            return False
        f = self.dir / p["file"]
        if f.exists():
            f.unlink()
        self.data["people"] = [q for q in self.people() if q["name"] != name]
        self.save()
        return True

    def save(self) -> None:
        write_private(self.index, json.dumps(self.data, ensure_ascii=False, indent=1))


# ---------- 書き起こし ----------
def read_rows(transcript: Path) -> list[dict]:
    rows = [json.loads(l) for l in transcript.read_text(encoding="utf-8").splitlines() if l.strip()]
    return sorted((r for r in rows if r.get("type", "transcript") == "transcript"), key=lambda r: r["time"])


def recording_start_ms(rows: list[dict]) -> int | None:
    v = [int(r["startMs"]) - int(r["time"]) for r in rows if "startMs" in r and "time" in r]
    return min(v) if v else None


def mmss(sec: float) -> str:
    sec = max(0, int(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ---------- カレンダー（orca calendar・読むだけ）----------
NAME_RE = re.compile(r"([一-龯々〆ヵヶぁ-んァ-ヶーA-Za-z]{1,8}?)(?:さん|様|さま|氏|先生|くん|君|ちゃん)")
STOP_WORDS = {"皆", "みな", "お客", "業者", "大家", "管理会社", "担当", "先方", "お母", "お父", "奥", "旦那"}


def name_candidates(titles: list[str], exclude: set[str] = frozenset()) -> list[str]:
    out: list[str] = []
    for t in titles:
        for m in NAME_RE.finditer(t):
            n = m.group(1)
            if n in STOP_WORDS or n in exclude or n in out:
                continue
            out.append(n)
    return out


def fetch_calendar(start: dt.datetime, end: dt.datetime, accounts: list[str], runner=None) -> dict:
    """録音の前後の予定。失敗は error として残す（取れない＝予定なし、にしない）。"""
    runner = runner or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=60))
    pad = dt.timedelta(minutes=CAL_PAD_MIN)
    fr, to = (start - pad).isoformat(timespec="minutes"), (end + pad).isoformat(timespec="minutes")
    events, errors = [], []
    for acc in accounts:
        cmd = ["orca", "calendar", "list", "--from", fr, "--to", to, "--json"] + (["--account", acc] if acc else [])
        try:
            r = runner(cmd)
            d = json.loads(r.stdout)
            if not d.get("ok"):
                raise ValueError(str(d.get("error"))[:200])
            res = d["result"]
            for e in res.get("events", []):
                if e.get("allDay") or e.get("status") == "cancelled":
                    continue
                es, ee = dt.datetime.fromisoformat(e["start"]), dt.datetime.fromisoformat(e["end"])
                if ee < start - pad or es > end + pad:
                    continue
                people = [a.get("name") or a.get("displayName") or "" for a in e.get("attendees") or [] if isinstance(a, dict)]
                events.append({"title": e.get("title", ""), "start": e["start"], "end": e["end"],
                               "account": "default" if not acc else "extra", "attendees": [p for p in people if p]})
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{'default' if not acc else 'extra'}: {type(ex).__name__}: {str(ex)[:160]}")
    status = "error" if errors and not events else ("partial" if errors else ("ok" if events else "none"))
    return {"status": status, "events": events, "errors": errors}


# ---------- 照合（群→名前・区間→迷い）----------
def decide_groups(centroids: list[list[float]], durs: list[float], counts: list[int], roster_vecs, *,
                  name_thr=NAME_THR, ask_thr=ASK_THR) -> list[dict]:
    """群ごとに名簿と照合。named（名前）／ask（候補あり・聞く）／unknown（知らない声）／minor（少なすぎ）。"""
    groups = []
    letters = iter("ABCDEFGHIJ")
    for j, c in enumerate(centroids):
        sims = sorted(((dot(c, v), n) for n, v in roster_vecs), reverse=True)
        sc, cand = sims[0] if sims else (0.0, None)
        state = "named" if sc >= name_thr else ("ask" if sc >= ask_thr else "unknown")
        if state != "named" and (durs[j] < ASK_MIN_SEC or counts[j] < ASK_MIN_SEGS):
            state = "minor"
        g = {"group": j, "segments": counts[j], "sec": round(durs[j], 1), "candidate": cand,
             "score": round(sc, 3), "state": state}
        g["label"] = cand if state == "named" else ("その他の声" if state == "minor" else f"知らない声{next(letters)}")
        groups.append(g)
    return groups


def label_segments(seg_vecs, seg_groups: list[int], centroids, groups: list[dict], roster_vecs, *,
                   seg_thr=SEG_THR, margin=MARGIN) -> list[dict]:
    pv = dict(roster_vecs)
    out = []
    for v, gj in zip(seg_vecs, seg_groups):
        s = sorted((dot(v, c) for c in centroids), reverse=True)
        gap = s[0] - (s[1] if len(s) > 1 else -1.0)
        g = groups[gj]
        label = g["label"]
        unsure = gap < margin
        if g["state"] == "named":
            own = dot(v, pv[label])
            unsure = unsure or own < seg_thr
            # 1つの群に登録済みの2人が混ざることがある（講座の録音で実際にあった）。
            # 区間の声が群の名前より別の登録者に 0.1 以上近ければその人に、差が 0.1 未満なら迷いにする
            other = max(((dot(v, pv[n]), n) for n in pv if n != label), default=None)
            if other and other[0] > own:
                if other[0] - own >= margin and other[0] >= seg_thr:
                    label, unsure = other[1], False
                else:
                    unsure = True
        out.append({"group": gj, "label": label, "unsure": bool(unsure), "gap": round(gap, 3)})
    return out


# ---------- 書き出し ----------
def render_md(meta: dict, rows: list[dict], row_labels: dict[int, dict], groups: list[dict], offset_of) -> str:
    st = meta["started"]
    lines = [f"# {st[:16].replace('T', ' ')} Speakly 録音（話者の名前つき）", ""]
    lines.append(f"- 録音ID: `{meta['recording_id']}`・長さ {mmss(meta['audio_sec'])}・処理 {meta['processed_at']}")
    if meta.get("events"):
        lines.append("- 予定: " + " ／ ".join(e["title"] for e in meta["events"]))
    elif meta.get("calendar_status") == "error":
        lines.append("- 予定: （カレンダーが読めなかった）")
    sp = "、".join(f"{g['label']} {g['sec'] / 60:.0f}分" for g in sorted(groups, key=lambda g: -g["sec"]))
    lines.append(f"- 話者: {sp}")
    s = meta["stats"]
    lines.append(f"- 名前が付いた区間 {s['named_pct']}%・迷い {s['unsure_pct']}%・知らない声 {s['unknown_pct']}%・判定なし（短い・音声外）{s['none_pct']}%")
    lines.append("- 記号: 「名前？」＝迷い（主に4秒未満の相づち）、「？」＝短すぎて判定なし")
    lines.append("")
    prev = None
    buf: list[str] = []
    t0 = 0.0

    def flush():
        if buf:
            lines.append(f"**[{mmss(t0)}] {prev}**: " + " ".join(buf))
            lines.append("")

    for i, r in enumerate(rows):
        lab = row_labels.get(i)
        name = "？" if lab is None else (lab["label"] + "？" if lab["unsure"] else lab["label"])
        txt = (r.get("text") or "").strip()
        if not txt:
            continue
        if name != prev:
            flush()
            prev, buf, t0 = name, [], max(0.0, r["time"] / 1000 + offset_of(i))
        buf.append(txt)
    flush()
    return "\n".join(lines).rstrip() + "\n"


def stats(n_rows: int, row_labels: dict[int, dict], groups: list[dict]) -> dict:
    named = sum(1 for v in row_labels.values() if not v["unsure"] and groups[v["group"]]["state"] == "named")
    unsure = sum(1 for v in row_labels.values() if v["unsure"])
    unknown = sum(1 for v in row_labels.values() if not v["unsure"] and groups[v["group"]]["state"] != "named")
    pct = lambda x: round(100 * x / n_rows, 1) if n_rows else 0.0
    # judged（話者を付けた区間）と unsure（うち迷い）は KPI「迷い率」が読む件数
    return {"rows": n_rows, "judged": len(row_labels), "unsure": unsure, "named_pct": pct(named), "unsure_pct": pct(unsure), "unknown_pct": pct(unknown),
            "none_pct": pct(n_rows - len(row_labels))}


def build_questions(rec_id: str, started: str, groups: list[dict], rows: list[dict], row_labels: dict[int, dict],
                    cal: dict, named_here: set[str], owner_names: set[str]) -> list[dict]:
    titles = [e["title"] for e in cal.get("events", [])] + [a for e in cal.get("events", []) for a in e.get("attendees", [])]
    cands = name_candidates(titles, exclude=named_here | owner_names)
    qs = []
    for g in groups:
        if g["state"] not in ("ask", "unknown"):
            continue
        idx = [i for i, v in row_labels.items() if v["group"] == g["group"] and not v["unsure"]]
        idx.sort(key=lambda i: -len(rows[i].get("text") or ""))
        samples = [{"at": mmss(rows[i]["time"] / 1000), "text": (rows[i].get("text") or "")[:80]} for i in sorted(idx[:3])]
        options = []
        if g["state"] == "ask" and g["candidate"]:
            options.append(g["candidate"])
        options += [c for c in cands if c not in options]
        qs.append({
            "qid": f"{rec_id}:g{g['group']}", "status": "open", "recording_id": rec_id, "recording_started": started,
            "group": g["group"], "label": g["label"], "segments": g["segments"], "sec": g["sec"],
            "roster_candidate": {"name": g["candidate"], "score": g["score"]} if g["state"] == "ask" else None,
            "calendar": {"status": cal.get("status"), "titles": [e["title"] for e in cal.get("events", [])],
                         "errors": cal.get("errors", [])},
            "name_candidates": cands, "options": options + ["わからない（今回は付けない）"], "samples": samples,
            "question": f"{started[:16].replace('T', ' ')} の録音の「{g['label']}」（{g['sec'] / 60:.0f}分）は誰の声ですか？",
            "created": now_iso(),
        })
    return qs


def merge_questions(st: Path, rec_id: str, new_qs: list[dict]) -> None:
    p = st / "pending_questions.json"
    d = read_json(p, {"questions": []})
    keep = [q for q in d["questions"] if q["recording_id"] != rec_id or q["status"] != "open"]
    done = {q["qid"] for q in keep if q["recording_id"] == rec_id}
    d["questions"] = keep + [q for q in new_qs if q["qid"] not in done]
    d["updated"] = now_iso()
    write_private(p, json.dumps(d, ensure_ascii=False, indent=1))


# ---------- 声紋（numpy・SpeechBrain。ここだけ重い依存）----------
def _np():
    import numpy as np

    return np


def choose_groups(E, w, kmax=MAX_GROUPS):
    """2群から始め、どの群も時間の 8% 以上・群どうしの類似度 0.45 未満の間だけ群を増やす。"""
    np = _np()
    from jarvis_speaker_id_poc import kmeans_cos

    lab, C = kmeans_cos(E, w, 2)
    for k in range(3, kmax + 1):
        lab2, C2 = kmeans_cos(E, w, k)
        share = min(float(w[lab2 == j].sum() / w.sum()) for j in range(k))
        G = C2 @ C2.T
        np.fill_diagonal(G, -1)
        if share < MIN_SHARE or float(G.max()) >= MAX_CENTROID_COS:
            break
        lab, C = lab2, C2
    return lab, C


def local_asr(st: Path, rec_id: str, x, py: str) -> Path | None:
    """時刻合わせ用に手元 mlx-whisper で書き起こす（外部送信なし）。使えなければ None。"""
    np = _np()
    if not py or not Path(py).exists():
        return None
    work = private_mkdir(st / "work")
    out = work / f"{rec_id}.asr.json"
    with tempfile.TemporaryDirectory(dir=work) as td:
        npy = Path(td) / "a.npy"
        np.save(npy, x)
        code = ("import sys,json,numpy as np,mlx_whisper\n"
                "x=np.load(sys.argv[1])\n"
                "r=mlx_whisper.transcribe(x,path_or_hf_repo='mlx-community/whisper-large-v3-turbo',language='ja',condition_on_previous_text=False)\n"
                "json.dump([{'s':s['start'],'e':s['end'],'t':s['text']} for s in r['segments']],open(sys.argv[2],'w'),ensure_ascii=False)\n")
        r = subprocess.run([py, "-c", code, str(npy), str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.exists():
        print(f"手元 ASR 失敗: {r.stderr[-300:]}", file=sys.stderr)
        return None
    out.chmod(0o600)
    return out


def embed_recording(st: Path, rec_id: str, opus: Path, transcript: Path, a) -> dict:
    """区間の声紋を作って cache へ。戻り値 {status, ...}。"""
    np = _np()
    from jarvis_speaker_id_poc import SR, Embedder, align_offsets, load_wav, speakly_segments

    x = load_wav(opus)
    asr_p = st / "work" / f"{rec_id}.asr.json"
    # 手元 ASR での時刻合わせは、書き起こしが音声より長い録音（頭が抜けた）だけ。
    # ずれの無い録音に使うと区間の時刻が2秒刻みで前後し、使える区間が減る（実録音で 808→416 の例）。
    asr = None
    segs, warn = speakly_segments(opus, transcript, a.offset, x, None)
    if warn:
        p = asr_p if asr_p.exists() else local_asr(st, rec_id, x, a.asr_python)
        if p is None:
            return {"status": "needs_align", "warning": warn}
        asr = read_json(p, None)
        segs, warn = speakly_segments(opus, transcript, a.offset, x, asr)
    rows = read_rows(transcript)
    offs = align_offsets(rows, asr) if asr else np.full(len(rows), a.offset)
    emb = Embedder()
    E = emb([x[int(s["start"] * SR): int(s["end"] * SR)] for s in segs]) if segs else np.zeros((0, 192), "float32")
    w = np.array([s["end"] - s["start"] for s in segs], dtype="float32")
    if len(segs) >= 2:
        lab, C = choose_groups(E, w)
    else:
        lab, C = np.zeros(len(segs), int), (E[:1] if len(segs) else np.zeros((0, 192), "float32"))
    cache = private_mkdir(st / "cache") / f"{rec_id}.npz"
    np.savez(cache, E=E.astype("float32"), row=np.array([s["row"] for s in segs]), start=np.array([s["start"] for s in segs]),
             end=np.array([s["end"] for s in segs]), lab=lab, C=C.astype("float32"), offs=np.asarray(offs, "float32"),
             audio_sec=np.array(len(x) / SR))
    cache.chmod(0o600)
    return {"status": "ok", "warning": warn, "aligned": asr is not None}


def load_cache(st: Path, rec_id: str) -> dict:
    np = _np()
    d = np.load(st / "cache" / f"{rec_id}.npz")
    return {k: d[k] for k in d.files}


# ---------- 1本を付ける（cache から）----------
def label_recording(st: Path, rec_id: str, transcript: Path, a, cal: dict | None = None) -> dict:
    c = load_cache(st, rec_id)
    rows = read_rows(transcript)
    roster = Roster(st)
    rv = roster.vectors()
    E, lab, C = c["E"].tolist(), [int(v) for v in c["lab"]], c["C"].tolist()
    k = len(C)
    durs = [float(sum(e - s for s, e, l in zip(c["start"], c["end"], lab) if l == j)) for j in range(k)]
    counts = [lab.count(j) for j in range(k)]
    groups = decide_groups(C, durs, counts, rv)
    segl = label_segments(E, lab, C, groups, rv)
    row_labels = {int(r): v for r, v in zip(c["row"], segl)}
    start_ms = recording_start_ms(rows) or int(re.sub(r"\D", "", rec_id)[-13:] or 0)
    started = dt.datetime.fromtimestamp(start_ms / 1000, JST)
    audio_sec = float(c["audio_sec"])
    if cal is None:
        cal = fetch_calendar(started, started + dt.timedelta(seconds=audio_sec),
                             [""] + list(load_config(st).get("calendar_accounts", [])))
    meta = {"recording_id": rec_id, "started": started.isoformat(timespec="seconds"), "audio_sec": audio_sec,
            "processed_at": now_iso(), "events": cal.get("events", []), "calendar_status": cal.get("status"),
            "stats": stats(len(rows), row_labels, groups)}
    offs = c["offs"]
    md = render_md(meta, rows, row_labels, groups, lambda i: float(offs[i]) if i < len(offs) else -1.0)
    od = out_dir(st, a.out_dir)
    fn = f"{started:%Y-%m-%d_%H%M}_{rec_id[-8:]}.md"
    write_private(od / fn, md)
    named_here = {g["label"] for g in groups if g["state"] == "named"}
    owners = set(load_config(st).get("owner_names", []))
    qs = build_questions(rec_id, meta["started"], groups, rows, row_labels, cal, named_here, owners)
    merge_questions(st, rec_id, qs)
    return {"out": str(od / fn), "groups": groups, "stats": meta["stats"], "questions": [q["qid"] for q in qs],
            "calendar": cal.get("status"), "calendar_titles": [e["title"] for e in cal.get("events", [])], "_cal": cal}


# ---------- コマンド ----------
def recordings(src: Path) -> list[tuple[str, Path, Path]]:
    """録音の一覧。置き方は2通り: 直下の <録音ID>.opus と、<録音ID>/<録音ID>.opus（2026-12-19 頃からの Speakly）。"""
    out: dict[str, tuple[str, Path, Path]] = {}
    for o in sorted(src.glob("*.opus")) + sorted(src.glob("*/*.opus")):
        t = o.with_name(o.stem + ".transcript.jsonl")
        if t.is_file():
            out.setdefault(o.stem, (o.stem, o, t))
    return [out[k] for k in sorted(out)]


def sig(*ps: Path) -> str:
    return ";".join(f"{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in ps)


def needs_work(rec_id: str, opus: Path, tr: Path, state: dict, force: bool = False) -> str:
    """todo（処理する）／skip（処理済みで変化なし）／writing（書き込み中）。"""
    prev = state["recordings"].get(rec_id)
    # done と needs_align（時刻合わせが出来ない）は、ファイルが変わるまでやり直さない。failed は毎回やり直す
    if not force and prev and prev.get("sig") == sig(opus, tr) and prev.get("status") in ("done", "needs_align"):
        return "skip"
    if time.time() - max(opus.stat().st_mtime, tr.stat().st_mtime) < SETTLE_SEC:
        return "writing"
    return "todo"


def open_qids(st: Path) -> set[str]:
    d = read_json(st / "pending_questions.json", {"questions": []})
    return {q["qid"] for q in d["questions"] if q["status"] == "open"}


def cmd_precheck(a) -> int:
    """定時の前さばき。人名・発言は出さず件数だけ。AI は呼ばない。0＝聞く事項が増えた／1＝増えない／2＝失敗。"""
    try:
        return _precheck(a)
    except Exception as ex:  # noqa: BLE001 — 失敗を「増えない（1）」と取り違えないよう 2 にする
        print(f"precheck 失敗: {type(ex).__name__}", file=sys.stderr)
        return 2


def _precheck(a) -> int:
    st = state_dir()
    state = read_json(st / "state.json", {"recordings": {}})
    kinds = [needs_work(r, o, t, state) for r, o, t in recordings(Path(a.src) if a.src else speakly_dir())]
    todo, writing = kinds.count("todo"), kinds.count("writing")
    if not todo:
        print(f"未処理 0・書き込み中 {writing}・未回答 {len(open_qids(st))}")
        return 1
    before = open_qids(st)
    ra = argparse.Namespace(src=a.src, out_dir=a.out_dir, only=None, force=False, offset=a.offset, asr_python=a.asr_python)
    with contextlib.redirect_stdout(io.StringIO()):  # run の出力には群の名前が入るので出さない
        rc = cmd_run(ra)
    state = read_json(st / "state.json", {"recordings": {}})
    after = open_qids(st)
    new = after - before
    failed = sum(1 for v in state["recordings"].values() if v.get("status") == "failed")
    print(f"未処理 {todo}・書き込み中 {writing}・失敗 {failed}・聞く事項 新規 {len(new)}・未回答 {len(after)}・run 終了コード {rc}")
    return 0 if new else 1


def cmd_run(a) -> int:
    st = private_mkdir(state_dir())
    sp = st / "state.json"
    state = read_json(sp, {"recordings": {}})
    recs = recordings(Path(a.src) if a.src else speakly_dir())
    if a.only:
        recs = [r for r in recs if r[0] in a.only]
    summary = []
    for rec_id, opus, tr in recs:
        s = sig(opus, tr)
        kind = needs_work(rec_id, opus, tr, state, a.force)
        if kind == "skip":
            continue
        if kind == "writing":
            summary.append({"recording_id": rec_id, "status": "skip_writing"})
            continue
        t0 = time.time()
        try:
            r = embed_recording(st, rec_id, opus, tr, a)
            if r["status"] != "ok":
                state["recordings"][rec_id] = {"sig": s, "status": r["status"], "at": now_iso(), "warning": r.get("warning")}
                summary.append({"recording_id": rec_id, **r})
                continue
            lr = label_recording(st, rec_id, tr, a)
            lr.pop("_cal")
            state["recordings"][rec_id] = {"sig": s, "status": "done", "at": now_iso(), "out": lr["out"],
                                           "aligned": r["aligned"], "stats": lr["stats"], "questions": lr["questions"],
                                           "calendar": lr["calendar"], "sec": round(time.time() - t0, 1)}
            summary.append({"recording_id": rec_id, "status": "done", **{k: lr[k] for k in ("stats", "questions", "calendar")},
                            "groups": [(g["label"], g["state"], g["score"], g["sec"]) for g in lr["groups"]]})
        except Exception as ex:  # noqa: BLE001 — 1本の失敗で全体を止めない
            state["recordings"][rec_id] = {"sig": s, "status": "failed", "at": now_iso(), "error": f"{type(ex).__name__}: {ex}"[:300]}
            summary.append({"recording_id": rec_id, "status": "failed", "error": str(ex)[:200]})
        write_private(sp, json.dumps(state, ensure_ascii=False, indent=1))
    run_id = dt.datetime.now(JST).strftime("run_%Y%m%d_%H%M%S")
    write_private(st / "runs" / f"{run_id}.json", json.dumps({"run_id": run_id, "items": summary}, ensure_ascii=False, indent=1))
    for x in summary:
        print(json.dumps(x, ensure_ascii=False))
    print(f"{run_id}: 対象 {len(summary)} 本・出力先 {out_dir(st, a.out_dir)}")
    return 1 if any(x["status"] == "failed" for x in summary) else 0


def cmd_answer(a) -> int:
    st = state_dir()
    p = st / "pending_questions.json"
    d = read_json(p, {"questions": []})
    q = next((q for q in d["questions"] if q["qid"] == a.qid), None)
    if not q:
        raise SystemExit(f"見つからない: {a.qid}")
    if q["status"] != "open":
        raise SystemExit(f"回答済み: {a.qid}（{q['status']}）")
    q["answered_at"] = now_iso()
    if a.skip:
        q["status"] = "skipped"  # 今回だけ。声紋は足さない
        q["answer"] = None
        write_private(p, json.dumps(d, ensure_ascii=False, indent=1))
        print(f"見送り: {a.qid}")
        return 0
    c = load_cache(st, q["recording_id"])
    Roster(st).add(a.name, c["C"][q["group"]].tolist(),
                   {"recording": q["recording_id"], "group": q["group"], "segments": q["segments"], "sec": q["sec"], "at": now_iso()})
    q["status"], q["answer"] = "answered", a.name
    write_private(p, json.dumps(d, ensure_ascii=False, indent=1))
    # 声紋が増えたので、この録音と、まだ聞く事項が残っている録音を付け直す（声紋の計算はしない）
    redo = [q["recording_id"]] + sorted({x["recording_id"] for x in d["questions"] if x["status"] == "open"} - {q["recording_id"]})
    src = Path(a.src) if a.src else speakly_dir()
    sp = st / "state.json"
    state = read_json(sp, {"recordings": {}})
    for rid in redo:
        fn = f"{rid}.transcript.jsonl"
        tr = src / fn if (src / fn).exists() else src / rid / fn  # 置き方は2通り（recordings と同じ）
        if not (st / "cache" / f"{rid}.npz").exists() or not tr.exists():
            continue
        lr = label_recording(st, rid, tr, a)
        if rid in state["recordings"]:
            state["recordings"][rid].update({"out": lr["out"], "stats": lr["stats"], "questions": lr["questions"], "relabeled_at": now_iso()})
        print(json.dumps({"recording_id": rid, "stats": lr["stats"], "open_questions": lr["questions"],
                          "groups": [(g["label"], g["state"], g["score"]) for g in lr["groups"]]}, ensure_ascii=False))
    write_private(sp, json.dumps(state, ensure_ascii=False, indent=1))
    print(f"登録: {a.name}（{q['qid']}）")
    return 0


def cmd_pending(a) -> int:
    d = read_json(state_dir() / "pending_questions.json", {"questions": []})
    for q in d["questions"]:
        if q["status"] == "open" or a.all:
            print(json.dumps({k: q[k] for k in ("qid", "status", "question", "options", "calendar")}, ensure_ascii=False))
    return 0


def cmd_roster(a) -> int:
    for p in Roster(state_dir()).people():
        print(json.dumps({k: p[k] for k in ("name", "created", "updated", "segments")} | {"sources": len(p["sources"])}, ensure_ascii=False))
    return 0


def cmd_forget(a) -> int:
    ok = Roster(state_dir()).forget(a.name)
    print(("消した: " if ok else "名簿に無い: ") + a.name + ("（出力済みの md はそのまま。run --force で付け直す）" if ok else ""))
    return 0 if ok else 1


def cmd_import_legacy(a) -> int:
    np = _np()
    st = state_dir()
    p = st / "voiceprints.npz"
    d = np.load(p, allow_pickle=False)
    r = Roster(st)
    for n, v in zip(d["names"], d["prints"]):
        if r.find(str(n)):
            print(f"既にある: {n}")
            continue
        r.add(str(n), v.tolist(), {"recording": "legacy:voiceprints.npz", "segments": 1, "at": now_iso()})
        print(f"移した: {n}")
    return 0


HEAVY_CMDS = {"run", "answer", "import-legacy", "precheck"}


def venv_python() -> Path:
    return Path(os.environ.get("SPEAKER_ID_VENV") or Path.home() / ".venvs" / "speaker_id") / "bin" / "python"


def deps_ok() -> bool:
    return all(importlib.util.find_spec(m) for m in ("numpy", "soundfile", "torch", "speechbrain"))


def reexec_in_venv(args: list[str]) -> None:
    """声紋の依存が今の python に無ければ、専用 venv の python で起動し直す（無ければそのまま進み、import で止まる）。"""
    if deps_ok():
        return
    vp = venv_python()
    if vp.exists() and os.environ.get("SPEAKER_ID_REEXEC") != "1":
        os.environ["SPEAKER_ID_REEXEC"] = "1"  # 二重起動の輪を防ぐ
        os.execv(str(vp), [str(vp), str(Path(__file__).resolve()), *args])
    print(f"声紋の依存が無い。venv を作る: {vp.parent.parent}（作り方は 714 の flow.md「話者の名前付け」）", file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", help="Speakly の meeting-recordings（既定は Speakly の場所）")
    ap.add_argument("--out-dir", help="名前入り書き起こしの出力先")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("run")
    pr.add_argument("--only", nargs="+", help="録音ID（.opus の名前）")
    pr.add_argument("--force", action="store_true", help="処理済みもやり直す")
    pr.set_defaults(func=cmd_run)
    pc = sub.add_parser("precheck", help="定時用: 未処理があれば run。未回答の聞く事項が新しく増えた時だけ終了コード 0")
    pc.set_defaults(func=cmd_precheck)
    for x in (pr, pc):
        x.add_argument("--offset", type=float, default=-1.0, help="書き起こしの時刻に足す秒（time は話し始めより約1秒遅い）")
        x.add_argument("--asr-python", default=str(Path.home() / "selenium_env/venv/bin/python"),
                       help="時刻合わせに使う mlx-whisper 入りの python（録音の頭が抜けた時だけ）")
    pa = sub.add_parser("answer")
    pa.add_argument("qid")
    g = pa.add_mutually_exclusive_group(required=True)
    g.add_argument("--name")
    g.add_argument("--skip", action="store_true", help="わからない（今回は付けない・声紋は足さない）")
    pa.set_defaults(func=cmd_answer)
    pp = sub.add_parser("pending")
    pp.add_argument("--all", action="store_true")
    pp.set_defaults(func=cmd_pending)
    sub.add_parser("roster").set_defaults(func=cmd_roster)
    pf = sub.add_parser("forget")
    pf.add_argument("name")
    pf.set_defaults(func=cmd_forget)
    sub.add_parser("import-legacy").set_defaults(func=cmd_import_legacy)
    a = ap.parse_args(argv)
    if a.cmd in HEAVY_CMDS:
        reexec_in_venv(sys.argv[1:] if argv is None else list(argv))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    return int(a.func(a))


if __name__ == "__main__":
    sys.exit(main())
