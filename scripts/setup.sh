#!/usr/bin/env bash
set -euo pipefail

# ============================================================================
# Persona Stream — Full Setup Script (Linux/Ubuntu)
# ============================================================================
# This script installs all dependencies needed for the real-time persona
# streaming pipeline: face swap, voice transform, virtual devices, OBS.
#
# Run: chmod +x scripts/setup.sh && ./scripts/setup.sh
# ============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
VENV_DIR="$PROJECT_ROOT/.venv"
MODELS_DIR="$PROJECT_ROOT/models"
THIRD_PARTY="$PROJECT_ROOT/third-party"

echo "============================================"
echo "  Persona Stream — Setup"
echo "============================================"
echo ""

# ---------------------------------------------------------------------------
# 1. System dependencies
# ---------------------------------------------------------------------------
echo "[1/8] Installing system dependencies..."
sudo apt-get update -qq
sudo apt-get install -y \
    python3 python3-pip python3-venv \
    ffmpeg \
    v4l2loopback-dkms v4l2loopback-utils \
    pulseaudio pavucontrol \
    obs-studio \
    git git-lfs \
    cmake build-essential \
    libgl1-mesa-glx libglib2.0-0 \
    wget curl unzip \
    portaudio19-dev \
    2>/dev/null

echo "  ✓ System packages installed"

# ---------------------------------------------------------------------------
# 2. Virtual camera setup (v4l2loopback)
# ---------------------------------------------------------------------------
echo "[2/8] Setting up virtual camera device..."
sudo modprobe v4l2loopback devices=1 video_nr=10 card_label="PersonaStream" exclusive_caps=1

# Make it persistent across reboots
if ! grep -q "v4l2loopback" /etc/modules-load.d/persona-stream.conf 2>/dev/null; then
    echo "v4l2loopback" | sudo tee /etc/modules-load.d/persona-stream.conf
    echo 'options v4l2loopback devices=1 video_nr=10 card_label="PersonaStream" exclusive_caps=1' | \
        sudo tee /etc/modprobe.d/persona-stream.conf
fi
echo "  ✓ Virtual camera at /dev/video10"

# ---------------------------------------------------------------------------
# 3. Virtual audio sink (PulseAudio)
# ---------------------------------------------------------------------------
echo "[3/8] Setting up virtual audio devices..."
# Create a virtual audio sink for transformed voice
pactl load-module module-null-sink sink_name=PersonaVoice sink_properties=device.description="PersonaStream_Voice" 2>/dev/null || true
pactl load-module module-virtual-source source_name=PersonaVoiceSrc master=PersonaVoice.monitor source_properties=device.description="PersonaStream_VoiceSource" 2>/dev/null || true

echo "  ✓ Virtual audio sink 'PersonaVoice' created"

# ---------------------------------------------------------------------------
# 4. Python virtual environment
# ---------------------------------------------------------------------------
echo "[4/8] Creating Python virtual environment..."
python3 -m venv "$VENV_DIR"
source "$VENV_DIR/bin/activate"

pip install --upgrade pip wheel setuptools -q
pip install -r "$PROJECT_ROOT/requirements.txt" -q

echo "  ✓ Python environment ready at $VENV_DIR"

# ---------------------------------------------------------------------------
# 5. Deep-Live-Cam (Face Swap Engine)
# ---------------------------------------------------------------------------
echo "[5/8] Installing Deep-Live-Cam..."
mkdir -p "$THIRD_PARTY"

if [ ! -d "$THIRD_PARTY/Deep-Live-Cam" ]; then
    git clone https://github.com/hacksider/Deep-Live-Cam.git "$THIRD_PARTY/Deep-Live-Cam"
fi

cd "$THIRD_PARTY/Deep-Live-Cam"
pip install -r requirements.txt -q 2>/dev/null || echo "  ⚠ Some Deep-Live-Cam deps may need manual install"

