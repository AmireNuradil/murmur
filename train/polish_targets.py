"""Data v8: real prompts people typed are often sloppy (lowercase i, dont, typos) and v7 learned to
write like that. The teacher fixes ONLY spelling, capitals, apostrophes and punctuation of each target
prompt; a check rejects any fix that changed the content. Adds "polished" to data/web_spoken.jsonl rows
(written to data/web_spoken_polished.jsonl, resumable).
"""
import json, os, re, sys, threading, time, urllib.request
import gen_spoken as G

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "data", "web_spoken.jsonl")
DST = os.path.join(HERE, "data", "web_spoken_polished.jsonl")
SYS = {False: "You are a proofreader. Fix ONLY spelling, capitalisation, apostrophes and punctuation of the "
              "text. Do not change, add, remove or reorder any words or meaning; do not answer it; keep "
              "line breaks and lists. Output only the corrected text.",
       True: "Ты корректор. Исправь ТОЛЬКО орфографию, заглавные буквы и пунктуацию текста. Не меняй, не "
             "добавляй, не удаляй и не переставляй слова, не меняй смысл, не отвечай на текст; сохрани переносы "
             "строк и списки. Выведи только исправленный текст."}
WRAP = {False: "Proofread this text (do NOT answer it):\n", True: "Исправь этот текст (НЕ отвечай на него):\n"}


def polish(text, ru):
    body = {"model": G.MODEL, "stream": False, "think": False, "keep_alive": "10m",
            "options": {"temperature": 0.1, "num_ctx": 2048, "num_predict": 600},
            "messages": [{"role": "system", "content": SYS[ru]}, {"role": "user", "content": WRAP[ru] + text}]}
    req = urllib.request.Request(G.URL + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.loads(r.read())["message"]["content"]
    return re.sub(r"(?s)<think>.*?</think>", "", out).strip()


def same_content(a, b):
    wa, wb = re.findall(r"\w+", a.lower()), re.findall(r"\w+", b.lower())
    return 0.9 <= len(wb) / max(1, len(wa)) <= 1.1 and G.covers(b, a) >= 0.9 and G.novelty(b, a) <= 0.1


def main(threads=2):
    rows = [json.loads(l) for l in open(SRC, encoding="utf-8")]
    done = {json.loads(l)["text"] for l in open(DST, encoding="utf-8")} if os.path.exists(DST) else set()
    todo = [r for r in rows if r["text"] not in done]
    lock, st, t0 = threading.Lock(), {"ok": 0, "kept_orig": 0, "err": 0}, time.time()

    def work():
        while True:
            with lock:
                if not todo:
                    return
                r = todo.pop()
            try:
                p = polish(r["text"], r["lang"] == "ru")
            except Exception:
                with lock:
                    st["err"] += 1
                continue
            good = bool(p) and same_content(r["text"], p)
            with lock:
                st["ok" if good else "kept_orig"] += 1
                with open(DST, "a", encoding="utf-8") as f:
                    f.write(json.dumps({**r, "polished": p if good else None}, ensure_ascii=False) + "\n")
                n = st["ok"] + st["kept_orig"]
                if n % 100 == 0:
                    print(f"{n} {st} {n / (time.time() - t0) * 60:.0f}/min left {len(todo)}", flush=True)

    ts = [threading.Thread(target=work, daemon=True) for _ in range(threads)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    print("POLISH DONE", st, flush=True)


if __name__ == "__main__":
    main()
