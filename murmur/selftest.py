"""`python -m murmur.selftest OUT.json`: checks an installed build works, without touching the screen, the
microphone, hotkeys or a running Murmur. Used after building the installer."""
import json
import os
import sys
import time


def run(out):
    res = {"ok": False, "checks": {}}
    c = res["checks"]
    t0 = time.time()
    try:
        from murmur import config
        c["installed"] = config.INSTALLED
        c["data"] = config.DATA
        import pkgutil
        import murmur
        bad = []
        for m in pkgutil.iter_modules(murmur.__path__):
            if m.name in ("__main__",):
                continue
            try:
                __import__("murmur." + m.name)
            except Exception as e:
                bad.append(f"{m.name}: {e}")
        c["modules_import"] = bad or "all"
        import ctranslate2
        c["ctranslate2"] = ctranslate2.__version__
        c["cuda_devices"] = ctranslate2.get_cuda_device_count()
        import faster_whisper
        from faster_whisper.vad import get_vad_model
        get_vad_model()
        c["vad_model"] = "loads"
        c["faster_whisper"] = faster_whisper.__version__
        import numpy as np
        import av
        c["av"] = av.__version__
        c["numpy"] = np.__version__
        from murmur.launch import command
        c["launch_ui"] = command("ui", "home")
        ui = os.path.join(config.PKG, "ui", "index.html")
        c["ui_files"] = all(os.path.exists(os.path.join(config.PKG, "ui", f)) for f in ("index.html", "app.css", "app.js"))
        c["modelfile"] = os.path.exists(os.path.join(config.PKG, "editor.Modelfile"))
        import webview
        result = {}

        def probe(w):
            for _ in range(60):
                time.sleep(0.25)
                try:
                    v = w.evaluate_js("typeof go === 'function' && document.querySelectorAll('#nav button').length")
                    if v:
                        result["nav"] = v
                        break
                except Exception:
                    pass
            w.destroy()
        w = webview.create_window("Murmur selftest", ui, hidden=True)
        webview.start(probe, w, private_mode=True)
        c["window"] = result.get("nav") or "didn't load"
        res["ok"] = c["modules_import"] == "all" and c["ui_files"] and c["modelfile"] and isinstance(c["window"], int)
    except Exception as e:
        import traceback
        res["error"] = traceback.format_exc()[-1500:]
        c.setdefault("failed_at", str(e))
    res["seconds"] = round(time.time() - t0, 1)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else "selftest.json"))
