#!/usr/bin/env bash
# ============================================================================
# Persona Stream — One-Click Launcher
# ============================================================================
# Starts the full persona streaming pipeline.
# Equivalent to: python scripts/orchestrator.py
#
# Usage:
#   ./launch.sh                     # Full pipeline (face + voice + OBS + stream)
#   ./launch.sh --no-voice          # Skip voice transform
#   ./launch.sh --no-stream         # Don't auto-start streaming
#   ./launch.sh --platforms twitch tiktok youtube
# ============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Activate virtual environment if it exists
if [ -d ".venv" ]; then
    source .venv/bin/activate
fi

# Ensure logs directory exists
mkdir -p logs

# Pre-flight checks
echo "┌─────────────────────────────────────────┐"
echo "│      PERSONA STREAM — Pre-flight        │"
echo "└─────────────────────────────────────────┘"
echo ""

# Check persona files
if [ ! -f "personas/active/face.jpg" ]; then
    echo "⚠  WARNING: No persona face found at personas/active/face.jpg"
    echo "   Place a target face image there before starting face swap."
    echo ""
fi

# Check stream keys
if [ ! -f "config/stream-keys.env" ]; then
    echo "⚠  WARNING: No stream keys found."
    echo "   Copy config/stream-keys.example.env → config/stream-keys.env"
    echo "   and fill in your platform stream keys."
    echo ""
fi

# Check GPU
if command -v nvidia-smi &>/dev/null; then
    GPU_INFO=$(nvidia-smi --query-gpu=name,memory.free --format=csv,noheader 2>/dev/null || echo "unknown")
    echo "✓ GPU: $GPU_INFO"
else
    echo "⚠  No NVIDIA GPU detected — performance will be limited"
fi

echo ""
echo "Starting orchestrator..."
echo ""

# Launch the orchestrator with all CLI arguments passed through
exec python scripts/orchestrator.py "$@"
