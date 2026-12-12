"""Data v4 (more Russian): the full teacher -> student experiment, resumable (finished steps are skipped).

1. teacher: 1.5B on data v4 (proven recipe lr 2e-4, r32, 4 epochs)        -> out/v4-15b
2. teacher's word probabilities on all training rows                      -> out/teacher_topk.pt
3. students (0.5B, lr 2e-4, r32, 3 epochs = the sweep's winner), seeds 0 and 1:
     normal (alpha 1.0)  vs  taught by the teacher (alpha 0.5)            -> out/s05-{normal,taught}-s{seed}
4. GGUF q8_0 -> Ollama -> exam on new sentences + the user's real dictations + meaning kept

Usage: .venv/Scripts/python.exe run_distill.py <murmur_root>
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1]
PY = sys.executable
OUT = os.path.join(HERE, "out")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", MURMUR_MICRO="2", OLLAMA_HOST="127.0.0.1:11435", DISTILL_TOPK=os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "teacher_topk_v4.pt"))  # models go to Murmur's own store
VOCAB_SRC = os.path.join(HERE, "base", "Qwen2.5-0.5B-Instruct")   # Qwen2.5 uses one tokenizer for all sizes


def run(args, **kw):
    print(">>", " ".join(os.path.basename(a) if os.sep in a else a for a in args), flush=True)
    subprocess.run(args, check=True, env=ENV, cwd=HERE, **kw)


def done(d):
    return os.path.exists(os.path.join(OUT, d, "model.safetensors"))


teacher = os.path.join(OUT, "v4-15b")
if not done("v4-15b"):
    run([PY, "final.py", ROOT, "2e-4", "32", "4", teacher])
if not os.path.exists(os.path.join(OUT, "teacher_topk_v4.pt")):
    run([PY, "distill.py", ROOT, "teacher", teacher])

students = []
for seed in (0, 1):
    for kind, alpha in (("normal", "1.0"), ("taught", "0.5")) if seed == 0 else (("taught", "0.5"), ("normal", "1.0")):
        name = f"s05v4-{kind}-s{seed}"
        students.append(name)
        if not done(name):
            run([PY, "distill.py", ROOT, "student", "2e-4", "32", "3", str(seed), alpha, os.path.join(OUT, name)])

# ---- to Ollama
template = open(os.path.join(HERE, "Modelfile.v2"), encoding="utf-8").read()
models = []
for name in ["v4-15b"] + students:
    gguf = os.path.join(OUT, f"murmur-editor-{name}-q8_0.gguf")
    if not os.path.exists(gguf):
        for f in ("vocab.json", "merges.txt"):
            shutil.copy(os.path.join(VOCAB_SRC, f), os.path.join(OUT, name, f))
        run([PY, os.path.join("llama.cpp", "convert_hf_to_gguf.py"), os.path.join(OUT, name),
             "--outtype", "q8_0", "--outfile", gguf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mf = os.path.join(HERE, f"Modelfile.{name}")
    with open(mf, "w", encoding="utf-8") as f:
        f.write(template.replace("./out/murmur-editor-v2-q8_0.gguf", "./out/" + os.path.basename(gguf)))
    run(["ollama", "create", f"murmur-editor-{name}", "-f", mf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    models.append(f"murmur-editor-{name}")

# ---- exams (none of these sentences was ever used for training or for any choice)
murmur_py = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
with open(os.path.join(HERE, "exam_v4.log"), "w", encoding="utf-8") as f:
    run([murmur_py, "evaluate.py", ROOT, "murmur-editor-v3-15b"] + models, stdout=f, stderr=subprocess.STDOUT)
with open(os.path.join(HERE, "keep_v4.log"), "w", encoding="utf-8") as f:
    run([murmur_py, "keep_test.py", ROOT, "murmur-editor-v3-15b"] + models, stdout=f, stderr=subprocess.STDOUT)
print("V4 EXPERIMENT DONE", flush=True)
