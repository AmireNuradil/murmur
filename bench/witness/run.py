"""Can a small local model tell a working app from a broken one? Runs the witness on every app, working and broken.

    .venv\\Scripts\\python bench\\witness\\run.py practice            the apps for building the checker
    .venv\\Scripts\\python bench\\witness\\run.py locked              the real test: run it once the checker is finished
    ... run.py practice --only faq,counter --model NAME

Own model server on port 11436 (not Murmur's, not yours), hidden browser, nothing on screen.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]
import requests  # noqa: E402

from apps import LOCKED, LOCKED2, PRACTICE, REHEARSAL, caught_for_the_right_reason  # noqa: E402
from murmur.browser import Browser  # noqa: E402
from murmur.witness import Brain, witness  # noqa: E402
from truth import Site  # noqa: E402

LOCK = "b59bb9222e8c7fd0"          # fingerprint of the locked apps, made before the checker existed
LOCK2 = "59c44be123e893f8"         # of the second set, made before anything was changed because of the first
PORT = 11436


def fingerprint(apps=LOCKED):
    return hashlib.sha256(json.dumps([list(c) for c in apps]).encode()).hexdigest()[:16]


def server(parallel):
    from murmur.config import DATA
    from murmur.runtime import ollama_exe
    from murmur.warmup import server_env
    env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{PORT}", OLLAMA_MODELS=os.path.join(DATA, "ollama-models"), OLLAMA_NUM_PARALLEL=str(parallel),
               OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_FLASH_ATTENTION="1", OLLAMA_KV_CACHE_TYPE="q8_0", OLLAMA_NOPRUNE="1", **server_env())
    p = subprocess.Popen([ollama_exe(), "serve"], creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    for _ in range(100):
        try:
            requests.get(f"http://127.0.0.1:{PORT}/api/version", timeout=1)
            return p
        except requests.RequestException:
            time.sleep(0.2)
    raise SystemExit("the model server did not start")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("which", choices=["practice", "rehearsal", "locked", "locked2"])
    a.add_argument("--only", default="")
    a.add_argument("--model", default="qwen3.5:9b-q4_K_M")
    a.add_argument("--parallel", type=int, default=2)
    a.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "murmur-witness"))
    a = a.parse_args()
    if fingerprint() != LOCK or fingerprint(LOCKED2) != LOCK2:
        raise SystemExit("the locked apps were changed: the test would prove nothing")
    cases = [c for c in {"practice": PRACTICE, "rehearsal": REHEARSAL, "locked": LOCKED, "locked2": LOCKED2}[a.which] if not a.only or c.name in a.only.split(",")]
    jobs = [(c, v) for c in cases for v in "ab"]
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, f"{a.which}.jsonl"), "w").close()
    site, srv, t0, results, tl = Site(), server(a.parallel), time.time(), [], threading.local()
    browsers = []

    def one(job):
        c, v = job
        if not hasattr(tl, "b"):
            tl.b = Browser()
            browsers.append(tl.b)
        m, t = Brain(f"http://127.0.0.1:{PORT}", a.model), time.time()
        try:
            verdict, checks = witness(m, lambda: tl.b.page(f"{site.url}/{c.name}/{v}"), c.request)
        except Exception as e:
            verdict, checks = "unsure", [{"quote": "", "steps": [], "state": "unsure", "saw": repr(e), "should": "", "step": None, "record": None}]
        verdict = {"problem": "broken", "fine": "works", "look": "look"}.get(verdict, "unsure")
        said = [f"{x['quote']}: {x['saw']} | should: {x['should']}" for x in checks if x["state"] in ("problem", "look")]
        r = {"app": c.name, "really": "works" if v == "a" else "broken", "verdict": verdict, "said": said, "broke": c.broke if v == "b" else "",
             "right_reason": v == "b" and any(caught_for_the_right_reason(c, f"{x['saw']} {x['should']}") for x in checks if x["state"] == ("problem" if verdict == "broken" else "look")), "seconds": round(time.time() - t), "calls": m.calls, "wrote": m.wrote, "checks": checks}
        results.append(r)
        with open(os.path.join(a.out, f"{a.which}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        good = r["really"] == verdict
        print(f"{'ok   ' if good else '?    ' if verdict in ('unsure', 'look') else 'WRONG'} {c.name:10} is {r['really']:6} said {verdict:6} {r['seconds']:3}s"
              + (f" | {said[0][:150]}" if said else ""), flush=True)
        return r
    try:
        with cf.ThreadPoolExecutor(a.parallel) as ex:
            list(ex.map(one, jobs))
    finally:
        gpu = ", ".join(f"{x['size_vram'] / x['size']:.0%} on the graphics card" for x in requests.get(f"http://127.0.0.1:{PORT}/api/ps").json()["models"])
        for b in browsers:
            b.close()
        subprocess.run(["taskkill", "/PID", str(srv.pid), "/T", "/F"], capture_output=True)
        with open(os.path.join(a.out, f"{a.which}.json"), "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
    bad, fine = [r for r in results if r["really"] == "broken"], [r for r in results if r["really"] == "works"]
    n = lambda rs, v: sum(r["verdict"] == v for r in rs)
    print(f"\nBroken apps: {n(bad, 'broken')} of {len(bad)} caught ({sum(r['right_reason'] for r in bad)} naming the right problem), "
          f"{n(bad, 'look')} pointed out as \"look at this\", {n(bad, 'works')} wrongly called working, {n(bad, 'unsure')} not sure")
    print(f"Working apps: {n(fine, 'works')} of {len(fine)} confirmed, {n(fine, 'broken')} false alarms, {n(fine, 'look')} \"look at this\", {n(fine, 'unsure')} not sure")
    print(f"{sum(r['calls'] for r in results)} model calls, {sum(r['wrote'] for r in results)} tokens written; {gpu}")
    print(f"{time.time() - t0:.0f}s in all, {sum(r['seconds'] for r in results) / max(1, len(results)):.0f}s per app; details in {a.out}")


if __name__ == "__main__":
    main()
