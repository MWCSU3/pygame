# Persona Stream — Real-Time Virtual Identity Streaming System

Transform your appearance and voice in real-time for live streaming on Twitch, TikTok, YouTube, and more. Your audience sees and hears your new persona as if they were a real person — not you.

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         PERSONA STREAM PIPELINE                              │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────┐    ┌───────────────────┐    ┌──────────────────┐              │
│  │ Webcam   │───▶│  Face Swap Engine  │───▶│  Virtual Camera  │──┐           │
│  │ (You)    │    │  (Deep-Live-Cam)   │    │  (v4l2loopback)  │  │           │
│  └──────────┘    └───────────────────┘    └──────────────────┘  │           │
│                                                                   ▼           │
│  ┌──────────┐    ┌───────────────────┐    ┌──────────────────┐ ┌─────────┐ │
│  │   Mic    │───▶│  Voice Transform   │───▶│  Virtual Audio   │▶│  OBS    │ │
│  │ (You)    │    │  (RVC/Voicemod)    │    │  (PulseAudio)    │ │ Studio  │ │
│  └──────────┘    └───────────────────┘    └──────────────────┘ └────┬────┘ │
│                                                                       │      │
│                          ┌────────────────────────────────────────────┘      │
│                          ▼                                                    │
│              ┌───────────────────────┐                                       │
│              │   Multi-Platform Out   │                                       │
│              ├───────────────────────┤                                       │
│              │  • Twitch  (RTMP)     │                                       │
│              │  • TikTok  (RTMP)     │                                       │
│              │  • YouTube (RTMP)     │                                       │
│              │  • Kick    (RTMP)     │                                       │
│              └───────────────────────┘                                       │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

## How It Works

