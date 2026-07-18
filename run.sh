#!/bin/bash
set -e

# Kill all background jobs on exit or Ctrl+C
trap 'kill 0' EXIT INT

# Start backend services
cd backend
uv run -m app.main &
uv run -m app.imessage.server &
cd ..

# Start Agent S
cd Agent-S
# ./run_demo_fast.sh & # Demo-video mode; needs UI-TARS on Hugging Face
# ./run_demo_best.sh & # Agent S3 settings; needs UI-TARS on Hugging Face
./run_grok.sh & # Fastest option
# ./run_openai.sh & # Likely most widely available option
cd ..

# Start frontend
cd frontend
npm start &
cd ..

# Wait for everything
wait
