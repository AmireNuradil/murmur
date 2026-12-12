"""Data v3 (long rambles + unrelated dictionary words): find the 0.5B's best learning rate on the
validation sentences, then train both final models (1.5B with the proven recipe, 0.5B with its winner).
Each training runs in its own process (all GPU memory returned afterwards).

Usage: .venv/Scripts/python.exe train_v3.py <murmur_root>
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1]
PY = sys.executable
B05 = os.path.join(HERE, "base", "Qwen2.5-0.5B-Instruct")
RESULTS = os.path.join(HERE, "sweep", "results.jsonl")


def run(args, base=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", MURMUR_MICRO="2")
    if base:
        env["MURMUR_BASE"] = base
    print(">>", " ".join(args[1:]), "| base", os.path.basename(base or "Qwen2.5-1.5B-Instruct"), flush=True)
    subprocess.run(args, check=True, env=env)


done = {json.loads(l)["run"] for l in open(RESULTS, encoding="utf-8")} if os.path.exists(RESULTS) else set()
for lr in (2e-4, 4e-4, 8e-4):
    name = f"v3_05b_lr{lr:.0e}_r32"
    if name not in done:
        run([PY, os.path.join(HERE, "sweep.py"), ROOT, "--one", name, str(lr), "32", "0"], base=B05)

res = [json.loads(l) for l in open(RESULTS, encoding="utf-8") if json.loads(l)["run"].startswith("v3_05b")]
best = max(res, key=lambda r: (r["score"], -r["val_loss"]))
print(f"0.5B BEST: lr {best['lr']} epoch {best['epoch']} validation score {best['score']}%", flush=True)

if not os.path.exists(os.path.join(HERE, "out", "v3-15b", "model.safetensors")):
    run([PY, os.path.join(HERE, "final.py"), ROOT, "2e-4", "32", "4", os.path.join(HERE, "out", "v3-15b")])
if not os.path.exists(os.path.join(HERE, "out", "v3-05b", "model.safetensors")):
    run([PY, os.path.join(HERE, "final.py"), ROOT, str(best["lr"]), "32", str(best["epoch"]),
         os.path.join(HERE, "out", "v3-05b")], base=B05)
print("TRAIN V3 DONE", flush=True)
