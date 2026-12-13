#!/bin/bash
# wait for enough teacher-spoken prompts, stop the teacher, free its VRAM, build data v7, train + exam v7
cd /c/Users/Asus/Desktop/Respond/murmur/train
until grep -q "SPOKEN DONE" gen_spoken.log || [ "$(wc -l < data/web_spoken.jsonl)" -ge 3400 ]; do sleep 30; done
for p in $(powershell -NoProfile -c "(Get-CimInstance Win32_Process -Filter \"CommandLine like '%gen_spoken.py%' and Name='python.exe'\").ProcessId" | tr -d '\r'); do taskkill //PID $p //T //F >/dev/null 2>&1; done
sleep 3
curl -s http://127.0.0.1:11434/api/generate -d '{"model":"qwen3.5:9b-q4_K_M","keep_alive":0}' >/dev/null
echo "spoken pairs: $(wc -l < data/web_spoken.jsonl)"
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe make_data.py | tail -1
.venv/Scripts/python.exe run_v7.py .. > run_v7.log 2>&1
tail -1 run_v7.log
