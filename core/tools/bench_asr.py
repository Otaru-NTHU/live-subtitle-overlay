"""Measure ASR latency and accuracy on a fixture recording, fed in real time.

    uv run python -m core.tools.bench_asr                                  # mlx-whisper turbo (Apple Silicon)
    uv run python -m core.tools.bench_asr --engine faster_whisper --model small --device cpu
    uv run python -m core.tools.bench_asr --mt ollama --mt-model qwen3:8b  # also time the final translation

Latency of a final = wall time when the final text arrives minus wall time when the
audio up to the end of its region was fed. The region already ends with
``final_silence_ms`` of silence, so "speaker stops -> final" = that + final_silence_ms.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from core.audio.sources import FileSource
from core.engines import registry
from core.models import Glossary

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
SIMPLIFIED = "们这说时统语译们会为个们来对开关题问"


def norm(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum()).lower()


def cer(hyp: str, ref: str) -> float:
    h, r = norm(hyp), norm(ref)
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hc in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc))
        prev = cur
    return prev[-1] / max(1, len(r))


async def run(args: argparse.Namespace) -> dict:
    options: dict = {"model": args.model, "allow_download": False, "final_silence_ms": args.final_silence_ms}
    if args.models_dir:
        options["models_dir"] = args.models_dir
    if args.engine == "faster_whisper":
        options.update(device=args.device, compute_type=args.compute_type)
    asr = registry.create_asr(args.engine, options)

    decode_times: list[tuple[float, float]] = []  # (audio seconds, decode seconds)
    inner = asr.transcribe

    def timed(audio, prompt):
        t = time.perf_counter()
        try:
            return inner(audio, prompt)
        finally:
            decode_times.append((len(audio) / 16000, time.perf_counter() - t))

    asr.transcribe = timed  # type: ignore[method-assign]

    t0 = time.perf_counter()
    await asr.start(args.lang, [])
    load_s = time.perf_counter() - t0
    decode_times.clear()  # drop the warm-up decode

    mt = None
    if args.mt:
        mt = registry.create_mt(args.mt, {"model": args.mt_model} if args.mt_model else {})
        if hasattr(mt, "warmup"):
            await mt.warmup()

    finals: list[dict] = []
    first_partial: list[float] = []
    start_wall = 0.0
    context: list[str] = []

    async def consume() -> None:
        async for ev in asr.events():
            now = time.perf_counter() - start_wall
            if ev.kind == "partial" and len(first_partial) < len(finals) + 1:
                first_partial.append(now - ev.t_start)
            if ev.kind != "final":
                continue
            row = {"text": ev.text, "t_end": round(ev.t_end, 2), "asr_latency_s": round(now - ev.t_end, 3)}
            if mt is not None:
                t = time.perf_counter()
                row["tr"] = await mt.translate(ev.text, args.lang, args.target, context[-2:], Glossary())
                row["mt_s"] = round(time.perf_counter() - t, 3)
                row["final_tr_latency_s"] = round(time.perf_counter() - start_wall - ev.t_end, 3)
                context.append(ev.text)
            finals.append(row)

    consumer = asyncio.create_task(consume())
    start_wall = time.perf_counter()
    async for chunk in FileSource(Path(args.audio), realtime=True).chunks():
        await asr.feed(chunk)
    await asr.stop()
    await consumer

    ref_path = Path(args.audio).with_suffix(".txt")
    ref = ref_path.read_text(encoding="utf-8") if ref_path.exists() else ""
    hyp = "".join(f["text"] for f in finals)
    lat = [f["asr_latency_s"] for f in finals]
    partial = [d for a, d in decode_times]
    out = {
        "engine": args.engine,
        "model": args.model,
        "device": args.device if args.engine == "faster_whisper" else "gpu (mlx)",
        "load_s": round(load_s, 2),
        "finals": len(finals),
        "ref_sentences": len([r for r in ref.splitlines() if r.strip()]),
        "cer": round(cer(hyp, ref), 4) if ref else None,
        "simplified_chars": sorted({c for c in hyp if c in SIMPLIFIED}),
        "final_latency_s": {"mean": round(statistics.mean(lat), 3), "max": round(max(lat), 3)} if lat else None,
        "speech_end_to_final_s_mean": round(statistics.mean(lat) + args.final_silence_ms / 1000, 3) if lat else None,
        "first_partial_s_mean": round(statistics.mean(first_partial), 3) if first_partial else None,
        "decode_s": {"n": len(partial), "mean": round(statistics.mean(partial), 3), "max": round(max(partial), 3)}
        if partial
        else None,
        "rows": finals,
    }
    if mt is not None and finals:
        out["final_tr_latency_s_mean"] = round(statistics.mean(f["final_tr_latency_s"] for f in finals), 3)
        out["mt_s_mean"] = round(statistics.mean(f["mt_s"] for f in finals), 3)
    return out


def main() -> None:
    p = argparse.ArgumentParser(prog="core.tools.bench_asr")
    p.add_argument("--engine", default="mlx_whisper", choices=sorted(registry.STREAMING_ASR))
    p.add_argument("--model", default="large-v3-turbo")
    p.add_argument("--device", default="cpu")
    p.add_argument("--compute-type", default="int8")
    p.add_argument("--models-dir", default=None, help="default: the app's user models folder")
    p.add_argument("--audio", default=str(FIXTURES / "zh_talk.wav"))
    p.add_argument("--lang", default="zh-TW")
    p.add_argument("--final-silence-ms", type=int, default=500)
    p.add_argument("--mt", default=None, help="e.g. ollama")
    p.add_argument("--mt-model", default=None)
    p.add_argument("--target", default="en")
    p.add_argument("--json", action="store_true", help="print only the JSON result")
    args = p.parse_args()
    if args.models_dir is None:
        from core.engines.asr.faster_whisper import default_models_dir

        args.models_dir = str(default_models_dir())
    result = asyncio.run(run(args))
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return
    for r in result.pop("rows"):
        print(f"  [{r['t_end']:6.2f}s +{r['asr_latency_s']:.2f}s] {r['text']}" + (f"  →  {r['tr']}" if "tr" in r else ""))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
