"""Kokoro: an optional, natural-sounding English voice for voice replies.

- The model is Kokoro-82M (Apache-2.0), the ONNX build from onnx-community, int8 (92 MB), run on the CPU with
  onnxruntime (already part of Murmur). About 3x faster than real time on a laptop CPU, no graphics memory.
- Pronunciation comes from espeak-ng (GPL-3.0), downloaded from PyPI (the espeakng-loader wheel) only when
  you choose Kokoro. Murmur doesn't ship it; it runs as a separate library on your PC.
- Every file is pinned to one version and checked against its SHA-256 before use.
"""
import ctypes
import hashlib
import json
import logging
import os
import re
import threading
import zipfile

import numpy as np
import requests

log = logging.getLogger(__name__)

HF = "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/1939ad2a8e416c0acfeecc08a694d14ef25f2231/"
MODEL = ("onnx/model_quantized.onnx", "fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478", 92361116)
TOKENIZER = ("tokenizer.json", "77a02c8e164413299b4b4c403b14f8e0e1c1b727db4d46a09d6327b861060a34", 0)
ESPEAK = ("https://files.pythonhosted.org/packages/9d/ed/a3d872fbad4f3a3f3db0e8c31768ab14e77cd77306de16b8b20b1e1df7ea/"
          "espeakng_loader-0.2.4-py3-none-win_amd64.whl",
          "41f1e08ac9deda2efd1ea9de0b81dab9f5ae3c4b24284f76533d0a7b1dd7abd7", 9437292)
VOICES = {            # English voices: a = American, b = British; f = female, m = male
    "af_alloy": "c4a6b876047fd7fb472edf4ebd63cfac7c3b958a7cae7c106e8f038ca6308c45",
    "af_aoede": "4a004c33430762e2461eedb2013fad808ef4ab3121f5300f554476caf58d8361",
    "af_bella": "f69d836209b78eb8c66e75e3cda491e26ea838a3674257e9d4e5703cbaf55c8b",
    "af_heart": "d583ccff3cdca2f7fae535cb998ac07e9fcb90f09737b9a41fa2734ec44a8f0b",
    "af_jessica": "a240a5e3c15b43563d6e923bdca8ef5613a23471d9b77653694012435df23bd8",
    "af_kore": "9be5221b6a941c04b561959b8ff0b06e809444dcc4ab7e75a7b23606f691819e",
    "af_nicole": "cd2191ab31b914ed7b318416b0e4440fdf392ddad9106a060819aa600a64f59a",
    "af_nova": "18778272caa0d0eebaea251c35fd635f038434f9eee5e691d02a174bd328414f",
    "af_river": "00a2bcf82b1d86e8f19902ede58c65ccf6c0e43b44b7d74fad54e5d8933c9c30",
    "af_sarah": "4409fbc125afabacc615d94db5398d847006a737b0247d6892b7a9a0007a2f0a",
    "af_sky": "4435255c9744f3f31659e0d714ab7689bf65d9e77ec1cce060f083912614f0b9",
    "am_adam": "162b035ed91cfc48b6046982184c645f72edcdd1b82843347f605d7bf7b15716",
    "am_echo": "3968b92c3c4cd1c4416dbded36c13eaa388a90d5788d02a13e4d781f5f8cf3c3",
    "am_eric": "e8b5be17edd1e3636901ce7598baafe2dc8dd8ff707a0c23bf9e461add7e2832",
    "am_fenrir": "c27989f741f7ee34d273a39d8a595cc0837d35f5ced9a29b7cc162614616df43",
    "am_liam": "52403be32fd047c6a44517cb0bcd6b134f2a18baa73e70ef41651e0eab921ade",
    "am_michael": "1d1f21dd8da39c30705cd4c75d039d265e9bc4a2a93ed09bc9e1b1225eb95ba1",
    "am_onyx": "da5d135b424164916d75a68ffb4c2abce3d7d5ccc82dd1ee6cf447ce286145e6",
    "am_puck": "fcf73c989033e9233e0b98713eca600c8c74dcc1614b37009d5450ff4a2274a0",
    "am_santa": "61150cf726ab6c5ed7a99f90a304f91f5a72c00c592e89ec94e5df11c319227a",
    "bf_alice": "08afa6ba24da61ea5e8efa139e5aadc938d83f0a6da5a900adaf763ac1da5573",
    "bf_emma": "669fe0647f9dd04fcab92f1439a40eeb4c8b4ab1f82e4996fe3d918ce4a63b73",
    "bf_isabella": "3754352c4aaa46d17f27654ab7518d65b62ad6163a0f55a5f4330c2da2c4e94f",
    "bf_lily": "5e0ee32ebe64a467124976b14e69590746f1c4ce41a12b587a50c862edfea335",
    "bm_daniel": "6b3194bbceffb746733cbc22c8f593dd44e401a71d53895a2dca891bc595a1e8",
    "bm_fable": "f889083196807b4adb15e9204252165f503b8d33d3982e681c52443c49d798f1",
    "bm_george": "c4b235a4c1f2cd3b939fed08b899ce9385638b763f7b73a59616c4fc9bd6c9bc",
    "bm_lewis": "b8f671cef828c30e66fdf0b0756a76bba58f6bb3398cbbf27058642acbcedb97",
}
VOICE_BYTES = 522240
RATE = 24000
UA = {"User-Agent": "Murmur"}


