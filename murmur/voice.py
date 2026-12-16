"""Voice replies: Murmur reads its answers out loud. The "Speaking" slot, off by default.

Three choices, like the other slots:
- Windows voices (built in, nothing downloaded): the voices Windows already has, Russian and English included.
  One small PowerShell helper stays running (like text recognition) and writes each reply to a WAV file.
- Kokoro (optional download, ~110 MB): a small, natural-sounding model (Apache-2.0) run on the CPU with
  onnxruntime. English only; Russian replies still use the Windows voice. Its pronunciation tool espeak-ng
  (GPL) is downloaded from PyPI when you choose Kokoro, never shipped with Murmur.
- Your own server: any OpenAI-style speech server (/v1/audio/speech), e.g. a bigger voice model on your
  own GPU PC. The reply text goes to that server.

Playback stops the moment you start a new dictation, and replies are trimmed (no links, at most ~700 chars).
"""
import io
import json
import logging
import os
import re
import subprocess
import threading
import time
import wave

import numpy as np

from .config import DATA

log = logging.getLogger(__name__)

WORK = os.path.join(DATA, "voice")
KOKORO_DIR = os.path.join(DATA, "runtime", "kokoro")
ENGINES = ("windows", "kokoro", "server")
SAMPLE = {"en": "Hi, I'm Murmur. This is how I sound.", "ru": "Привет, я Мурмур. Вот так звучит мой голос."}

HELPER = r"""
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
Function Await($t, $type) { $n = $asTask.MakeGenericMethod($type).Invoke($null, @($t)); $n.Wait(-1) | Out-Null; $n.Result }
$one = $null
try {
  $null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
  $null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
  $one = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::new()
} catch {}
$sapi = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @()
if ($one) { foreach ($v in [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices) {
  $voices += @{ id = "onecore:" + $v.DisplayName; name = $v.DisplayName; lang = $v.Language; gender = "$($v.Gender)" } } }
foreach ($v in $sapi.GetInstalledVoices()) { if ($v.Enabled) { $i = $v.VoiceInfo
  $voices += @{ id = "sapi:" + $i.Name; name = $i.Name; lang = $i.Culture.Name; gender = "$($i.Gender)" } } }
[Console]::Out.WriteLine((@{ ready = $true; voices = $voices } | ConvertTo-Json -Compress -Depth 4))
[Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null -or $line -eq 'quit') { break }
  $req = $line | ConvertFrom-Json
  try {
    if ($req.voice.StartsWith('onecore:')) {
      $name = $req.voice.Substring(8)
      $one.Voice = @([Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | ? { $_.DisplayName -eq $name })[0]
      try { $one.Options.SpeakingRate = [double]$req.speed } catch {}
      $s = Await ($one.SynthesizeTextToStreamAsync($req.text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
      $r = [Windows.Storage.Streams.DataReader]::new($s.GetInputStreamAt(0))
      $n = [uint32]$s.Size
      $null = Await ($r.LoadAsync($n)) ([uint32])
      $bytes = New-Object byte[] $n
      $r.ReadBytes($bytes)
      [IO.File]::WriteAllBytes($req.path, $bytes)
      $r.Dispose(); $s.Dispose()
    } else {
      $sapi.SelectVoice($req.voice.Substring(5))
      $sapi.Rate = [Math]::Max(-10, [Math]::Min(10, [int][Math]::Round(([double]$req.speed - 1) * 10)))
      $sapi.SetOutputToWaveFile($req.path)
      $sapi.Speak($req.text)
      $sapi.SetOutputToNull()
    }
    [Console]::Out.WriteLine((@{ ok = $true } | ConvertTo-Json -Compress))
  } catch {
    [Console]::Out.WriteLine((@{ ok = $false; error = "$_" } | ConvertTo-Json -Compress))
  }
  [Console]::Out.Flush()
}
"""


# ---------------------------------------------------------------------- what to say
def language(text):
    cyr = len(re.findall(r"[а-яёА-ЯЁ]", text))
    lat = len(re.findall(r"[a-zA-Z]", text))
    return "ru" if cyr > lat * 0.5 else "en"


def speakable(text, limit=700):
    """Text worth hearing: no links, markup or bullets; whole sentences up to `limit` characters."""
    t = re.sub(r"https?://\S+|www\.\S+", "", text or "")
    t = re.sub(r"[`*_#>|]+", "", t)
    t = re.sub(r"^\s*(?:[•\-–]|\d+[.)])\s*", "", t, flags=re.M)
    t = re.sub(r"([.!?:;,…])\s*\n+\s*", r"\1 ", t.strip())
    t = re.sub(r"\s*\n+\s*", ". ", t)
    t = re.sub(r"\.\s*\.", ".", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" .")
    if len(t) > limit:
        cut = max(t.rfind(". ", 0, limit), t.rfind("! ", 0, limit), t.rfind("? ", 0, limit))
        t = t[:cut + 1] if cut > limit // 3 else t[:limit].rsplit(" ", 1)[0] + "…"
    return t


def read_wav(data):
    """WAV bytes -> (float32 mono samples, rate)."""
    with wave.open(io.BytesIO(data)) as w:
        rate, ch, width, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if width == 2:
        a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif width == 4:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    elif width == 1:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    else:
        raise ValueError(f"unsupported WAV sample width {width}")
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, rate