1. **Face Swap Engine** — Uses [Deep-Live-Cam](https://github.com/hacksider/Deep-Live-Cam) to replace your face with a target persona in real-time. Only needs a single reference photo. Runs on GPU with ~30fps at 720p.

2. **Voice Transformation** — Uses [RVC (Retrieval-based Voice Conversion)](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI) for AI voice cloning, or [Voicemod](https://www.voicemod.net/) for simpler preset-based changes. Latency: 50-150ms.

3. **Virtual Camera/Audio** — Routes the transformed video through a virtual camera (v4l2loopback on Linux, OBS Virtual Camera on Windows) and transformed audio through virtual audio devices.

4. **OBS Studio** — Composites everything together, adds overlays/scenes, and streams to multiple platforms simultaneously via RTMP.

5. **Multi-Platform Output** — Streams to Twitch, TikTok, YouTube, Kick simultaneously using either OBS multi-output plugin or a restreaming service.

## System Requirements

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| GPU | NVIDIA RTX 3060 (8GB VRAM) | NVIDIA RTX 4070+ (12GB VRAM) |
| CPU | Intel i7-10700 / Ryzen 7 3700X | Intel i9-12900K / Ryzen 9 5900X |
| RAM | 16 GB | 32 GB |
| OS | Windows 10/11 or Ubuntu 22.04+ | Windows 11 or Ubuntu 24.04 |
| Internet | 20 Mbps upload | 50+ Mbps upload |
| Webcam | 720p 30fps | 1080p 60fps |
| Microphone | Any USB mic | Condenser mic with audio interface |

## Quick Start

```bash
# 1. Clone this repo
git clone <this-repo>
cd persona-stream

# 2. Run the setup script (installs all dependencies)
./scripts/setup.sh

# 3. Place your target persona photo
cp /path/to/persona-face.jpg ./personas/active/face.jpg

# 4. (Optional) Place your target voice model
cp /path/to/voice-model.pth ./personas/active/voice.pth

# 5. Configure your stream keys
cp config/stream-keys.example.env config/stream-keys.env
# Edit config/stream-keys.env with your platform keys

# 6. Run pre-stream validation
python scripts/preflight.py

# 7. Launch everything
./launch.sh
# Or on Windows:
python scripts/launch.py

# 8. (Optional) Launch with web control panel
python scripts/orchestrator.py --web-panel
# Open http://localhost:8080 in your browser
```

## Docker Deployment

Run the full pipeline in a container with GPU passthrough:

```bash
# 1. Configure your stream keys
cp config/stream-keys.example.env config/stream-keys.env
# Edit config/stream-keys.env with your platform keys

# 2. Build and run with Docker Compose
docker-compose up -d

# 3. Access the web control panel
open http://localhost:8080

# 4. View logs
docker-compose logs -f

# 5. Stop everything
docker-compose down
```

### Docker Prerequisites

- NVIDIA GPU with drivers installed
- [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html)
- Docker and Docker Compose

### Docker Volumes

The compose file mounts these directories for easy customization:
- `./config/` - Configuration files (editable without rebuild)
- `./personas/` - Persona assets (face images, voice models)
- `./logs/` - Log output
- `./models/` - AI model weights

### Optional RTMP Relay

To use the nginx-based RTMP relay for advanced routing:

```bash
docker-compose --profile rtmp-relay up -d
```

## Web Control Panel

The web panel provides a browser-based interface for managing your stream in real-time.

```bash
# Launch with the orchestrator
python scripts/orchestrator.py --web-panel

# Or run standalone
python scripts/web_panel.py --port 8080
```

Open **http://localhost:8080** to access the panel. Features include:

- **Status Dashboard** - Live component health (FPS, latency, connection state)
- **Persona Selector** - Switch personas mid-stream from presets
- **Audio Controls** - Adjust pitch shift, formant, and noise gate in real-time
- **Stream Controls** - Start/stop individual platforms (Twitch, YouTube, TikTok, Kick)
- **Log Viewer** - Scrolling tail of recent pipeline logs

### Mid-Stream Persona Switching

Switch personas without stopping the stream:

```bash
# List available presets
python scripts/persona_swap.py --list

# Swap to a named preset
python scripts/persona_swap.py --name <preset>

# Or swap individual files
python scripts/persona_swap.py --face /path/to/new-face.jpg --voice /path/to/new-voice.pth
```

## Project Structure

```
persona-stream/
├── README.md                    # This file
├── Dockerfile                   # GPU-accelerated container build
├── docker-compose.yml           # Multi-service deployment config
├── launch.sh                    # One-click launcher
├── requirements.txt             # Python dependencies
├── scripts/
│   ├── setup.sh                 # Full dependency installer
│   ├── setup-windows.ps1        # Windows setup script
│   ├── launch.py                # Cross-platform launcher
│   ├── face_swap.py             # Face swap pipeline controller
│   ├── voice_transform.py       # Voice transformation pipeline
│   ├── orchestrator.py          # Master orchestrator
│   ├── persona_swap.py          # Hot-swap persona utility
│   ├── preflight.py             # Pre-stream validation checks
│   ├── web_panel.py             # Web control panel (FastAPI)
│   └── web/
│       └── index.html           # Control panel frontend
├── config/
│   ├── obs-scenes.json          # OBS scene collection
│   ├── stream-keys.example.env  # Template for stream keys
│   ├── face-swap.yaml           # Face swap engine config
│   ├── voice.yaml               # Voice transformation config
│   ├── audio-routing.yaml       # Virtual audio device routing
│   └── multistream.yaml         # Multi-platform output config
├── personas/
│   ├── active/                  # Currently active persona
│   │   ├── face.jpg             # Target face reference photo
│   │   └── voice.pth            # Target voice model (RVC)
│   └── presets/                 # Saved persona presets
│       └── example/
├── docs/
│   ├── TROUBLESHOOTING.md       # Common issues & fixes
│   ├── PERFORMANCE.md           # Performance tuning guide
│   ├── PLATFORMS.md             # Platform-specific setup
│   └── VOICE-TRAINING.md       # How to train custom voice models
└── logs/                        # Runtime log output
```

## Supported Approaches

### Option A: Realistic Face Swap (Recommended for "real person" look)
- **Deep-Live-Cam** — Single-photo face swap, very convincing at 720p
- Best for: Looking like a completely different real human
- Latency: ~33ms per frame (30fps)

### Option B: Stylized 3D Avatar
- **VSeeFace + VRM model** — Anime/stylized 3D avatar driven by face tracking
- Best for: VTuber-style streaming
- Latency: <16ms (60fps)

### Option C: Hybrid (AI-Enhanced Avatar)
- **StreamAvatar / DigiME** — AI-driven photorealistic avatar from reference
- Best for: Consistent persona without needing your face geometry to match
- Latency: Variable, requires powerful GPU

## Legal & Ethical Notice

⚠️ **Important**: This system is designed for creating *original fictional personas* for entertainment. Do NOT use it to impersonate real people without their explicit consent. Many jurisdictions have laws against identity fraud and non-consensual deepfakes. Always:

- Use original or AI-generated face references (e.g., from [thispersondoesnotexist.com](https://thispersondoesnotexist.com))
- Disclose to your audience that you're using a virtual persona (check platform ToS)
- Comply with platform-specific rules about synthetic media
- Never use this technology to deceive, defraud, or harm others

## License

MIT — Use responsibly.
