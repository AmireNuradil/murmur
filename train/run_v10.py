"""v10: the 3B editor (Qwen2.5-3B-Instruct, QLoRA on 8 GB), general data only (no web prompts, no personal
data). -> out/v10-3b -> GGUF f16 -> Ollama q4_K_M (Murmur's store) -> exams vs v3."""
import os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1]
PY = sys.executable
OUT = os.path.join(HERE, "out")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", MURMUR_MICRO="2", OLLAMA_HOST="127.0.0.1:11435", WEB_MAX="0", MURMUR_QUIET=os.environ.get("MURMUR_QUIET", "1.5"))
def run(args, **kw):
    print(">>", " ".join(os.path.basename(a) if os.sep in a else a for a in args), flush=True)
    subprocess.run(args, check=True, env=ENV, cwd=HERE, **kw)
name = "v10-3b"
if not os.path.exists(os.path.join(OUT, name, "model.safetensors.index.json")) and \
        not os.path.exists(os.path.join(OUT, name, "model.safetensors")):
    run([PY, "make_data.py"])                     # general data only (WEB_MAX=0; personal data is never used here)
    run([PY, "final_3b.py", ROOT, "2e-4", "16", "3", os.path.join(OUT, name)])
gguf = os.path.join(OUT, f"murmur-editor-{name}-f16.gguf")
if not os.path.exists(gguf):
    run([PY, os.path.join("llama.cpp", "convert_hf_to_gguf.py"), os.path.join(OUT, name), "--outtype", "f16",
         "--outfile", gguf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
template = open(os.path.join(HERE, "Modelfile.v2"), encoding="utf-8").read()
mf = os.path.join(HERE, f"Modelfile.{name}")
open(mf, "w", encoding="utf-8").write(template.replace("./out/murmur-editor-v2-q8_0.gguf", "./out/" + os.path.basename(gguf)))
run(["ollama", "create", f"murmur-editor-{name}", "-q", "q4_K_M", "-f", mf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
murmur_py = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
with open(os.path.join(HERE, "exam_v10.log"), "w", encoding="utf-8") as f:
    run([murmur_py, "evaluate.py", ROOT, "murmur-editor-v3-15b", f"murmur-editor-{name}"], stdout=f, stderr=subprocess.STDOUT)
with open(os.path.join(HERE, "keep_v10.log"), "w", encoding="utf-8") as f:
    run([murmur_py, "keep_test.py", ROOT, "murmur-editor-v3-15b", f"murmur-editor-{name}"], stdout=f, stderr=subprocess.STDOUT)
print("V10 DONE", flush=True)
