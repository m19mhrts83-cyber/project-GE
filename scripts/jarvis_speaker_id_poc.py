#!/usr/bin/env python3
"""話者の声紋照合 PoC（手元のみ・従量 AI API なし）。

SpeechBrain ECAPA-TDNN（VoxCeleb 学習済み・公開モデル）で声の埋め込みを作り、
登録済みの声紋とのコサイン類似度で「誰の声か」を当てる。しきい値未満は「話者？」。

音声・書き起こし・声紋は個人情報。保存先は既定で ~/.jarvis_state/speaker_id/（非公開）。
このスクリプトに人名・音声・メールの固定値は書かない。

サブコマンド:
  enroll    --name <話者名> --wav a.wav [--wav b.wav ...]  … 声紋を登録（10〜30秒×数本推奨）
  identify  --wav rec.wav [--segments seg.json]           … 区間ごとに照合（区間なしは窓で切る）
  bench-librispeech --root <LibriSpeech/dev-clean-2>       … 公開音声で当たり率・迷い・速度を測る
  speakly   --opus rec.opus [--align asr.json] --out res.json … Speakly 録音を区間で切り、群→名前の候補・迷い
  enroll-recurring --name <話者名> --opus a.opus --others b.opus c.opus … 繰り返し出る声を登録

依存（作業用 venv に入れる）: torch torchaudio speechbrain soundfile numpy scipy
音声の読み込みは soundfile（wav/flac/ogg opus）。m4a/mp3 は ffmpeg 等で wav 16kHz mono にしてから渡す。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 16000
STATE = Path.home() / ".jarvis_state" / "speaker_id"
MODEL_DIR = STATE / "models" / "spkrec-ecapa-voxceleb"
VOICEPRINTS = STATE / "voiceprints.npz"


# ---------- 音声 ----------
def load_wav(path: Path) -> np.ndarray:
    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if sr != SR:
        from scipy.signal import resample_poly
        from math import gcd

        g = gcd(sr, SR)
        x = resample_poly(x, SR // g, sr // g).astype("float32")
    return x


def car_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    """車内を模した低域寄りの雑音（ブラウン＋ピンク気味）。"""
    w = rng.standard_normal(n).astype("float32")
    brown = np.cumsum(w)
    brown -= np.convolve(brown, np.ones(4000) / 4000, mode="same")  # ドリフト除去
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.arange(len(spec)) + 1
    pink = np.fft.irfft(spec / np.sqrt(f), n).astype("float32")
    noise = brown / (np.std(brown) + 1e-9) + 0.5 * pink / (np.std(pink) + 1e-9)
    return noise.astype("float32")


def add_noise(x: np.ndarray, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    n = car_noise(len(x), rng)
    px = np.mean(x**2) + 1e-12
    pn = np.mean(n**2) + 1e-12
    n *= np.sqrt(px / (pn * 10 ** (snr_db / 10)))
    return (x + n).astype("float32")


def far_field(x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """対面・卓上マイクの遠さを模した簡易残響（指数減衰インパルス）。"""
    t = np.arange(int(0.25 * SR)) / SR
    ir = rng.standard_normal(len(t)).astype("float32") * np.exp(-t / 0.06)
    ir[0] = 1.0
    y = np.convolve(x, ir / np.sqrt(np.sum(ir**2)), mode="full")[: len(x)]
    return (y / (np.max(np.abs(y)) + 1e-9) * np.max(np.abs(x))).astype("float32")


# ---------- 埋め込み ----------
class Embedder:
    def __init__(self) -> None:
        import torch
        from speechbrain.inference.speaker import EncoderClassifier

        torch.set_num_threads(max(1, torch.get_num_threads()))
        self.torch = torch
        self.model = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            savedir=str(MODEL_DIR),
            run_opts={"device": "cpu"},
        )

    def __call__(self, wavs: list[np.ndarray]) -> np.ndarray:
        torch = self.torch
        out = []
        for w in wavs:
            with torch.no_grad():
                e = self.model.encode_batch(torch.from_numpy(w).unsqueeze(0))
            v = e.squeeze().cpu().numpy()
            out.append(v / (np.linalg.norm(v) + 1e-9))
        return np.stack(out)


def classify(emb: np.ndarray, names: list[str], prints: np.ndarray, thr: float, margin: float):
    sims = emb @ prints.T  # (n, k)
    order = np.argsort(-sims, axis=1)
    best = sims[np.arange(len(sims)), order[:, 0]]
    second = sims[np.arange(len(sims)), order[:, 1]] if prints.shape[0] > 1 else np.full(len(sims), -1.0)
    labels = []
    for i in range(len(sims)):
        if best[i] < thr or best[i] - second[i] < margin:
            labels.append(None)  # 話者？
        else:
            labels.append(names[order[i, 0]])
    return labels, best


# ---------- enroll / identify ----------
def load_prints() -> tuple[list[str], np.ndarray]:
    if not VOICEPRINTS.is_file():
        return [], np.zeros((0, 192), dtype="float32")
    d = np.load(VOICEPRINTS, allow_pickle=False)
    return [str(n) for n in d["names"]], d["prints"]


def cmd_enroll(a: argparse.Namespace) -> int:
    emb = Embedder()
    vs = emb([load_wav(Path(p)) for p in a.wav])
    v = vs.mean(axis=0)
    v /= np.linalg.norm(v)
    names, prints = load_prints()
    if a.name in names:
        prints[names.index(a.name)] = v
    else:
        names.append(a.name)
        prints = np.vstack([prints, v[None]]) if len(prints) else v[None]
    STATE.mkdir(parents=True, exist_ok=True)
    np.savez(VOICEPRINTS, names=np.array(names), prints=prints.astype("float32"))
    VOICEPRINTS.chmod(0o600)
    print(f"登録: {len(names)}名（{VOICEPRINTS}）")
    return 0


def cmd_identify(a: argparse.Namespace) -> int:
    names, prints = load_prints()
    if not names:
        raise SystemExit("声紋がありません。先に enroll してください。")
    x = load_wav(Path(a.wav))
    if a.segments:
        segs = json.loads(Path(a.segments).read_text(encoding="utf-8"))
        spans = [(float(s["start"]), float(s["end"]), s.get("speaker")) for s in segs]
    else:
        step, win = a.window / 2, a.window
        spans = [(t, t + win, None) for t in np.arange(0, max(0.0, len(x) / SR - win) + 1e-6, step)]
    emb = Embedder()
    t0 = time.time()
    wavs = [x[int(s * SR) : int(e * SR)] for s, e, _ in spans]
    keep = [i for i, w in enumerate(wavs) if len(w) >= int(0.8 * SR)]
    E = emb([wavs[i] for i in keep])
    labels, best = classify(E, names, prints, a.threshold, a.margin)
    res = []
    for j, i in enumerate(keep):
        s, e, g = spans[i]
        res.append({"start": round(s, 2), "end": round(e, 2), "src_speaker": g, "guess": labels[j] or "話者？", "score": round(float(best[j]), 3)})
    # 元の話者ラベル（Speaker N）ごとの多数決
    by: dict[str, dict[str, int]] = {}
    for r in res:
        if r["src_speaker"]:
            by.setdefault(r["src_speaker"], {}).setdefault(r["guess"], 0)
            by[r["src_speaker"]][r["guess"]] += 1
    out = {"segments": res, "by_src_speaker": by, "sec": round(time.time() - t0, 1)}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"書き出し: {a.out}")
    else:
        print(text)
    return 0


# ---------- 公開音声での検証 ----------
def cmd_bench(a: argparse.Namespace) -> int:
    rng_py = random.Random(a.seed)
    rng = np.random.default_rng(a.seed)
    root = Path(a.root)
    spk_files: dict[str, dict[str, list[Path]]] = {}
    for f in sorted(root.glob("*/*/*.flac")):
        spk, ch = f.parts[-3], f.parts[-2]
        spk_files.setdefault(spk, {}).setdefault(ch, []).append(f)
    spks = sorted(spk_files)
    print(f"話者 {len(spks)} 名")

    # 登録: 1つの章から 10〜30秒の声を3本（章を分けられれば分ける）
    # 試験: 登録に使っていない発話を 1.5〜8秒の区間に切る
    enroll_wavs: dict[str, list[np.ndarray]] = {}
    test_wavs: dict[str, list[np.ndarray]] = {}
    for s in spks:
        files = [f for ch in sorted(spk_files[s]) for f in spk_files[s][ch]]
        rng_py.shuffle(files)
        audio = [load_wav(f) for f in files]
        en, used = [], 0
        buf = np.zeros(0, dtype="float32")
        while len(en) < 3 and used < len(audio):
            buf = np.concatenate([buf, audio[used]])
            used += 1
            if len(buf) >= 15 * SR:
                en.append(buf[: 20 * SR])
                buf = np.zeros(0, dtype="float32")
        enroll_wavs[s] = en
        segs = []
        for w in audio[used:]:
            p = 0
            while p + int(1.5 * SR) <= len(w):
                L = int(rng.uniform(1.5, 8.0) * SR)
                segs.append(w[p : p + L])
                p += L
        rng_py.shuffle(segs)
        test_wavs[s] = segs[: a.per_speaker]

    emb = Embedder()
    t0 = time.time()
    prints_all = {}
    for s in spks:
        v = emb(enroll_wavs[s]).mean(axis=0)
        prints_all[s] = v / np.linalg.norm(v)

    conditions = {
        "clean(静かな室内)": lambda w: w,
        "far(対面・卓上の残響)": lambda w: far_field(w, rng),
        "car10dB(車内・普通)": lambda w: add_noise(w, 10, rng),
        "car5dB(車内・うるさい)": lambda w: add_noise(w, 5, rng),
        "car0dB(高速・窓あけ)": lambda w: add_noise(far_field(w, rng), 0, rng),
    }
    emb_sec, audio_sec = 0.0, 0.0
    test_emb: dict[str, dict[str, np.ndarray]] = {c: {} for c in conditions}
    test_len: dict[str, np.ndarray] = {}
    for s in spks:
        test_len[s] = np.array([len(w) / SR for w in test_wavs[s]])
        for c, fn in conditions.items():
            t1 = time.time()
            test_emb[c][s] = emb([fn(w) for w in test_wavs[s]])
            emb_sec += time.time() - t1
            audio_sec += float(test_len[s].sum())
    print(f"埋め込み速度: 音声 {audio_sec/3600:.2f} 時間を {emb_sec:.0f} 秒（1時間あたり {emb_sec/(audio_sec/3600):.0f} 秒・CPU）")

    # 家族・取引先を想定: 登録5名＋未登録2名が混ざる場面を繰り返す
    results = []
    for c in conditions:
        for thr in a.thresholds:
            agg = {"n": 0, "ok": 0, "wrong": 0, "unk": 0, "short_n": 0, "short_ok": 0, "short_unk": 0,
                   "stranger_n": 0, "stranger_unk": 0, "cl_n": 0, "cl_ok": 0, "cl_unk": 0}
            for trial in range(a.trials):
                r = random.Random(a.seed * 1000 + trial)
                pool = r.sample(spks, a.enrolled + a.strangers)
                enrolled, strangers = pool[: a.enrolled], pool[a.enrolled :]
                P = np.stack([prints_all[s] for s in enrolled])
                for s in enrolled + strangers:
                    E = test_emb[c][s]
                    labels, _ = classify(E, enrolled, P, thr, a.margin)
                    lens = test_len[s]
                    for lab, ln in zip(labels, lens):
                        if s in enrolled:
                            agg["n"] += 1
                            agg["ok"] += lab == s
                            agg["wrong"] += lab is not None and lab != s
                            agg["unk"] += lab is None
                            if ln < 3.0:
                                agg["short_n"] += 1
                                agg["short_ok"] += lab == s
                                agg["short_unk"] += lab is None
                        else:
                            agg["stranger_n"] += 1
                            agg["stranger_unk"] += lab is None
                    # 「Speaker N」単位（同じ人の区間10本を多数決）
                    for k in range(0, len(labels) - 9, 10):
                        votes = [l for l in labels[k : k + 10] if l]
                        guess = max(set(votes), key=votes.count) if len(votes) >= 3 else None
                        if s in enrolled:
                            agg["cl_n"] += 1
                            agg["cl_ok"] += guess == s
                            agg["cl_unk"] += guess is None
            pct = lambda x, n: round(100 * x / n, 1) if n else None
            results.append({
                "condition": c, "threshold": thr,
                "区間_当たり%": pct(agg["ok"], agg["n"]),
                "区間_誤り%": pct(agg["wrong"], agg["n"]),
                "区間_迷い(話者？)%": pct(agg["unk"], agg["n"]),
                "区間_名前を付けた中の正解%": pct(agg["ok"], agg["ok"] + agg["wrong"]),
                "3秒未満_当たり%": pct(agg["short_ok"], agg["short_n"]),
                "3秒未満_迷い%": pct(agg["short_unk"], agg["short_n"]),
                "未登録の人を話者？にできた%": pct(agg["stranger_unk"], agg["stranger_n"]),
                "話者まとめ(10区間多数決)_当たり%": pct(agg["cl_ok"], agg["cl_n"]),
                "話者まとめ_迷い%": pct(agg["cl_unk"], agg["cl_n"]),
            })
    out = {
        "dataset": "LibriSpeech dev-clean-2（英語の朗読・公開データ）",
        "enrolled": a.enrolled, "strangers": a.strangers, "trials": a.trials, "margin": a.margin,
        "per_hour_cpu_sec": round(emb_sec / (audio_sec / 3600), 1),
        "total_sec": round(time.time() - t0, 1),
        "results": results,
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in results:
        print(json.dumps(r, ensure_ascii=False))
    print(f"書き出し: {a.out}")
    return 0


def _norm_ja(t: str) -> str:
    import re

    return re.sub(r"[\s、。,.!?！？「」…ー・]", "", t)


def align_offsets(rows: list[dict], asr: list[dict], win: int = 15) -> np.ndarray:
    """書き起こしの区間ごとの時刻ずれ（秒）を、手元 ASR の結果（[{s,e,t}]）との文字 bigram 一致で推定する。

    10文字以上の区間で一致の多い位置を取り、前後 win 区間の中央値で平滑化。取れない所は近くの値で埋める。
    """
    chars, times = [], []
    for a in asr:
        t = _norm_ja(a["t"])
        for i, c in enumerate(t):
            chars.append(c)
            times.append(a["s"] + (a["e"] - a["s"]) * i / max(1, len(t)))
    S = "".join(chars)
    idx: dict[str, list[int]] = {}
    for i in range(len(S) - 1):
        idx.setdefault(S[i : i + 2], []).append(i)
    raw = np.full(len(rows), np.nan)
    for k, r in enumerate(rows):
        t = _norm_ja(r.get("text", ""))
        if len(t) < 10:
            continue
        votes: dict[int, int] = {}
        for i in range(len(t) - 1):
            ps = idx.get(t[i : i + 2], [])
            if len(ps) > 200:
                continue
            for p in ps:
                b = round((times[min(max(p - i, 0), len(times) - 1)] - r["time"] / 1000) / 2)
                votes[b] = votes.get(b, 0) + 1
        if votes:
            b, v = max(votes.items(), key=lambda kv: kv[1])
            if v >= 0.4 * (len(t) - 1):
                raw[k] = b * 2
    sm = np.array([np.nanmedian(raw[max(0, i - win) : i + win + 1]) if np.isfinite(raw[max(0, i - win) : i + win + 1]).sum() >= 3 else np.nan for i in range(len(raw))])
    ok = np.where(np.isfinite(sm))[0]
    if len(ok) == 0:
        return np.zeros(len(rows))
    return np.interp(np.arange(len(sm)), ok, sm[ok])


# ---------- Speakly の録音（opus＋transcript.jsonl）----------
def speakly_segments(opus: Path, transcript: Path | None, offset: float, x: np.ndarray, asr: list[dict] | None = None):
    """transcript.jsonl の区間（time＝録音頭からの ms・終わりの時刻なし）を音声の区間にする。

    終わり＝次の区間の頭／文字数×0.18秒＋1秒／15秒 のうち短い方。1秒未満と音声の外は捨てる。
    """
    tp = transcript or opus.with_name(opus.name[: -len(opus.suffix)] + ".transcript.jsonl")
    rows = [json.loads(l) for l in tp.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = sorted((r for r in rows if r.get("type", "transcript") == "transcript"), key=lambda r: r["time"])
    audio_sec = len(x) / SR
    offs = align_offsets(rows, asr) if asr else np.full(len(rows), offset)
    last = rows[-1]["time"] / 1000 + offs[-1] if rows else 0.0
    warn = None
    if last > audio_sec + 30:
        warn = (f"書き起こしの最後（{last:.0f}秒）が音声の長さ（{audio_sec:.0f}秒）より長い。"
                "録音の途中が抜けている恐れ。--align（手元 ASR の結果）か --offset（負の値）で時刻を合わせる")
    st = [r["time"] / 1000 + o for r, o in zip(rows, offs)]
    segs = []
    for i, r in enumerate(rows):
        s = st[i]
        nxt = st[i + 1] if i + 1 < len(rows) else s + 15
        e = min(nxt, s + len(r.get("text", "")) * 0.18 + 1.0, s + 15)
        if s < 0 or e > audio_sec or e - s < 1.0:
            continue
        segs.append({"id": r.get("id"), "row": i, "start": round(s, 2), "end": round(e, 2)})
    return segs, warn


def kmeans_cos(E: np.ndarray, w: np.ndarray, k: int, iters: int = 50):
    """重み付きの球面 k-means。初期値は最も長い区間と、それから一番遠い区間を順に取る。"""
    C = [E[int(np.argmax(w))]]
    while len(C) < k:
        C.append(E[int(np.argmin(np.max(E @ np.stack(C).T, axis=1)))])
    C = np.stack(C)
    for _ in range(iters):
        lab = (E @ C.T).argmax(1)
        C = np.stack([(E[lab == j] * w[lab == j, None]).sum(0) if (lab == j).any() else C[j] for j in range(k)])
        C /= np.linalg.norm(C, axis=1, keepdims=True) + 1e-9
    return (E @ C.T).argmax(1), C


def cmd_speakly(a: argparse.Namespace) -> int:
    t0 = time.time()
    opus = Path(a.opus)
    x = load_wav(opus)
    t_load = time.time() - t0
    asr = json.loads(Path(a.align).read_text(encoding="utf-8")) if a.align else None
    segs, warn = speakly_segments(opus, Path(a.transcript) if a.transcript else None, a.offset, x, asr)
    if warn:
        print("注意:", warn, file=sys.stderr)
    emb = Embedder()
    t1 = time.time()
    E = emb([x[int(s["start"] * SR) : int(s["end"] * SR)] for s in segs])
    t_emb = time.time() - t1
    dur = np.array([s["end"] - s["start"] for s in segs])
    lab, C = kmeans_cos(E, dur, a.groups)
    names, prints = load_prints()
    # 群（話者N）ごとに名前を当てる: 群の重心と声紋の類似度
    groups = []
    for j in range(a.groups):
        sims = C[j] @ prints.T if len(names) else np.zeros(0)
        best = int(np.argmax(sims)) if len(sims) else -1
        sc = float(sims[best]) if best >= 0 else 0.0
        state = "named" if sc >= a.name_threshold else ("ask" if sc >= a.ask_threshold else "unknown")
        groups.append({"group": j, "segments": int((lab == j).sum()), "sec": round(float(dur[lab == j].sum()), 1),
                       "candidate": names[best] if best >= 0 else None, "score": round(sc, 3), "state": state})
    # 同じ名前は1つの群にだけ付ける（2位以下の群は「それ以外」）
    for g in groups:
        if g["state"] != "unknown" and any(
            h is not g and h["candidate"] == g["candidate"] and h["score"] > g["score"] and h["state"] == "named" for h in groups
        ):
            g["state"] = "unknown"
    # 区間ごと: 群の名前に、区間自身の類似度が低い・2群の差が小さいものを「迷い」として足す
    S = E @ C.T
    srt = np.sort(S, axis=1)
    gap = srt[:, -1] - (srt[:, -2] if a.groups > 1 else -1.0)
    out_segs = []
    for i, s in enumerate(segs):
        g = groups[lab[i]]
        unsure = bool(gap[i] < a.margin)
        if g["state"] == "named" and len(names):
            unsure = unsure or float(E[i] @ prints[names.index(g["candidate"])]) < a.seg_threshold
        out_segs.append({**s, "group": int(lab[i]), "unsure": unsure, "gap": round(float(gap[i]), 3)})
    sep = float(C[0] @ C[1]) if a.groups == 2 else None
    out = {
        "opus": opus.name, "warning": warn, "groups": groups, "segments": out_segs,
        "unsure_rate": round(float(np.mean([s["unsure"] for s in out_segs])), 3) if out_segs else None,
        "centroid_cos": round(sep, 3) if sep is not None else None,
        "audio_sec": round(len(x) / SR, 1), "segment_sec": round(float(dur.sum()), 1),
        "load_sec": round(t_load, 1), "embed_sec": round(t_emb, 1),
    }
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        Path(a.out).chmod(0o600)
        print(json.dumps({k: v for k, v in out.items() if k != "segments"}, ensure_ascii=False))
        print(f"書き出し: {a.out}")
    else:
        print(text)
    return 0


def cmd_enroll_recurring(a: argparse.Namespace) -> int:
    """基準の録音を2群に分け、ほかの録音に繰り返し出てくる方の群を声紋として登録する（本人の声を正解なしで作る）。"""
    emb = Embedder()

    def embed(p: str) -> tuple[np.ndarray, np.ndarray]:
        x = load_wav(Path(p))
        asr = json.loads(Path(a.align).read_text(encoding="utf-8")) if a.align and p == a.opus else None
        segs, warn = speakly_segments(Path(p), None, a.offset if p == a.opus else -1.0, x, asr)
        if warn:
            print(f"注意（{Path(p).name}）:", warn, file=sys.stderr)
        E = emb([x[int(s["start"] * SR) : int(s["end"] * SR)] for s in segs])
        return E, np.array([s["end"] - s["start"] for s in segs])

    E, dur = embed(a.opus)
    lab, C = kmeans_cos(E, dur, 2)
    rec = np.zeros(2)
    for p in a.others:
        Eo, _ = embed(p)
        rec += [(Eo @ C[j] > a.recur_threshold).mean() for j in (0, 1)]
    j = int(np.argmax(rec))
    rate = rec / max(1, len(a.others))
    print(f"繰り返し出る率: 群0={rate[0]:.3f} 群1={rate[1]:.3f} → 群{j}（重心どうしの類似度 {float(C[0] @ C[1]):.3f}）")
    if rate[j] < 2 * rate[1 - j]:
        print("差が小さいため登録しない（別の録音を足すか、手で確かめる）", file=sys.stderr)
        return 1
    names, prints = load_prints()
    v = C[j]
    if a.name in names:
        prints[names.index(a.name)] = v
    else:
        names.append(a.name)
        prints = np.vstack([prints, v[None]]) if len(prints) else v[None]
    STATE.mkdir(parents=True, exist_ok=True)
    np.savez(VOICEPRINTS, names=np.array(names), prints=prints.astype("float32"))
    VOICEPRINTS.chmod(0o600)
    print(f"登録: {len(names)}名（{VOICEPRINTS}）")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    pe = sub.add_parser("enroll")
    pe.add_argument("--name", required=True)
    pe.add_argument("--wav", action="append", required=True)
    pe.set_defaults(func=cmd_enroll)

    pi = sub.add_parser("identify")
    pi.add_argument("--wav", required=True)
    pi.add_argument("--segments", help='JSON [{"start":秒,"end":秒,"speaker":"Speaker 1"}, ...]')
    pi.add_argument("--window", type=float, default=3.0)
    pi.add_argument("--threshold", type=float, default=0.35)
    pi.add_argument("--margin", type=float, default=0.05)
    pi.add_argument("--out")
    pi.set_defaults(func=cmd_identify)

    pb = sub.add_parser("bench-librispeech")
    pb.add_argument("--root", required=True)
    pb.add_argument("--per-speaker", type=int, default=60)
    pb.add_argument("--enrolled", type=int, default=5)
    pb.add_argument("--strangers", type=int, default=2)
    pb.add_argument("--trials", type=int, default=30)
    pb.add_argument("--thresholds", type=float, nargs="+", default=[0.25, 0.35, 0.45])
    pb.add_argument("--margin", type=float, default=0.05)
    pb.add_argument("--seed", type=int, default=7)
    pb.add_argument("--out", default=str(STATE / "bench" / "librispeech.json"))
    pb.set_defaults(func=cmd_bench)

    ps = sub.add_parser("speakly", help="Speakly の録音（opus＋transcript.jsonl）を区間で切り、群に分けて名前の候補を当てる")
    ps.add_argument("--opus", required=True)
    ps.add_argument("--transcript", help="既定は同じ名前の .transcript.jsonl")
    ps.add_argument("--offset", type=float, default=-1.0,
                    help="書き起こしの時刻に足す秒。time は話し始めより約1秒遅い（実録音11本で -1〜-2秒）。録音が途中で抜けた時はさらに負の値")
    ps.add_argument("--align", help='手元 ASR の結果 JSON [{"s":秒,"e":秒,"t":"文"}]。区間ごとに時刻を合わせる（--offset より優先）')
    ps.add_argument("--groups", type=int, default=2)
    ps.add_argument("--name-threshold", type=float, default=0.6, help="群の重心と声紋の類似度がこれ以上なら名前を付ける")
    ps.add_argument("--ask-threshold", type=float, default=0.5, help="これ以上・名前未満なら本人に聞く")
    ps.add_argument("--seg-threshold", type=float, default=0.35, help="名前の付いた群でも区間の類似度がこれ未満なら迷い")
    ps.add_argument("--margin", type=float, default=0.1, help="区間の1位と2位の群の差がこれ未満なら迷い")
    ps.add_argument("--out")
    ps.set_defaults(func=cmd_speakly)

    pr = sub.add_parser("enroll-recurring", help="基準録音の2群のうち、ほかの録音に繰り返し出る声を登録")
    pr.add_argument("--name", required=True)
    pr.add_argument("--opus", required=True, help="2人の会話の録音")
    pr.add_argument("--others", nargs="+", required=True, help="同じ人が居るはずのほかの録音")
    pr.add_argument("--offset", type=float, default=-1.0, help="基準録音の書き起こしの時刻に足す秒")
    pr.add_argument("--align", help="基準録音の手元 ASR の結果 JSON（speakly と同じ）")
    pr.add_argument("--recur-threshold", type=float, default=0.45)
    pr.set_defaults(func=cmd_enroll_recurring)

    a = p.parse_args(argv)
    return int(a.func(a))


if __name__ == "__main__":
    sys.exit(main())
