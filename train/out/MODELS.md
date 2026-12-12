# Every Murmur editor version (kept as files, not in your Ollama list)

Murmur's private Ollama (port 11435, store `murmur/data/ollama-models`) only holds the editors in use.
Everything else is a GGUF file here. Put one back into Murmur's store:

    $env:OLLAMA_HOST="127.0.0.1:11435"; ollama create <name> -f <Modelfile>

(Each Modelfile in `train/` points at its file. To try one in YOUR Ollama instead, run the same without OLLAMA_HOST.)

| file | what it is | GPU | notes |
|---|---|---|---|
| murmur-editor-q8_0.gguf | v1: first training, 1.5B | 1.7 GB | 90.7% on the 24 unseen sentences |
| murmur-editor-v2-q8_0.gguf | v2: sweep winner, 1.5B | 1.7 GB | backup editor (in Murmur's store) |
| murmur-editor-v2-Q6_K / Q5_K_M / Q4_K_M.gguf | v2 squeezed to 6/5/4 bits | 1.3/1.2/1.0 GB | 4-bit drops meaning |
| murmur-editor-v2-f16.gguf | v2 full precision | 3.1 GB | source for re-quantizing |
| murmur-editor-v3-15b-q8_0.gguf | v3: long rambles + ignore unrelated terms, 1.5B | 1.7 GB | **in use** (in Murmur's store) |
| murmur-editor-v3-15b-Q5_K_M.gguf / -f16.gguf | v3 at 5 bits / full precision | 1.2 / 3.1 GB | |
| murmur-editor-s05-{normal,taught}-s{0,1}-q8_0.gguf | 0.5B students (teacher->student experiment) | 0.55 GB | Russian language switching |
| murmur-editor-v4-15b-q8_0.gguf | v4: 1.5B on more Russian data | 1.7 GB | no gain over v3 |
| murmur-editor-s05v4-{normal,taught}-s{0,1}-q8_0.gguf | 0.5B students on data v4 | 0.55 GB | language switching fixed |
| murmur-editor-s05v4-soup-taught-q8_0.gguf | average of the 2 taught v4 students | 0.55 GB | light candidate (in Murmur's store) |
| murmur-editor-s05v4-soup-all-q8_0.gguf | average of all 4 v4 students | 0.55 GB | worse |
| qwen2.5-3b-instruct-q4_K_M.gguf | Murmur's original untrained editor (Qwen2.5 3B) | 2.2 GB | |

Results for all of them: `train/RESULTS.md`.
