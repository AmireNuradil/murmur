"""Model soup: average the weights of students fine-tuned from the same base (Wortsman et al. 2022)."""
import os, shutil, sys
from safetensors.torch import load_file, save_file
out, srcs = sys.argv[1], sys.argv[2:]
shutil.copytree(srcs[0], out, dirs_exist_ok=True)
acc = None
for s in srcs:
    w = load_file(os.path.join(s, "model.safetensors"))
    if acc is None:
        acc = {k: v.float() for k, v in w.items()}
    else:
        for k in acc: acc[k] += w[k].float()
dt = load_file(os.path.join(srcs[0], "model.safetensors"))
save_file({k: (v / len(srcs)).to(dt[k].dtype).contiguous() for k, v in acc.items()}, os.path.join(out, "model.safetensors"), metadata={"format": "pt"})
print("soup of", len(srcs), "->", out)
