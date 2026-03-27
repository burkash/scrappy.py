#!/bin/zsh
# Elite Web Scraper — desktop launcher
cd "$(dirname "$0")"

# Ensure local Python bin is on PATH
export PATH="$HOME/Library/Python/3.9/bin:$HOME/Library/Python/3.10/bin:$HOME/Library/Python/3.11/bin:$HOME/Library/Python/3.12/bin:$PATH"

# Optional: start the REST API alongside the GUI (pass --api flag)
if [[ "$1" == "--api" ]]; then
    echo "Starting API server on http://localhost:8000 ..."
    uvicorn api.server:app --reload --port 8000 &
    API_PID=$!
    trap "kill $API_PID 2>/dev/null; exit 0" INT TERM
fi

python3 main.py

if [[ -n "$API_PID" ]]; then
    kill $API_PID 2>/dev/null
fi
