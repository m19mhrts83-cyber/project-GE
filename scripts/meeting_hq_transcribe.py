#!/usr/bin/env python3
"""会議録音を Mac の中だけで高精度に書き起こし、話者を分ける。

- 音声は外へ出さない。AI の API は呼ばない（mlx-whisper ＋ SpeechBrain ECAPA のみ・ローカル）。
- 用語集（人名・学校名など）は ~/.jarvis_state/meeting/glossary.txt（1行1語・# はコメント）から読み、
  Whisper の initial_prompt に入れる。リポには置かない。
- 話者分け: 区間ごとの ECAPA 埋め込みをクラスタに分け、登録済みの声紋
  （~/.jarvis_state/speaker_id/voiceprints.npz、jarvis_speaker_id_poc.py enroll で登録）と
  照らして名前を付ける。照合できない群は「話者A/B…」。
- 出力: ~/.jarvis_state/meeting/out/<名前>.md と .json（権限 600）。

依存: ~/.venvs/speaker_id（torch speechbrain soundfile scipy numpy ＋ mlx-whisper）。
  ~/.venvs/speaker_id/bin/python scripts/meeting_hq_transcribe.py --audio rec.opus
入力: soundfile で読める形式（opus/wav/flac/ogg）。m4a/mp3 などは afconvert で WAV にしてから読む。
Hugging Face のトークン・同意が要るモデル（pyannote 等）は使わない。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

SR = 16000
HOME_STATE = Path.home() / ".jarvis_state" / "meeting"
GLOSSARY = HOME_STATE / "glossary.txt"
OUT_DIR = HOME_STATE / "out"
DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
PROMPT_MAX_CHARS = 180  # Whisper の prompt は約224トークン。日本語は1字≒1トークン前後


def _poc():
    """同じ scripts/ にある声紋 PoC（Embedder・load_prints・kmeans_cos）を読み込む。"""
    p = Path(__file__).with_name("jarvis_speaker_id_poc.py")
    spec = importlib.util.spec_from_file_location("jarvis_speaker_id_poc", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["jarvis_speaker_id_poc"] = m
    spec.loader.exec_module(m)
    return m


# ---------- 入力 ----------
def load_audio(path: Path) -> np.ndarray:
    import soundfile as sf
    from math import gcd

    from scipy.signal import resample_poly

    try:
        x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:
        if not shutil.which("afconvert"):
            raise SystemExit(f"読めない形式で afconvert もありません: {path}")
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "a.wav"
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(path), str(wav)], check=True)
            x, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if sr != SR:
        g = gcd(sr, SR)
        x = resample_poly(x, SR // g, sr // g).astype("float32")
    return x


def load_glossary(path: Path) -> list[str]:
    if not path.is_file():
        return []
    terms = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            terms.append(line)
    return terms


def build_prompt(terms: list[str], context: str = "") -> tuple[str, int]:
    """用語を「、」でつないで prompt にする。長すぎる分は落とし、落とした数を返す。"""
    out, used = [], 0
    head = (context + "。" if context else "") + "固有名詞: "
    n = len(head)
    for t in terms:
        if n + len(t) + 1 > PROMPT_MAX_CHARS:
            break
        out.append(t)
        n += len(t) + 1
        used += 1
    prompt = head + "、".join(out) + "。" if out else context
    return prompt, len(terms) - used


# ---------- 書き起こし ----------
def transcribe(x: np.ndarray, model: str, prompt: str, lang: str) -> list[dict]:
    import mlx_whisper

    res = mlx_whisper.transcribe(
        x,
        path_or_hf_repo=model,
        language=lang,
        initial_prompt=prompt or None,
        condition_on_previous_text=False,  # 繰り返し幻覚を連鎖させない
        temperature=(0.0, 0.2, 0.4),
        compression_ratio_threshold=2.2,
        logprob_threshold=-1.0,
        no_speech_threshold=0.5,
        word_timestamps=False,
        verbose=None,
    )
    segs = []
    for s in res["segments"]:
        text = s["text"].strip()
        if not text:
            continue
        segs.append({
            "start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2), "text": text,
            "avg_logprob": round(float(s.get("avg_logprob", 0.0)), 3),
            "no_speech_prob": round(float(s.get("no_speech_prob", 0.0)), 3),
            "compression_ratio": round(float(s.get("compression_ratio", 0.0)), 2),
        })
    return drop_hallucinations(segs)


def collapse_loops(text: str) -> str:
    """同じ語句（2字以上）が3回以上つながる繰り返しループを1回にする。"""
    return re.sub(r"(.{2,40}?)(?:\1){2,}", r"\1", text)


def drop_hallucinations(segs: list[dict]) -> list[dict]:
    """無音での定型幻覚（ご視聴ありがとうございました 等）と、同一文の3連続以上の繰り返しを落とす。"""
    stock = re.compile(r"^(ご視聴ありがとうございました|チャンネル登録|ありがとうございました)[。！!\s]*$")
    out = []
    for s in segs:
        s["text"] = collapse_loops(s["text"])
        if s["no_speech_prob"] > 0.6 and s["avg_logprob"] < -1.0:
            continue
        if stock.match(s["text"]) and s["avg_logprob"] < -0.8:
            continue
        if len(out) >= 2 and s["text"] == out[-1]["text"] == out[-2]["text"]:
            continue
        out.append(s)
    return out


# ---------- 話者 ----------
def cluster_speakers(E: np.ndarray, dur: np.ndarray, k: int, max_k: int, thr: float):
    """k>0 ならその数、0 なら凝集型クラスタで数を決める（小さい群は近い群へ併合）。最後に球面 k-means で整える。"""
    from scipy.cluster.hierarchy import fcluster, linkage

    poc = _poc()
    if len(E) < 2:
        return np.zeros(len(E), dtype=int), E[:1].copy()
    if k <= 0:
        Z = linkage(E, method="average", metric="cosine")
        lab = fcluster(Z, t=thr, criterion="distance") - 1
        k = int(lab.max()) + 1
        # 全体の5%未満しか話さない群は数に数えない
        tot = dur.sum()
        big = [j for j in range(k) if dur[lab == j].sum() >= 0.05 * tot]
        k = max(1, min(max_k, len(big)))
    k = max(1, min(k, len(E)))
    if k == 1:
        c = (E * dur[:, None]).sum(0)
        return np.zeros(len(E), dtype=int), (c / (np.linalg.norm(c) + 1e-9))[None]
    return poc.kmeans_cos(E, dur, k)


def name_groups(C: np.ndarray, names: list[str], prints: np.ndarray, thr: float):
    """群→名前。同じ名前は類似度が最大の群だけに付け、残りは話者A/B…。"""
    k = len(C)
    label = [None] * k
    score = [0.0] * k
    if len(names):
        S = C @ prints.T  # (k, n)
        pairs = sorted(((S[j, i], j, i) for j in range(k) for i in range(len(names))), reverse=True)
        used_g, used_n = set(), set()
        for sc, j, i in pairs:
            if sc < thr:
                break
            if j in used_g or i in used_n:
                continue
            label[j], score[j] = names[i], float(sc)
            used_g.add(j)
            used_n.add(i)
        for j in range(k):
            if label[j] is None:
                score[j] = float(S[j].max())
    # 名前の無い群は発話量の多い順に 話者A, B, ...
    return label, score


def run(a: argparse.Namespace) -> int:
    t_all = time.time()
    audio = Path(a.audio).expanduser()
    t0 = time.time()
    x = load_audio(audio)
    t_load = time.time() - t0

    terms = load_glossary(Path(a.glossary).expanduser())
    prompt, dropped = build_prompt(terms, a.context)
    if dropped:
        print(f"注意: 用語集 {dropped} 語が prompt に入りきらず省略（先頭の語を優先）", file=sys.stderr)

    t0 = time.time()
    segs = transcribe(x, a.model, prompt, a.lang)
    t_asr = time.time() - t0

    poc = _poc()
    emb = poc.Embedder()
    t0 = time.time()
    idx = [i for i, s in enumerate(segs) if s["end"] - s["start"] >= a.min_embed_sec]
    wavs = []
    for i in idx:
        s = segs[i]
        a0, a1 = int(s["start"] * SR), int(min(s["end"], s["start"] + a.max_embed_sec) * SR)
        wavs.append(x[a0:a1])
    E = emb(wavs) if wavs else np.zeros((0, 192), dtype="float32")
    t_emb = time.time() - t0
    if len(E) == 0:
        raise SystemExit("話者を分けられる長さの区間がありません")
    dur = np.array([min(segs[i]["end"] - segs[i]["start"], a.max_embed_sec) for i in idx])
    lab, C = cluster_speakers(E, dur, a.speakers, a.max_speakers, a.cluster_threshold)

    names, prints = poc.load_prints()
    gname, gscore = name_groups(C, names, prints, a.name_threshold)
    order = sorted(range(len(C)), key=lambda j: -dur[lab == j].sum())
    letters = iter("ABCDEFGHIJ")
    display = {}
    for j in order:
        display[j] = gname[j] or f"話者{next(letters)}"

    # 区間への割り当て。短くて埋め込めない区間は直前の話者を引き継ぐ
    S = E @ C.T
    srt = np.sort(S, axis=1)
    gap = srt[:, -1] - (srt[:, -2] if len(C) > 1 else -1.0)
    spk = [None] * len(segs)
    unsure = [True] * len(segs)
    for n, i in enumerate(idx):
        spk[i] = display[int(lab[n])]
        unsure[i] = bool(gap[n] < a.margin)
    prev = None
    for i in range(len(segs)):
        if spk[i] is None:
            spk[i] = prev or display[order[0]]
        prev = spk[i]
    for i, s in enumerate(segs):
        s["speaker"] = spk[i]
        s["unsure_speaker"] = unsure[i]

    groups = [{"name": display[j], "registered": gname[j] is not None, "score": round(gscore[j], 3),
               "segments": int((lab == j).sum()), "sec": round(float(dur[lab == j].sum()), 1)} for j in order]
    meta = {
        "audio": audio.name, "audio_sec": round(len(x) / SR, 1), "model": a.model, "lang": a.lang,
        "glossary_terms": len(terms), "glossary_dropped": dropped, "speakers": groups,
        "sec": {"load": round(t_load, 1), "asr": round(t_asr, 1), "embed": round(t_emb, 1),
                "total": round(time.time() - t_all, 1)},
    }

    out_dir = Path(a.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = a.name or audio.stem
    (out_dir / f"{stem}.json").write_text(json.dumps({"meta": meta, "segments": segs}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / f"{stem}.md").write_text(render_md(meta, segs), encoding="utf-8")
    for ext in ("json", "md"):
        (out_dir / f"{stem}.{ext}").chmod(0o600)
    print(json.dumps(meta, ensure_ascii=False))
    print(f"書き出し: {out_dir / (stem + '.md')} / .json")
    return 0


def fmt_t(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def render_md(meta: dict, segs: list[dict], join_gap: float = 2.0) -> str:
    """同じ話者が join_gap 秒以内に続く区間は1行にまとめる。迷いの多い区間には ? を付ける。"""
    lines = [f"# 書き起こし: {meta['audio']}", "",
             f"- 長さ {fmt_t(meta['audio_sec'])} / モデル {meta['model']} / 用語集 {meta['glossary_terms']} 語",
             "- 話者: " + "、".join(f"{g['name']}（{g['sec']}秒{'・声紋一致' if g['registered'] else ''}）" for g in meta["speakers"]),
             "- `?` は話者の判定が近接（迷い）の区間", ""]
    cur = None
    for s in segs:
        mark = "?" if s["unsure_speaker"] else ""
        if cur and cur["speaker"] == s["speaker"] and s["start"] - cur["end"] <= join_gap:
            cur["text"] += s["text"]
            cur["end"] = s["end"]
            cur["mark"] = cur["mark"] or mark
        else:
            if cur:
                lines.append(f"[{fmt_t(cur['start'])}] **{cur['speaker']}**{cur['mark']}: {cur['text']}")
            cur = {"start": s["start"], "end": s["end"], "speaker": s["speaker"], "text": s["text"], "mark": mark}
    if cur:
        lines.append(f"[{fmt_t(cur['start'])}] **{cur['speaker']}**{cur['mark']}: {cur['text']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--audio", required=True, help="録音ファイル（opus/wav/flac/m4a など）")
    p.add_argument("--name", help="出力のファイル名（拡張子なし）。既定は音声のファイル名")
    p.add_argument("--out-dir", default=str(OUT_DIR))
    p.add_argument("--glossary", default=str(GLOSSARY))
    p.add_argument("--context", default="", help="prompt の先頭に付ける一文（例: 面談の種類）。固有名詞は用語集へ")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--lang", default="ja")
    p.add_argument("--speakers", type=int, default=0, help="話者数（0=自動）")
    p.add_argument("--max-speakers", type=int, default=6)
    p.add_argument("--cluster-threshold", type=float, default=0.6, help="自動時の凝集クラスタの cosine 距離しきい値")
    p.add_argument("--name-threshold", type=float, default=0.5, help="群の重心と声紋の類似度がこれ以上なら名前を付ける")
    p.add_argument("--margin", type=float, default=0.1, help="区間の1位と2位の群の差がこれ未満なら迷い")
    p.add_argument("--min-embed-sec", type=float, default=1.0)
    p.add_argument("--max-embed-sec", type=float, default=15.0)
    return run(p.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