def voice_label(v):
    accent = "American" if v[0] == "a" else "British"
    return f"{v[3:].capitalize()} ({accent}, {'woman' if v[1] == 'f' else 'man'})"


def installed(folder):
    return all(os.path.exists(os.path.join(folder, p)) for p in
               ("model.onnx", "tokenizer.json", "espeak/espeak-ng.dll", "espeak/espeak-ng-data/en_dict",
                "voices/af_heart.bin"))


def _fetch(url, sha, dest, progress, base):
    h, got = hashlib.sha256(), 0
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with requests.get(url, stream=True, headers=UA, timeout=60) as r, open(dest + ".part", "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            progress(base + got)
    if h.hexdigest() != sha:
        os.remove(dest + ".part")
        raise RuntimeError(f"{os.path.basename(dest)} didn't match its checksum. Try again.")
    os.replace(dest + ".part", dest)
    return got


def install(folder, progress=lambda done, total: None):
    """Download Kokoro, its English voices and espeak-ng into `folder` (about 115 MB)."""
    from .runtime import use_windows_certificates
    use_windows_certificates()                           # antivirus / company networks inspect downloads
    total = MODEL[2] + ESPEAK[2] + len(VOICES) * VOICE_BYTES + 3_000
    done = [0]
    step = lambda n: progress(min(n, total - 1), total)
    if not os.path.exists(os.path.join(folder, "model.onnx")):
        done[0] += _fetch(HF + MODEL[0], MODEL[1], os.path.join(folder, "model.onnx"), step, done[0])
    done[0] = MODEL[2]
    if not os.path.exists(os.path.join(folder, "tokenizer.json")):
        _fetch(HF + TOKENIZER[0], TOKENIZER[1], os.path.join(folder, "tokenizer.json"), lambda n: None, 0)
    for name, sha in VOICES.items():
        dest = os.path.join(folder, "voices", name + ".bin")
        if not os.path.exists(dest):
            _fetch(HF + f"voices/{name}.bin", sha, dest, lambda n: None, 0)
        done[0] += VOICE_BYTES
        step(done[0])
    if not os.path.exists(os.path.join(folder, "espeak", "espeak-ng.dll")):
        whl = os.path.join(folder, "espeak.whl")
        _fetch(ESPEAK[0], ESPEAK[1], whl, step, done[0])
        with zipfile.ZipFile(whl) as z:
            for info in z.infolist():
                n = info.filename
                if not n.startswith("espeakng_loader/") or n.endswith((".py", "/")):
                    continue
                dest = os.path.join(folder, "espeak", *n.split("/")[1:])
                if not os.path.realpath(dest).startswith(os.path.realpath(os.path.join(folder, "espeak")) + os.sep):
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(info) as src, open(dest, "wb") as out:
                    out.write(src.read())
        os.remove(whl)
    if not installed(folder):
        raise RuntimeError("Kokoro's download was incomplete. Try again.")
    log.info("Kokoro ready in %s", folder)


# ---------------------------------------------------------------------- pronunciation (espeak-ng)
_PUNCT = r'[.,!?;:—…"()“”«»]'


def tidy(ps, american=True):
    """espeak's IPA -> the symbols Kokoro was trained on (same fixes as Kokoro's own code)."""
    ps = ps.replace("kəkˈoːɹoʊ", "kˈoʊkəɹoʊ").replace("kəkˈɔːɹəʊ", "kˈəʊkəɹəʊ")
    ps = ps.replace("ʲ", "j").replace("r", "ɹ").replace("x", "k").replace("ɬ", "l")
    ps = re.sub(r"(?<=[a-zɹː])(?=hˈʌndɹɪd)", " ", ps)
    ps = re.sub(r' z(?=[;:,.!?¡¿—…"«»“” ]|$)', "z", ps)
    if american:
        ps = re.sub(r"(?<=nˈaɪn)ti(?!ː)", "di", ps)
    return ps


class Espeak:
    def __init__(self, folder):
        os.add_dll_directory(folder)
        self.lib = ctypes.CDLL(os.path.join(folder, "espeak-ng.dll"))
        self.lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        self.lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        self.lib.espeak_TextToPhonemes.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int]
        self.lib.espeak_TextToPhonemes.restype = ctypes.c_char_p
        if self.lib.espeak_Initialize(2, 0, folder.encode("mbcs"), 0) < 0:       # 2 = synchronous, no audio
            raise RuntimeError("espeak-ng didn't start")
        self.lang = None
        self.lock = threading.Lock()

    def phonemes(self, text, lang="en-us"):
        """IPA for text, keeping its punctuation (Kokoro uses it for pauses and tone)."""
        out = []
        with self.lock:
            if lang != self.lang:
                self.lib.espeak_SetVoiceByName(lang.encode())
                self.lang = lang
            for piece in re.split(f"({_PUNCT}+)", text):
                if re.fullmatch(f"{_PUNCT}+", piece):
                    out.append(piece + " ")
                    continue
                if not piece.strip():
                    continue
                buf = ctypes.create_string_buffer(piece.strip().encode("utf-8"))
                ptr = ctypes.c_void_p(ctypes.addressof(buf))
                parts = []
                while ptr.value:
                    r = self.lib.espeak_TextToPhonemes(ctypes.byref(ptr), 1, 0x02)     # UTF-8 in, IPA out
                    if r:
                        parts.append(r.decode("utf-8", "ignore").strip())
                out.append(" ".join(p for p in parts if p))
        return re.sub(r"\s+([.,!?;:…])", r"\1", " ".join(o.strip() for o in out if o.strip())).strip()


