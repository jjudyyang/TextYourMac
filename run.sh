#!/bin/bash
set -e

# Kill all background jobs on exit or Ctrl+C
trap 'kill 0' EXIT INT

# Make the repo-root .env authoritative for every child process.
if [ -f .env ]; then
  set -a
  source .env
  set +a
fi

# Start backend services
cd backend
uv run -m app.main &
uv run -m app.imessage.server &
cd ..

# Start Agent S
cd Agent-S
# ./run_demo_fast.sh & # Demo-video mode; needs UI-TARS on Hugging Face
# ./run_demo_best.sh & # Agent S3 settings; needs UI-TARS on Hugging Face
# ./run_grok.sh & # Fastest option; needs GROK_API_KEY
./run_openai.sh & # OpenAI-only path
cd ..

# Start frontend
cd frontend
npm start &
cd ..

# Wait for everything
wait
