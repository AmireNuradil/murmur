#!/bin/bash
cd /c/Users/Asus/Desktop/Respond/murmur/train
WEB_MAX=0 PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe make_data.py | tail -1
.venv/Scripts/python.exe run_v11.py .. > run_v11.log 2>&1; tail -1 run_v11.log
.venv/Scripts/python.exe run_v12.py .. > run_v12.log 2>&1; tail -1 run_v12.log
