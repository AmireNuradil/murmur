#!/bin/bash
cd /c/Users/Asus/Desktop/Respond/murmur/train
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe polish_targets.py > polish.log 2>&1
tail -1 polish.log
curl -s http://127.0.0.1:11434/api/generate -d '{"model":"qwen3.5:9b-q4_K_M","keep_alive":0}' >/dev/null
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe make_data.py | tail -1
.venv/Scripts/python.exe run_v8.py .. > run_v8.log 2>&1
tail -1 run_v8.log
