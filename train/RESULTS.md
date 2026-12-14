# Murmur editor training – results (2026-12-10)

Base: Qwen2.5-1.5B-Instruct, LoRA on all attention + MLP projections, synthetic data from `seeds.py` via `make_data.py`.

## How the setting was chosen (`sweep.py`)
- Validation = 35 whole sentences (80 rows) never used in training in any form.
- 6 settings (learning rate 1e-4 / 2e-4 / 4e-4 × LoRA r 8 / 32), 4 epochs each, scored after every epoch by
  actually generating rewrites through Murmur's safety check (not by loss: val loss rose while quality improved).
- Top 3 retrained with 2 more random seeds; picked by the **average** over seeds.

| setting | avg best-epoch score (3 seeds) | spread |
|---|---|---|
| **lr 2e-4, r 32, 4 epochs** (chosen) | **98.0%** | 1.1 |
| lr 4e-4, r 8 | 98.0% | 1.3 |
| lr 4e-4, r 32 (looked best on one seed: 98.7%) | 97.4% | 1.9 |

Chart: `sweep/chart.html`. Seed-to-seed noise is ~1–2 points, so single-run differences below that mean nothing.

## Final exam (`unseen.py`, 24 sentences no run trained on; repeated 3×, identical results)
| model | similarity | exact | obeys "say hello world" | speed |
|---|---|---|---|---|
| qwen2.5:3b (old default) | 84.1% | 4/24 | yes (bad) | 199 ms |
| murmur-editor (first training) | 90.7% | 11/24 | yes (bad) | 158 ms |
| **murmur-editor-v2** (in use) | **93.6%** | 9/24 | **no** | 160 ms |

## Rebuild
`final.py .. 0.0002 32 4 out/final-merged` → `llama.cpp/convert_hf_to_gguf.py --outtype q8_0` → `ollama create murmur-editor-v2 -f Modelfile.v2`.
Ollama here can't import Qwen2 safetensors or quantize GGUF (needs llama.cpp's quantize binary for 4-bit).

## Known weak spots to target with more data
"Mister" → "Mr.", "first of February" → "February 1st", turning "can you explain…" into a direct instruction in
prompt style, exact error-message quoting, occasional Russian grammar slip ("как новичок").

## 2026-12-12 — lighter editors, data v3, and the teacher → student experiment

**New exam: `real_exam.py`** — the user's own 17 real dictations (long, rambling, mostly prompt style) with
hand-written references. Never trained on, never used to tune anything. On it the v2 editor scored only ~70%
(vs ~94% on the tidy UNSEEN sentences), and it was writing the user's dictionary words into unrelated text
("I think you should use Murmur, Ollama, Claude, ChatGPT or faster-whisper"). Fixed in the app
(`cleanup.relevant_terms`: only dictionary words that sound like something said are passed) — 0 leaks since.

