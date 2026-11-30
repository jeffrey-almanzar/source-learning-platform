"""Phase 1 memory check (ADR-008): what happens on 16 GB with the Docker stack running when
(a) Qwen3 8B is loaded at num_ctx 8192, (b) Docling parses 20 pages, and (c) both at once,
which the `ml` queue's concurrency of 1 is meant to prevent.

Samples system free memory (`memory_pressure`), swap in use and the parser's RSS every second.
Usage: uv run python memory_check.py OUT.json   (Ollama running, qwen3:8b on disk)
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent / "adapters"))

OLLAMA = "http://localhost:11434"
HERE = Path(__file__).parent
PDF = HERE / "spike-output/subsets/principles-of-marketing.original.speed.pdf"


def sample() -> dict[str, float]:
    pressure = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True).stdout
    swap = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
    free = re.search(r"free percentage: (\d+)%", pressure)
    used = re.search(r"used = ([\d.]+)M", swap)
    return {
        "free_pct": float(free.group(1)) if free else -1.0,
        "swap_used_gb": round(float(used.group(1)) / 1024, 2) if used else -1.0,
    }


class Sampler:
    def __init__(self) -> None:
        self.samples: list[dict[str, float]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.samples.append(sample())
            time.sleep(1)

    def __enter__(self) -> Sampler:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join()

    def summary(self) -> dict[str, float]:
        return {
            "min_free_pct": min(s["free_pct"] for s in self.samples),
            "max_swap_used_gb": max(s["swap_used_gb"] for s in self.samples),
            "samples": len(self.samples),
        }


def load_8b() -> float:
    started = time.perf_counter()
    httpx.post(
        f"{OLLAMA}/api/generate",
        json={
            "model": "qwen3:8b",
            "prompt": "Say OK.",
            "stream": False,
            "think": False,
            "keep_alive": "10m",
            "options": {"num_ctx": 8192, "num_predict": 4},
        },
        timeout=600,
    ).raise_for_status()
    return time.perf_counter() - started


def ollama_size_gb() -> float:
    models = httpx.get(f"{OLLAMA}/api/ps", timeout=10).json().get("models", [])
    return round(sum(m["size"] for m in models) / 1e9, 2)


def unload() -> None:
    for model in ("qwen3:8b",):
        httpx.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)


def parse() -> tuple[float, float]:
    import resource

    from run_docling import convert

    started = time.perf_counter()
    convert(PDF)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024 / 1024
    return time.perf_counter() - started, round(rss, 2)


def main() -> None:
    report: dict[str, object] = {"baseline": sample()}
    unload()

    with Sampler() as s:
        load_s = load_8b()
        size = ollama_size_gb()
        time.sleep(3)
    report["qwen3_8b_loaded"] = {"load_seconds": round(load_s, 1), "ollama_size_gb": size, **s.summary()}
    unload()
    time.sleep(3)

    with Sampler() as s:
        parse()  # first conversion loads the models
        seconds, rss = parse()
    report["docling_20_pages"] = {"seconds": round(seconds, 1), "peak_rss_gb": rss, **s.summary()}

    with Sampler() as s:
        load_8b()
        seconds, rss = parse()
        size = ollama_size_gb()
    report["both_at_once"] = {
        "docling_seconds": round(seconds, 1),
        "ollama_size_gb": size,
        "peak_rss_gb": rss,
        **s.summary(),
    }
    unload()
    report["after"] = sample()
    Path(sys.argv[1]).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