# ---------------------------------------------------------------------- engines
class WindowsVoices:
    def __init__(self):
        self._proc, self.voices = None, []
        self._lock = threading.Lock()

    def _start(self):
        os.makedirs(WORK, exist_ok=True)
        script = os.path.join(WORK, "voice_helper.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(HELPER)
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", bufsize=1, creationflags=0x08000000)          # CREATE_NO_WINDOW
        hello = json.loads(self._proc.stdout.readline() or "{}")
        v = hello.get("voices") or []
        self.voices = [v] if isinstance(v, dict) else v
        log.info("Voice helper ready (%d Windows voices)", len(self.voices))

    def list(self):
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            return list(self.voices)

    def pick(self, lang, chosen=""):
        vs = self.list()
        if chosen and any(v["id"] == chosen for v in vs):
            return chosen
        mine = [v for v in vs if v["lang"].lower().startswith(lang)]
        mine.sort(key=lambda v: not v["id"].startswith("onecore:"))     # newer voices first
        return mine[0]["id"] if mine else None

    def synth(self, text, voice, speed=1.0):
        path = os.path.join(WORK, f"reply-{threading.get_ident()}.wav")
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            self._proc.stdin.write(json.dumps({"voice": voice, "text": text, "speed": speed, "path": path}) + "\n")
            self._proc.stdin.flush()
            r = json.loads(self._proc.stdout.readline() or "{}")
        try:
            if not r.get("ok"):
                raise RuntimeError(r.get("error") or "Windows couldn't speak that")
            with open(path, "rb") as f:
                return read_wav(f.read())
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def stop(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.stdin.write("quit\n")
                    self._proc.stdin.flush()
                    self._proc.wait(3)
                except Exception:
                    self._proc.kill()
                for f in (self._proc.stdin, self._proc.stdout):
                    try:
                        f.close()
                    except Exception:
                        pass
            self._proc = None


class ServerVoice:
    """Any OpenAI-style speech server: POST {base}/v1/audio/speech -> WAV."""
    def __init__(self, spec):
        self.spec = spec or {}

    def synth(self, text, voice=None, speed=1.0):
        import requests
        from .sources import _base
        url = _base(self.spec.get("url", ""), "openai")
        h = {"Authorization": "Bearer " + self.spec["key"]} if self.spec.get("key") else {}
        r = requests.post(url + "/audio/speech", headers=h, timeout=60, json={
            "model": self.spec.get("model") or "tts-1", "voice": voice or self.spec.get("voice") or "alloy",
            "input": text, "response_format": "wav", "speed": speed})
        r.raise_for_status()
        return read_wav(r.content)


# ---------------------------------------------------------------------- the slot
class Voice:
    def __init__(self, cfg):
        self.cfg = cfg
        self.windows = WindowsVoices()
        self._kokoro = None
        self._gen = 0
        self.speaking = False

    @property
    def on(self):
        return bool(self.cfg.get("voice_replies", False))

    def kokoro(self):
        if self._kokoro is None:
            from .kokoro import Kokoro
            self._kokoro = Kokoro(KOKORO_DIR)
        return self._kokoro

    def synth(self, text, lang=None):
        """(samples, rate) for `text` with the chosen engine; Russian always uses a Windows voice."""
        lang = lang or language(text)
        engine, speed = self.cfg.get("voice_engine", "windows"), float(self.cfg.get("voice_speed", 1.0))
        if engine == "server":
            return ServerVoice(self.cfg.get("voice_server")).synth(text, speed=speed)
        if engine == "kokoro" and lang == "en":
            from .kokoro import installed
            if installed(KOKORO_DIR):
                try:
                    return self.kokoro().synth(text, self.cfg.get("voice_kokoro", "af_heart"), speed)
                except Exception as e:                   # never silent: the Windows voice answers instead
                    log.warning("Kokoro failed, using a Windows voice: %s", e)
        voice = self.windows.pick(lang, self.cfg.get(f"voice_windows_{lang}", ""))
        if not voice:
            raise RuntimeError(f"No Windows voice for {'Russian' if lang == 'ru' else 'English'}. "
                               "Add one in Windows Settings > Time & language > Speech.")
        return self.windows.synth(text, voice, speed)

    def say(self, text, force=False):
        """Speak in the background (returns at once). New speech or stop() cuts the old one off."""
        if not (self.on or force):
            return
        text = speakable(text)
        if not text:
            return
        self._gen += 1
        gen = self._gen
        threading.Thread(target=self._say, args=(text, gen), daemon=True, name="voice").start()

    def pieces(self, text):
        """The answer as audio, piece by piece: Kokoro speaks the first sentence while it makes the rest."""
        if self.cfg.get("voice_engine") == "kokoro" and language(text) == "en":
            from .kokoro import chunks
            parts = chunks(text)
            if len(parts) > 1:
                for part in parts:
                    yield self.synth(part, "en")
                return
        yield self.synth(text)

    def _say(self, text, gen):
        import queue
        q, t0 = queue.Queue(maxsize=2), time.time()

        def make():
            try:
                for piece in self.pieces(text):
                    if gen != self._gen:
                        break
                    q.put(piece)
            except Exception as e:
                log.warning("Voice reply failed: %s", e)
            q.put(None)
        threading.Thread(target=make, daemon=True, name="voice-make").start()
        try:
            import sounddevice as sd
            first = True
            while gen == self._gen:
                piece = q.get()
                if piece is None:
                    break
                audio, rate = piece
                if first:
                    log.info("Voice: speaking after %.2f s", time.time() - t0)
                    first = False
                self.speaking = True
                sd.play(audio, rate)
                end = time.time() + len(audio) / rate + 0.05
                while time.time() < end and gen == self._gen:
                    time.sleep(0.03)
            if gen != self._gen:
                sd.stop()
        except Exception as e:
            log.warning("Voice reply failed: %s", e)
        finally:
            if gen == self._gen:
                self.speaking = False

    def stop(self):
        if self.speaking:
            self._gen += 1
            try:
                import sounddevice as sd
                sd.stop()
            except Exception:
                pass
            self.speaking = False

    def shutdown(self):
        self.stop()
        self.windows.stop()
