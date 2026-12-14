"""PRIVATE editor (trained on the user's own dictations; never upload, never commit): continue v3 with
data/personal_pairs.json + general replay, then GGUF -> Murmur's Ollama -> exams. The REAL exam's 17
dictations were never used for training; keep_test covers all history, so it is inflated for this model."""
import os, shutil, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1]
PY = sys.executable
OUT = os.path.join(HERE, "out")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", MURMUR_MICRO="2", OLLAMA_HOST="127.0.0.1:11435",
           MURMUR_BASE=os.path.join(OUT, "v3-15b"))
VOCAB_SRC = os.path.join(HERE, "base", "Qwen2.5-0.5B-Instruct")
def run(args, **kw):
    print(">>", " ".join(os.path.basename(a) if os.sep in a else a for a in args), flush=True)
    subprocess.run(args, check=True, env=ENV, cwd=HERE, **kw)
name = "v9p-15b"
if not os.path.exists(os.path.join(OUT, name, "model.safetensors")):
    run([PY, "final.py", ROOT, "1e-4", "16", "2", os.path.join(OUT, name)])
gguf = os.path.join(OUT, f"murmur-editor-{name}-PRIVATE-q8_0.gguf")
if not os.path.exists(gguf):
    for f in ("vocab.json", "merges.txt"):
        shutil.copy(os.path.join(VOCAB_SRC, f), os.path.join(OUT, name, f))
    run([PY, os.path.join("llama.cpp", "convert_hf_to_gguf.py"), os.path.join(OUT, name), "--outtype", "q8_0",
         "--outfile", gguf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
template = open(os.path.join(HERE, "Modelfile.v2"), encoding="utf-8").read()
mf = os.path.join(OUT, f"Modelfile.{name}")
open(mf, "w", encoding="utf-8").write(template.replace("./out/murmur-editor-v2-q8_0.gguf", gguf.replace(os.sep, "/")))
run(["ollama", "create", f"murmur-editor-{name}", "-f", mf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
murmur_py = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
with open(os.path.join(HERE, "exam_v9p.log"), "w", encoding="utf-8") as f:
    run([murmur_py, "evaluate.py", ROOT, "murmur-editor-v3-15b", f"murmur-editor-{name}"], stdout=f, stderr=subprocess.STDOUT)
with open(os.path.join(HERE, "keep_v9p.log"), "w", encoding="utf-8") as f:
    run([murmur_py, "keep_test.py", ROOT, "murmur-editor-v3-15b", f"murmur-editor-{name}"], stdout=f, stderr=subprocess.STDOUT)
print("V9P DONE", flush=True)
