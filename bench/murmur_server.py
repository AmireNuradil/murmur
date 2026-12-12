"""Start an `ollama serve` with the settings Murmur used at boot (for the benchmark), on a given port."""
import os, subprocess, sys
port = sys.argv[1]
env = dict(os.environ, OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_FLASH_ATTENTION="1",
           OLLAMA_KV_CACHE_TYPE="q8_0", OLLAMA_HOST=f"127.0.0.1:{port}")
exe = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
p = subprocess.Popen([exe, "serve"], env=env, creationflags=0x08000000,
                     stdout=open(f"bench/server_{port}.log", "w"), stderr=subprocess.STDOUT)
print(p.pid)
