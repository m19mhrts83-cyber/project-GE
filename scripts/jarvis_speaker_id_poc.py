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

依存（作業用 venv に入れる）: torch torchaudio speechbrain soundfile numpy scipy
音声の読み込みは soundfile（wav/flac）。m4a/mp3 は ffmpeg 等で wav 16kHz mono にしてから渡す。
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

    a = p.parse_args(argv)
    return int(a.func(a))


if __name__ == "__main__":
    sys.exit(main())