# Download required models
mkdir -p "$MODELS_DIR/face-swap"
if [ ! -f "$MODELS_DIR/face-swap/inswapper_128.onnx" ]; then
    echo "  Downloading face swap model (inswapper_128)..."
    wget -q "https://github.com/facefusion/facefusion-assets/releases/download/models/inswapper_128.onnx" \
        -O "$MODELS_DIR/face-swap/inswapper_128.onnx" || \
        echo "  ⚠ Could not auto-download model. See docs/TROUBLESHOOTING.md"
fi

if [ ! -f "$MODELS_DIR/face-swap/GFPGANv1.4.onnx" ]; then
    echo "  Downloading face enhancer model (GFPGAN)..."
    wget -q "https://github.com/facefusion/facefusion-assets/releases/download/models/GFPGANv1.4.onnx" \
        -O "$MODELS_DIR/face-swap/GFPGANv1.4.onnx" || \
        echo "  ⚠ Could not auto-download model. See docs/TROUBLESHOOTING.md"
fi

echo "  ✓ Deep-Live-Cam installed"
cd "$PROJECT_ROOT"

# ---------------------------------------------------------------------------
# 6. RVC Voice Conversion
# ---------------------------------------------------------------------------
echo "[6/8] Installing RVC (voice conversion)..."
if [ ! -d "$THIRD_PARTY/RVC" ]; then
    git clone https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI.git "$THIRD_PARTY/RVC"
fi

cd "$THIRD_PARTY/RVC"
pip install -r requirements.txt -q 2>/dev/null || echo "  ⚠ Some RVC deps may need manual install"

# Download base models
mkdir -p "$MODELS_DIR/voice"
echo "  ✓ RVC installed (voice models go in models/voice/)"
cd "$PROJECT_ROOT"

# ---------------------------------------------------------------------------
# 7. OBS WebSocket plugin (for programmatic control)
# ---------------------------------------------------------------------------
echo "[7/8] Checking OBS WebSocket support..."
# OBS 28+ has WebSocket built in. For older versions:
if ! dpkg -l | grep -q obs-websocket 2>/dev/null; then
    echo "  OBS 28+ includes WebSocket natively. Ensure OBS is v28+."
fi
pip install obs-websocket-py obsws-python -q
echo "  ✓ OBS WebSocket client ready"

# ---------------------------------------------------------------------------
# 8. Create directory structure
# ---------------------------------------------------------------------------
echo "[8/8] Creating project directories..."
mkdir -p "$PROJECT_ROOT/personas/active"
mkdir -p "$PROJECT_ROOT/personas/presets/example"
mkdir -p "$PROJECT_ROOT/logs"
mkdir -p "$PROJECT_ROOT/recordings"

# Create example persona placeholder
if [ ! -f "$PROJECT_ROOT/personas/presets/example/README.md" ]; then
    cat > "$PROJECT_ROOT/personas/presets/example/README.md" << 'EOF'
# Example Persona

Place the following files here:
- `face.jpg` — A clear, front-facing photo of the target face (512x512+ recommended)
- `voice.pth` — Trained RVC voice model (see docs/VOICE-TRAINING.md)
- `config.yaml` — Persona-specific overrides (optional)

## Getting a Face Reference

For original fictional personas, use AI-generated faces:
- https://thispersondoesnotexist.com
- Stable Diffusion portrait generation
- Midjourney with portrait prompts

## Getting a Voice Model

Train an RVC model on ~10 minutes of clean target voice audio.
See docs/VOICE-TRAINING.md for the full process.
EOF
fi

echo ""
echo "============================================"
echo "  ✓ Setup Complete!"
echo "============================================"
echo ""
echo "Next steps:"
echo "  1. Place your persona face photo:  personas/active/face.jpg"
echo "  2. (Optional) Add voice model:     personas/active/voice.pth"
echo "  3. Add stream keys:                cp config/stream-keys.example.env config/stream-keys.env"
echo "  4. Launch:                          ./launch.sh"
echo ""
echo "For Windows setup, run:  scripts/setup-windows.ps1"
echo ""
