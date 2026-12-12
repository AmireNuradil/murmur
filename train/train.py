"""LoRA fine-tune Qwen2.5-1.5B-Instruct into Murmur's dictation editor, then merge the weights.

Run:  .venv/Scripts/python.exe train.py   ->  out/merged  (safetensors, ready for `ollama create`)
"""
import json
import math
import os
import random
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(HERE, "base", "Qwen2.5-1.5B-Instruct")
OUT = os.path.join(HERE, "out")
EPOCHS, LR, MICRO, ACCUM, MAXLEN = 3, 2e-4, 8, 2, 384
torch.manual_seed(0)
random.seed(0)


def load(name):
    with open(os.path.join(HERE, "data", f"{name}.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f]


def encode(tok, ex):
    """Tokenise with the chat template; loss only on the assistant answer."""
    msgs = ex["messages"]
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
    full = prompt + msgs[-1]["content"] + "<|im_end|>\n"
    p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
    ids = tok(full, add_special_tokens=False)["input_ids"][:MAXLEN]
    labels = [-100] * min(len(p_ids), len(ids)) + ids[len(p_ids):]
    return ids, labels[:len(ids)]


def batches(data, tok, shuffle=True):
    idx = list(range(len(data)))
    if shuffle:
        random.shuffle(idx)
    for i in range(0, len(idx), MICRO):
        enc = [data[j] for j in idx[i:i + MICRO]]
        L = max(len(e[0]) for e in enc)
        ids = torch.full((len(enc), L), tok.pad_token_id)
        lab = torch.full((len(enc), L), -100)
        att = torch.zeros((len(enc), L), dtype=torch.long)
        for k, (a, b) in enumerate(enc):
            ids[k, :len(a)] = torch.tensor(a)
            lab[k, :len(b)] = torch.tensor(b)
            att[k, :len(a)] = 1
        yield ids.cuda(), lab.cuda(), att.cuda()


@torch.no_grad()
def eval_loss(model, data, tok):
    model.eval()
    tot, n = 0.0, 0
    for ids, lab, att in batches(data, tok, shuffle=False):
        tot += model(input_ids=ids, attention_mask=att, labels=lab).loss.item()
        n += 1
    model.train()
    return tot / max(n, 1)


def main():
    tok = AutoTokenizer.from_pretrained(BASE)
    # use_kernels=False: the hub "kernels" speed-ups need Triton, which doesn't exist on Windows
    model = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.bfloat16, use_kernels=False).cuda()
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    model.print_trainable_parameters()

    train = [encode(tok, e) for e in load("train")]
    evals = [encode(tok, e) for e in load("eval")]
    steps = EPOCHS * math.ceil(len(train) / (MICRO * ACCUM))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=LR, weight_decay=0.0)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / 15) * max(0.05, 0.5 * (1 + math.cos(math.pi * s / steps))))
    print(f"examples {len(train)}  steps {steps}  eval loss before: {eval_loss(model, evals, tok):.3f}", flush=True)

    step, t0 = 0, time.time()
    model.train()
    for ep in range(EPOCHS):
        for i, (ids, lab, att) in enumerate(batches(train, tok)):
            loss = model(input_ids=ids, attention_mask=att, labels=lab).loss / ACCUM
            loss.backward()
            if (i + 1) % ACCUM == 0:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step(); sched.step(); opt.zero_grad()
                step += 1
                if step % 20 == 0:
                    print(f"epoch {ep + 1} step {step}/{steps} loss {loss.item() * ACCUM:.3f} "
                          f"({time.time() - t0:.0f}s)", flush=True)
        print(f"== epoch {ep + 1} eval loss {eval_loss(model, evals, tok):.3f}", flush=True)

    os.makedirs(OUT, exist_ok=True)
    model.save_pretrained(os.path.join(OUT, "lora"))
    merged = model.merge_and_unload()
    merged.save_pretrained(os.path.join(OUT, "merged"), safe_serialization=True)
    tok.save_pretrained(os.path.join(OUT, "merged"))
    print(f"saved merged model to {os.path.join(OUT, 'merged')}  total {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
