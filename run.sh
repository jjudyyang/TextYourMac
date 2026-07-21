#!/bin/bash
# ============================================================================
# TextYourMac — Launcher
#
# Architecture:
#   ┌──────────────┐     ┌──────────────────────────────────────────────────┐
#   │  iMessage DB │────▶│  iMessage Bridge (:IMESSAGE_BRIDGE_PORT)         │
#   │  (macOS)     │     │  Polls Messages SQLite, forwards to backend      │
#   └──────────────┘     └────────────────────┬─────────────────────────────┘
#                                             │ POST /api/new_imessage
#                                             ▼
#   ┌──────────────┐     ┌──────────────────────────────────────────────────┐
#   │  Frontend UI │◀───▶│  Backend Server (:SERVER_PORT)                   │
#   │  Electron    │     │  LLM Router → Executor (calendar, notion, agent) │
#   │  (:UI_PORT)  │     └────────────────────┬─────────────────────────────┘
#   └──────────────┘                          │ POST /api/chat
#                                             ▼
#                        ┌──────────────────────────────────────────────────┐
#                        │  Agent-S Desktop Operator (:AGENT_PORT)          │
#                        │  Controls mouse/keyboard/screen                  │
#                        └──────────────────────────────────────────────────┘
#
# Usage:
#   ./run.sh              Run everything (full stack)
#   ./run.sh --brain      Backend + LLM router only (no iMessage, no UI)
#   ./run.sh --no-agent   Everything except Agent-S desktop operator
#   ./run.sh --chat       Just the chat test server on :5555
#
# Requires: .env file (copy from .env.example)
# ============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Load .env if it exists
if [ -f .env ]; then
    set -a
    source .env
    set +a
else
    echo "⚠️  No .env file found. Copy .env.example to .env and fill in your keys."
    echo "   cp .env.example .env"
    exit 1
fi

# Parse mode
MODE="${1:-full}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'

# Kill all background jobs on exit
trap 'echo ""; echo "Shutting down..."; kill 0 2>/dev/null; exit 0' EXIT INT TERM

log() { echo -e "${CYAN}[TextYourMac]${NC} $1"; }
ok()  { echo -e "${GREEN}  ✓${NC} $1"; }
warn(){ echo -e "${YELLOW}  ⚠${NC} $1"; }

case "$MODE" in
    --chat)
        log "Starting chat-only test server (no iMessage, no UI, no Agent-S)"
        log "Talk to your agent at http://127.0.0.1:5555/chat"
        echo ""
        cd backend
        python3 chat_server.py
        exit 0
        ;;

    --brain)
        log "Starting backend brain only (LLM router + tools)"
        echo ""
        cd backend
        python3 -m app.main &
        ok "Backend server on :${SERVER_PORT:-5000}"
        wait
        ;;

    --no-agent)
        log "Starting everything except Agent-S desktop operator"
        echo ""

        cd backend
        python3 -m app.main &
        ok "Backend server on :${SERVER_PORT:-5000}"

        python3 -m app.imessage.server &
        ok "iMessage bridge on :${IMESSAGE_BRIDGE_PORT:-5002}"
        cd ..

        cd frontend
        npm start &
        ok "Frontend UI on :${UI_PORT:-5173}"
        cd ..

        wait
        ;;

    full|"")
        log "Starting full stack"
        echo ""

        # Backend
        cd backend
        python3 -m app.main &
        ok "Backend server on :${SERVER_PORT:-5000}"

        python3 -m app.imessage.server &
        ok "iMessage bridge on :${IMESSAGE_BRIDGE_PORT:-5002}"

        python3 -m app.calls.server &
        ok "Call service on :${CALL_SERVICE_PORT:-5003}"
        cd ..

        # Agent-S
        if [ -f Agent-S/src/s3/app.py ]; then
            cd Agent-S
            python3 -m src.s3.app &
            ok "Agent-S desktop operator on :${AGENT_PORT:-5001}"
            cd ..
        else
            warn "Agent-S not found, skipping desktop operator"
        fi

        # Frontend
        cd frontend
        npm start &
        ok "Frontend UI on :${UI_PORT:-5173}"
        cd ..

        echo ""
        log "All services running. Ctrl+C to stop."
        wait
        ;;

    *)
        echo "Usage: ./run.sh [--chat | --brain | --no-agent | full]"
        echo ""
        echo "  (no args)    Full stack — all services"
        echo "  --chat       Chat test server only (port 5555)"
        echo "  --brain      Backend server only (LLM router + tools)"
        echo "  --no-agent   Everything except Agent-S"
        exit 1
        ;;
esac
