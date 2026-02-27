#!/bin/bash
# RepoDebateCouncil — Start Script
# Launches backend (FastAPI) and frontend (Vite) together.
# Press Ctrl+C to stop both.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Colors
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${GREEN}RepoDebateCouncil${NC}"
echo "=================================="

# Check .env
if [ ! -f .env ]; then
    echo "WARNING: No .env file found. Copy .env.example and fill in your API key:"
    echo "  cp .env.example .env"
    echo ""
fi

# Start backend
echo -e "${BLUE}Starting backend on http://localhost:8001 ...${NC}"
python -m backend.main &
BACKEND_PID=$!

# Wait for backend to be ready
sleep 2

# Start frontend (if frontend/node_modules exists)
if [ -d frontend/node_modules ]; then
    echo -e "${BLUE}Starting frontend on http://localhost:5173 ...${NC}"
    cd frontend && npm run dev &
    FRONTEND_PID=$!
    cd "$SCRIPT_DIR"
else
    echo ""
    echo "Frontend not installed. To set up:"
    echo "  cd frontend && npm install && cd .."
    echo "  ./start.sh"
    echo ""
    echo "Backend is running at http://localhost:8001"
    FRONTEND_PID=""
fi

echo ""
echo -e "${GREEN}Ready!${NC}"
echo "  Backend:  http://localhost:8001"
if [ -n "$FRONTEND_PID" ]; then
    echo "  Frontend: http://localhost:5173"
fi
echo ""
echo "Press Ctrl+C to stop."

# Trap Ctrl+C to kill both processes
cleanup() {
    echo ""
    echo "Shutting down..."
    kill $BACKEND_PID 2>/dev/null
    if [ -n "$FRONTEND_PID" ]; then
        kill $FRONTEND_PID 2>/dev/null
    fi
    wait 2>/dev/null
    echo "Done."
}
trap cleanup SIGINT SIGTERM

# Wait for either to exit
wait