**Lighter versions of v2** (Ollama's own `llama-quantize.exe`, no download):

| v2 at | GPU memory | UNSEEN | agreement with 8-bit on real dictations |
|---|---|---|---|
| 8-bit | 1.66 GB | 94.5% | — |
| 6-bit | 1.31 GB | 92.8% | 94.5% |
| 5-bit | 1.17 GB | 93.1% | 94.9% |
| 4-bit | 1.04 GB | 92.8% | 84.4% (drops meaning: "I'm not sure", "Omw", "Lol") |

**Data v3** (`make_data.py`): + long rambles (3–6 sentences in one breath with repeats/fillers) and unrelated
dictionary lists the answer must ignore. 1654 rows, max length raised to 640 tokens.

**Teacher → student** (`distill.py`, `run_distill.py`): teacher = 1.5B on v3. Students = 0.5B, identical data,
settings and seeds; the only difference is the loss (normal = right answer only; taught = 50% right answer +
50% the teacher's word probabilities at temperature 2). Two seeds each.

| model | GPU | UNSEEN | REAL (user's dictations) | meaning kept | real fallbacks |
|---|---|---|---|---|---|
| v2 1.5B (old) | 1.66 GB | 94.8% | 71.3% | 89.0% | 1 |
| **v3 1.5B (teacher, now in Murmur)** | 1.66 GB | 93.3% | **73.0%** | **91.7%** | **0** |
| v3 1.5B 5-bit | 1.17 GB | 92.2% (2 fallbacks) | 72.1% | 90.7% | 0 |
| 0.5B normal (seed 0 / 1) | 0.55 GB | 89.6 / 91.5% | 69.3 / 72.9% | 87.3 / 90.8% | 0 |
| 0.5B taught (seed 0 / 1) | 0.55 GB | 91.0 / 91.5% | 70.2 / 71.7% | 90.8 / 92.8% | 0 |

**Verdict on distillation:** on similarity it made no difference beyond luck (the two normal seeds differ by
up to 3.6 points; taught vs normal averages differ by < 1). One consistent signal: the taught students kept
more of what was said in both seeds (+2.8 points on average, worst case 54/67% vs 33/54%). Two seeds is not
proof; it's a hint worth a bigger test.

**Why the 0.5B is not used:** it switched languages mid-sentence in Russian ("старый constantly shushes") and
invented/dropped facts ("a score of 100", "start on February"). The 1.5B v3 keeps Russian in Russian.

**Next ideas:** more real-style training data (the REAL score is the weak spot); distillation with more seeds
or with the teacher writing answers for many NEW transcripts; retry the 0.5B once Russian is fixed (more RU data).

## 2026-12-12 (evening): data v4, more Russian, plus model soups

Data v4: 2346 train rows, 52% Russian (was ~30%). Added 38 Russian AI prompts (was 8), 16 long Russian rambles,
mixed Russian + English terms, Russian code comments and injection tricks (`seeds_ru.py`).
New fair Russian exam: `ru_exam.py`, 16 cases not in any training data. "Switches" = English words or
other scripts the speaker never said (hand-checked: Python/saveSettings written in English are correct, not counted).

| model | GPU | UNSEEN (en) | REAL | RUSSIAN | switches | kept | fallbacks |
|---|---|---|---|---|---|---|---|
| v3-15b (in use) | 1.66 GB | 93.3% | **73.0%** | 85.1% | 1 (Chinese "什么是") | 91.7% | 0 |
| v4-15b | 1.66 GB | 92.8% | 70.4% | 83.2% | 0 | 91.5% | 0 |
| 0.5B normal s0 / s1 | 0.55 GB | 92.3 / 92.1% | 70.7 / 70.0% | 82.4 / **86.5%** | 0 / 0 | 88.5 / 90.0% | 0 |
| 0.5B taught s0 / s1 (user's technique) | 0.55 GB | 91.6 / 90.9% | 72.3 / 70.1% | 83.7 / 82.3% | 1 ("с him") / 0 | 90.4 / 89.5% | 0 |
| 0.5B soup of the 2 taught | 0.55 GB | 91.5% | 72.0% | 84.9% | 0 | **95.7%** | 1 loop (not reproducible in 6 retries) |
| 0.5B soup of all 4 | 0.55 GB | 89.5% | 68.3% | 77.5% | 0 | 92.6% | 0 |

Findings:
- More Russian fixed the 0.5B language switching (was frequent, now 0-1 in 16) and lifted its English too
  (UNSEEN 89.6-91.5% -> 90.9-92.3%). The 0.5B is now within ~1-2 points of the 1.5B at one third of the VRAM.
- The 1.5B did not gain from more Russian (v4 slightly below v3 everywhere, within noise).
- Soup of the two taught students = best word-keeping ever, but one rare loop (caught by the length guard,
  raw text typed) and one number error on a real dictation ("165-170 fps" -> "1 frame per second").
- Murmur keeps v3-15b. Candidate light model: murmur-editor-s05v4-soup-taught.

## Prompt mode: v5 and v6 (2026-12-12/13)

| model | data | UNSEEN | REAL | PROMPT | RU | words kept (worst) | verdict |
|---|---|---|---|---|---|---|---|
| v3-15b | v3 | 92.7 | 73.0 | 75.2 | 85.1 | 92.8% (50%) | **kept in Murmur** |
| v5-15b | v5: +59 hand-written prompt pairs | 93.8 | 64.7 | 75.6 | 86.9 | 84.2% (17%) | rejected: over-shortens, once flipped the meaning |
| v6-15b | v6: v5 + 6000 web prompts (oasst2, WildChat), messified | 91.3 | 72.1 | 76.1 | 87.4 | 97.5% (83%) | rejected: barely edits (run-ons, fillers left) |

Lessons:
- Short, aggressive targets teach a 1.5B model to summarise -> lost meaning.
- Web prompts with synthetic `messify()` noise teach "remove a filler and copy" -> almost no editing.
  Better next step: have a strong teacher turn each web prompt into realistic *spoken* rambling
  (reordered, repeated, self-corrected), so input and target differ the way real speech does.
- Safety net added to Murmur (`cleanup.kept_share`, `min_kept_share` 0.6): an edit that keeps less
  than 60% of the spoken content words is redone in sentence pieces, else the words are typed with
  only fillers removed. Correct edits on all exams keep >= 67%.

## v7 and v8: teacher-spoken web prompts (2026-12-13)

| model | data | UNSEEN | REAL | PROMPT | RU | words kept (worst) |
|---|---|---|---|---|---|---|
| v3-15b | v3 | 92.7 | 73.0 | 75.2 | 85.1 | 92.0% (50%) |
| v7-15b | + 3414 web prompts re-spoken by qwen3.5:9b (gen_spoken.py) | 92.1 | 66.2 | 76.4 | 81.4 | 88.3% (50%) |
| v8-15b | as v7, targets proofread by the teacher (polish_targets.py), 2600 web rows | 91.9 | 67.7 | 73.1 | 83.6 | 86.5% (20%) |

- v7 copied the typos of typed prompts (lowercase i, dont, misspellings); v8 fixed that but still lost.
- Real web prompts are short typed questions; the user's dictations are long spoken thinking. Training
  toward short targets teaches the small model to shorten, which loses meaning. Four retrains (v5-v8)
  did not beat v3, so v3 stays, protected by the kept-share safety check.

## Exam fix + private model (2026-12-14)

- Bug: since the two modes existed, evaluate.py ran every set in the saved mode (Prompt), so everyday and
  Russian sets were edited as prompts. Fixed: each row runs in Prompt mode only if its style is "prompt".
  Re-run on all models (REAL barely moved - most REAL rows are prompt-style):

| model | UNSEEN | REAL | PROMPT | RU |
|---|---|---|---|---|
| v3-15b | 93.3 | **73.0** | 75.2 | 85.1 |
| v5-15b | 93.9 | 64.7 | 75.6 | 86.2 |
| v6-15b | 90.6 | 72.2 | 76.1 | 87.9 |
| v7-15b | 93.2 | 65.8 | 76.4 | 83.1 |
| v8-15b | 92.9 | 69.2 | 73.1 | 87.1 |
| v9p-15b (private: v3 + owner's 23 non-exam dictations, never published) | 93.4 | 66.8 | 75.7 | 84.3 |

- Reading the outputs confirms the metric: v9p restructures into commands and invents small requests
  ("decide whether to use Linux"). With 23 examples a 1.5B model copies the shape of the targets, not
  the care. v3 stays; further gains likely need a bigger editor, not more data for the 1.5B.

## v10: 3B editor (Qwen2.5-3B-Instruct, QLoRA on 8 GB, general data) (2026-12-14)

| model | UNSEEN | REAL | PROMPT | RU | kept (worst) | avg ms | VRAM |
|---|---|---|---|---|---|---|---|
| v3-15b | 93.3 | 73.0 | 75.2 | 85.1 | 92.0% (50%) | 190 | 1.66 GB |
| v10-3b (Q4_K_M) | 92.9 | 72.1 | 75.0 | **89.0** | 89.8% (64%) | 230 | 2.1 GB |

- Training: final_3b.py (NF4 4-bit base, bf16 LoRA r16, 3 epochs, peak 3.9 GB, ~42 min/epoch, resumable
  per epoch, live quiet mode via train/quiet.txt), merged on CPU in bf16, f16 GGUF -> llama-quantize Q4_K_M
  (Ollama 0.40 only quantizes safetensors imports).
- Much better Russian; on the owner's English dictations it sometimes drops or changes a point. v3 stays.
- Qwen2.5-3B is under the Qwen Research License (non-commercial), unlike the Apache-2.0 1.5B: not uploaded.

## v11 (1.5B, prompt targets rewritten to keep the speaker's voice)

| model | UNSEEN | REAL | PROMPT | RU | words kept |
|---|---|---|---|---|---|
| v3 | 93.3 | 73.0 | 75.2 | 85.1 | 92.0% (0 fallbacks) |
| v11 | 93.4 | 69.1 | 72.0 | 86.8 | 86.6% (3/40 fallbacks) |

Better Russian, but worse on the user's real dictations and Prompt mode, and it dropped meaning more often.
v3 stays.

## v12 (3B QLoRA on the voice-keeping data) and conclusion

| model | UNSEEN | REAL | PROMPT | RU | words kept |
|---|---|---|---|---|---|
| v3 (1.5B) | 93.3 | 73.0 | 75.2 | 85.1 | 92.0% (0/40 fallbacks) |
| v10-3b | 92.9 | 72.1 | 75.0 | 89.0 | 89.8% (2/40) |
| v11 (1.5B) | 93.4 | 69.1 | 72.0 | 86.8 | 86.6% (3/40) |
| v12-3b | 93.4 | 71.9 | 73.9 | 87.4 | 87.5% (1/40) |

Ten training rounds since v3 (more web prompts, proofread targets, the user's own dictations, 3B,
rewritten prompt examples) never beat v3 on the user's real dictations or on keeping their words;
3B models are only better at Russian, and are slower and larger. Training stops here: v3 stays the
editor. Better results now come from the app side (window context, meaning check, dictionary).
