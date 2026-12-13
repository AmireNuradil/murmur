# Prompt mode: how Murmur turns speech into a prompt

An AI reads a prompt best when it knows **what to do** first, then **the situation**, then **the exact
requirements**, with nothing in between that it has to guess about. Spoken prompts are the opposite:
the ask often comes last, ideas repeat, and half of it is thinking out loud. Prompt mode fixes the order
and the noise, and changes nothing else.

1. **Keep everything that matters**: every request, fact, number, name, constraint, question, preference and
   doubt the speaker said. Never add a new one. Never answer the prompt.
2. **Drop the noise**: fillers (like, um, basically, literally), repeats, false starts, the wrong half of a
   self-correction, and talk to oneself ("I think you understand", "you know what I mean", "I don't know how
   to explain"), greetings and nicknames ("hi", "bro"), swearing used as filler.
3. **Main ask first**, even if it was said last.
4. **Then the context** (why, what was tried, the situation) in short sentences.
5. **Three or more separate requirements become a `- ` list**; fewer stay plain sentences.
6. **Questions stay questions**; uncertainty the speaker voiced stays ("I'm not sure if Linux would help").
7. **Speaker's voice**: first person, talking to the AI, imperative where they asked for something.
8. **Same language** as spoken; English technical terms stay English.
9. **A short remark stays a short remark** ("you can start" → "You can start.").

Training examples: `seeds_prompt.py`. Exam (never trained on): `prompt_exam.py`.
