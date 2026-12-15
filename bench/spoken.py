"""Spoken end-to-end check: Windows' built-in voices say test phrases -> Murmur's Whisper setup ->
wake word / intent / typed text. Nothing is opened and nothing is played aloud.

    .venv\\Scripts\\python.exe bench\\spoken.py

Each case: (voice culture, what is said, expected): expected is "TYPE" (normal dictation) or the Ask intent
(OPEN / SEARCH / WRITE / REMEMBER / FORGET / ASK).
"""
import os
import subprocess
import sys
import tempfile
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CASES = [
    ("en", "Murmur, open YouTube.", "OPEN"),
    ("en", "Murmur open Telegram", "OPEN"),
    ("en", "Hey Murmur, what was the link I saw this morning?", "ASK"),
    ("en", "Murmur what did Aigerim say about the test", "ASK"),
    ("en", "Murmur, reply that I'll be ten minutes late.", "WRITE"),
    ("en", "Murmur, remember that I call Counter-Strike 2 just CS2.", "REMEMBER"),
    ("en", "Murmur, forget the note about my sister.", "FORGET"),
    ("en", "Murmur, google how to center a div.", "SEARCH"),
    ("en", "Murmur, remind me in ten minutes to call mom.", "REMIND 10m"),
    ("en", "Murmur, set a timer for five minutes.", "REMIND 5m"),
    ("en", "Murmur, when I say study mode, open Notion and YouTube and set a timer for twenty five minutes.", "TEACH 3"),
    ("en", "Murmur, pause the music.", "MEDIA play_pause"),
    ("en", "Murmur, next song.", "MEDIA next"),
    ("en", "Murmur, set the volume to thirty percent.", "MEDIA set_volume"),
    ("en", "Murmur, find my physics homework.", "FIND"),
    ("en", "Murmur, open YouTube and Telegram.", "SEVERAL 2"),
    ("en", "Murmur is a great app and I use it every day.", "TYPE"),
    ("en", "The murmur of the river was really loud last night.", "TYPE"),
    ("en", "So I think we should move the meeting to Friday because the client can't make it on Thursday.", "TYPE"),
    ("ru", "Мурмур, открой ютуб.", "OPEN"),
    ("ru", "Мурмур открой телеграм", "OPEN"),
    ("ru", "Мурмур, во сколько завтра контрольная по физике?", "ASK"),
    ("ru", "Мурмур, ответь, что я не смогу, у меня тренировка.", "WRITE"),
    ("ru", "Мурмур, запомни, что моя сестра Айгерим.", "REMEMBER"),
    ("ru", "Мурмур, загугли погоду в Алматы.", "SEARCH"),
    ("ru", "Мурмур, напомни через двадцать минут выключить духовку.", "REMIND 20m"),
    ("ru", "Мурмур, напомни в семь вечера позвонить Данияру.", "REMIND 19:00"),
    ("ru", "Мурмур, когда я скажу игровой режим, открой Steam и Discord.", "TEACH 2"),
    ("ru", "Мурмур, сделай громче.", "MEDIA volume_up"),
    ("ru", "Мурмур, следующая песня.", "MEDIA next"),
    ("ru", "Мурмур, найди презентацию по истории.", "FIND"),
    ("ru", "Я думаю, что нам нужно перенести встречу на пятницу.", "TYPE"),
]

SPEAK = r"""
param([string]$out, [string]$culture, [string]$text)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | ? { $_.Enabled -and $_.VoiceInfo.Culture.Name -like ($culture + '*') } | Select-Object -First 1
if (-not $v) { exit 3 }
$s.SelectVoice($v.VoiceInfo.Name)
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($out, $fmt)
$s.Speak($text)
$s.Dispose()
"""


def intent(q):
    import datetime
    from murmur import reminders
    from murmur.ask import FORGET, OPEN, REMEMBER, SEARCH, WRITE
    from murmur import actions, skills
    t = skills.parse_teach(q)
    if t:
        steps = skills.plan_steps(t[1])
        return f"TEACH {len([x for x in steps if x['kind'] != 'unknown'])}"
    mc = actions.media_command(q)
    if mc:
        return "MEDIA " + mc[0]
    if actions.FIND.match(q.strip().rstrip(".!?")):
        return "FIND"
    if __import__("re").search(r"(?i)\b(?:and|и)\b", q):
        st = skills.plan_steps(q.strip().rstrip(".!?"))
        if len(st) >= 2 and all(x["kind"] != "unknown" for x in st):
            return f"SEVERAL {len(st)}"
    got = reminders.parse(q)
    if got:
        mins = round((got[0] - datetime.datetime.now()).total_seconds() / 60)
        return f"REMIND {got[0].strftime('%H:%M')}" if mins > 120 else f"REMIND {mins}m"
    for name, rx in (("REMEMBER", REMEMBER), ("FORGET", FORGET), ("OPEN", OPEN), ("SEARCH", SEARCH), ("WRITE", WRITE)):
        if rx.match(q):
            return name
    return "ASK"


def main():
    from murmur.ask import Asker
    from murmur.cleanup import LLM, Cleaner
    from murmur.config import Config
    from murmur.stt import Transcriber
    cfg = Config()
    cfg.update = lambda **kw: cfg.data.update(kw)       # never write the user's config
    cfg.data["llm_enabled"] = False                     # only speech + wake word here
    stt = Transcriber(cfg)
    stt.ensure_loaded()
    cl = Cleaner(cfg, LLM(cfg))
    tmp = tempfile.mkdtemp(prefix="murmur-spoken-")
    ps1 = os.path.join(tmp, "speak.ps1")
    with open(ps1, "w", encoding="utf-8-sig") as f:
        f.write(SPEAK)
    ok = 0
    for i, (culture, said, want) in enumerate(CASES, 1):
        wav = os.path.join(tmp, f"{i:02d}.wav")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1, "-out", wav,
                            "-culture", culture, "-text", said], capture_output=True)
        if r.returncode == 3:
            print(f"{i:02d} SKIP (no {culture} voice installed)")
            continue
        with wave.open(wav) as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
        raw, _ = stt.transcribe(audio, hotwords=cl.hotwords())
        q = Asker.wake(raw)
        got = intent(q) if q else "TYPE"
        ok += got == want
        print(f"{i:02d} {'OK ' if got == want else 'BAD'} {want:12} got {got:12} | heard: {raw}")
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    print(f"\n{ok}/{len(CASES)} correct")
    return ok == len(CASES)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
