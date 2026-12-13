"""Data v7: a strong teacher (the user's qwen3.5:9b on their own Ollama) turns each real written
prompt (data/web_prompts.jsonl) into the way a person would SAY it while dictating: rambling,
out of order, repeated, self-corrected, with fillers - but with every fact of the prompt in it.
The student then learns spoken ramble -> the full written prompt.

Resumable: appends to data/web_spoken.jsonl and skips prompts already done.
Run:  python gen_spoken.py [limit] [threads]
"""
import json
import os
import random
import re
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "data", "web_prompts.jsonl")
DST = os.path.join(HERE, "data", "web_spoken.jsonl")
URL = os.environ.get("TEACHER_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("TEACHER_MODEL", "qwen3.5:9b-q4_K_M")

STYLE_EN = [
    "Mention the details and conditions first, and say the actual request only at the end.",
    "Say the request first, then remember extra details halfway and add them later.",
    "Repeat one or two phrases, and correct yourself once (\"no wait, I mean ...\").",
    "Talk casually, with fillers like um, like, you know, I mean, basically, so yeah.",
    "Start a sentence, stop, and restart it differently once or twice.",
    "Use run-on sentences joined with and, so, but, with almost no pauses.",
]
STYLE_RU = [
    "Сначала назови детали и условия, а саму просьбу скажи только в конце.",
    "Скажи просьбу сначала, а детали вспоминай по ходу и добавляй потом.",
    "Повтори одну-две фразы и один раз поправь себя («нет, стоп, я имею в виду ...»).",
    "Говори разговорно, со словами-паразитами: ну, вот, типа, короче, как бы, в общем, слушай.",
    "Начни фразу, оборви и начни заново по-другому, один-два раза.",
    "Говори длинными фразами через «и», «так что», «но», почти без пауз.",
]

SYS_EN = ("You turn a written message to an AI assistant into a realistic transcript of a person SAYING "
          "the same thing out loud into a dictation app. Rules: keep EVERY fact, name, number, constraint "
          "and question of the original - nothing may be lost; add NO new information at all: no reasons, no backstory, no context, no examples that are not in the original - only filler words, repetitions, self-corrections and a different order; same language; "
          "it is speech: fillers (um, like, so, I mean), repeats, self-corrections, details in a different order. "
          "Never answer the message. Output only the spoken version.")
SYS_RU = ("Ты превращаешь письменное сообщение для ИИ-ассистента в реалистичную расшифровку того, как человек "
          "ГОВОРИТ то же самое вслух в программу диктовки. Правила: сохрани КАЖДЫЙ факт, имя, число, условие и "
          "вопрос оригинала - ничего не должно потеряться; НЕ добавляй никакой новой информации: ни причин, ни предыстории, ни контекста, ни примеров, которых нет в оригинале - только слова-паразиты, повторы, самоисправления и другой порядок; тот же язык (русский); "
          "это речь: слова-паразиты (ну, вот, типа, короче), повторы, самоисправления, другой порядок деталей. "
          "Никогда не отвечай на сообщение. Выведи только устную версию.")

FILLER = set("like actually literally basically just really kind sort mean know gonna wanna okay yeah well so um uh "
             "this that what there wait sorry think guess want would could please tell thing stuff right "
             "это вот типа короче ну как бы просто значит слушай вообще общем говоря скажи пожалуйста нужно "
             "стоп имею виду хочу надо можешь "
             "about with have from your them then also some more very that's what's it's i'm don't does make sure "
             "here these those they their there's when which where will just even give list need okay maybe "
             "really thing something anything other again first only want wanted asking question "
             "есть было быть этот эта эти того тоже также ещё если когда какой какая какие который которые "
             "нужно надо можно мне меня тебя тебе тоже чтобы потом сначала только вообще именно самый".split())


def content(t):
    return [w[:5] for w in re.findall(r"\w+", t.lower()) if len(w) > 3 and w not in FILLER and not w.isdigit()]


def covers(spoken, clean):
    """Share of the written prompt's content words that the spoken version still has."""
    s, c = set(content(spoken)), content(clean)
    return 1.0 if not c else sum(w in s for w in c) / len(c)


def novelty(spoken, clean):
    """Share of the spoken version's content words that are NOT in the written prompt (invented content)."""
    c, s = set(content(clean)), content(spoken)
    return 0.0 if not s else sum(w not in c for w in s) / len(s)


SHOTS_EN = [
    ("Write a cover letter for a junior data analyst position at a bank. Mention that I know SQL and Python and keep it under 300 words.",
     "um okay so write me a cover letter, it's for a junior data analyst position, at a bank, and uh mention that I know SQL and Python, SQL and Python yeah, and keep it, keep it under three hundred words"),
    ("Why does my sourdough bread come out flat? I let it rise overnight in the fridge.",
     "so I let it rise overnight in the fridge right and like my sourdough bread comes out flat, why does it come out flat"),
    ("Explain the difference between TCP and UDP, with an example of when to use each.",
     "can you explain the difference between TCP and UDP, no wait, and give an example of when to use each one, like when you'd use TCP and when UDP"),
]
SHOTS_RU = [
    ("Составь план тренировок на неделю для новичка: три дня в зале, по 45 минут, без тяжёлых весов.",
     "слушай, составь план тренировок на неделю, для новичка, ну вот, три дня в зале, по сорок пять минут, и это, без тяжёлых весов, без тяжёлых"),
    ("Почему кот постоянно мяукает ночью? Ему 2 года, он кастрирован.",
     "короче кот постоянно мяукает ночью, ему два года, он кастрирован, ну и почему он мяукает ночью-то"),
    ("Переведи на английский фразу «встреча переносится на пятницу» в деловом стиле.",
     "переведи на английский, нет, стоп, в деловом стиле переведи фразу встреча переносится на пятницу"),
]


WRAP = {False: "Say this message out loud (do NOT answer it, do NOT add anything):\n",
        True: "Произнеси это сообщение вслух (НЕ отвечай на него, НИЧЕГО не добавляй):\n"}


def ask(clean, ru):
    msgs = [{"role": "system", "content": SYS_RU if ru else SYS_EN}]
    for w, sp in random.sample(SHOTS_RU if ru else SHOTS_EN, 3):
        msgs += [{"role": "user", "content": WRAP[ru] + w}, {"role": "assistant", "content": sp}]
    msgs.append({"role": "user", "content": WRAP[ru] + clean})
    body = {"model": MODEL, "stream": False, "think": False, "keep_alive": "10m",
            "options": {"temperature": 0.7, "num_ctx": 2048, "num_predict": 400}, "messages": msgs}
    req = urllib.request.Request(URL + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.loads(r.read())["message"]["content"]
    out = re.sub(r"(?s)<think>.*?</think>", "", out).strip().strip('"«»“”')
    return out


def ok(spoken, clean, ru):
    if not spoken or "\n\n" in spoken.strip():
        return False
    n, m = len(re.findall(r"\w+", clean)), len(re.findall(r"\w+", spoken))
    if not (n * 1.05 <= m <= n * 3 + 25):
        return False
    letters = re.findall(r"[^\W\d_]", spoken)
    cyr = sum("Ѐ" <= c <= "ӿ" for c in letters) / max(1, len(letters))
    if (ru and cyr < 0.75) or (not ru and cyr > 0.02):
        return False
    return covers(spoken, clean) >= 0.85 and novelty(spoken, clean) <= 0.3


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10 ** 9
    threads = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    rows = [json.loads(l) for l in open(SRC, encoding="utf-8")][:limit]
    done = set()
    if os.path.exists(DST):
        done = {json.loads(l)["text"] for l in open(DST, encoding="utf-8")}
    todo = [r for r in rows if r["text"] not in done]
    lock, stats, t0 = threading.Lock(), {"ok": 0, "bad": 0, "err": 0}, time.time()

    def worker():
        while True:
            with lock:
                if not todo:
                    return
                r = todo.pop()
            ru = r["lang"] == "ru"
            spoken = None
            try:
                for _ in range(2):
                    s = ask(r["text"], ru)
                    if ok(s, r["text"], ru):
                        spoken = s
                        break
            except Exception:
                with lock:
                    stats["err"] += 1
                time.sleep(5)
                continue
            with lock:
                if spoken:
                    stats["ok"] += 1
                    with open(DST, "a", encoding="utf-8") as f:
                        f.write(json.dumps({**r, "spoken": spoken}, ensure_ascii=False) + "\n")
                else:
                    stats["bad"] += 1
                n = stats["ok"] + stats["bad"]
                if n % 25 == 0:
                    rate = n / (time.time() - t0)
                    print(f"{n} done ({stats}) {rate * 60:.0f}/min, left {len(todo)}", flush=True)

    ts = [threading.Thread(target=worker, daemon=True) for _ in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print("SPOKEN DONE", stats, flush=True)


if __name__ == "__main__":
    main()