def chunks(text, limit=400, first=100):
    """Sentences grouped so each stays under Kokoro's 510-token limit. The first piece is short, so
    speaking can start sooner while the rest is being made."""
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?…])\s+", text.strip()):
        cap = first if not out else limit
        if cur and len(cur) + len(s) > cap:
            out.append(cur)
            cur = ""
        cur = (cur + " " + s).strip()
        while len(cur) > limit:                          # one very long sentence: split at a space
            cut = cur.rfind(" ", 0, limit)
            out.append(cur[:cut if cut > 0 else limit])
            cur = cur[cut if cut > 0 else limit:].strip()
    return out + ([cur] if cur else [])


# ---------------------------------------------------------------------- the model
class Kokoro:
    def __init__(self, folder):
        import onnxruntime as ort
        self.folder = folder
        self.espeak = Espeak(os.path.join(folder, "espeak"))
        with open(os.path.join(folder, "tokenizer.json"), encoding="utf-8") as f:
            self.vocab = json.load(f)["model"]["vocab"]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))      # leave the CPU for you
        self.sess = ort.InferenceSession(os.path.join(folder, "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self._voices = {}

    def voice(self, name):
        if name not in VOICES:
            name = "af_heart"
        if name not in self._voices:
            self._voices[name] = np.fromfile(os.path.join(self.folder, "voices", name + ".bin"),
                                             dtype=np.float32).reshape(-1, 1, 256)
        return self._voices[name]

    def tokens(self, phonemes):
        return [self.vocab[c] for c in phonemes if c in self.vocab]

    def chunks(self, text, limit=400):
        return chunks(text, limit)

    def synth(self, text, voice="af_heart", speed=1.0):
        style_bank = self.voice(voice)
        lang = "en-gb" if voice.startswith("b") else "en-us"
        pieces = []
        for chunk in self.chunks(text):
            ids = self.tokens(tidy(self.espeak.phonemes(chunk, lang), american=lang == "en-us"))[:510]
            if not ids:
                continue
            style = style_bank[min(len(ids), len(style_bank) - 1)]
            wav = self.sess.run(None, {"input_ids": np.array([[0, *ids, 0]], dtype=np.int64), "style": style,
                                       "speed": np.array([speed], dtype=np.float32)})[0]
            pieces.append(np.asarray(wav, dtype=np.float32).reshape(-1))
        if not pieces:
            raise RuntimeError("nothing to say")
        gap = np.zeros(int(RATE * 0.12), dtype=np.float32)
        return np.concatenate([p for x in pieces for p in (x, gap)][:-1]), RATE
