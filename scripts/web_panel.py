"""
Persona Stream Web Control Panel — Real-time stream management UI
==================================================================
Provides a web-based interface for managing the streaming pipeline:
  - View live pipeline status (components, FPS, latency)
  - Switch personas from available presets
  - Toggle components on/off (face swap, voice, streaming)
  - Adjust voice pitch/settings via sliders
  - Start/stop streaming to individual platforms
  - View recent logs

Usage:
    python scripts/web_panel.py
    python scripts/web_panel.py --port 8080 --host 127.0.0.1
    python scripts/web_panel.py --token MY_SECRET_TOKEN
    python scripts/web_panel.py --state-file /tmp/persona-state.json
"""

import os
import sys
import json
import time
import signal
import tempfile
import argparse
from pathlib import Path
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field, asdict

from loguru import logger

try:
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import HTMLResponse, FileResponse
    from fastapi.staticfiles import StaticFiles
    import uvicorn
except ImportError:
    logger.error("FastAPI and uvicorn are required: pip install fastapi uvicorn")
    sys.exit(1)


# =============================================================================
# Constants
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = Path(__file__).resolve().parent / "web"
STATE_FILE = PROJECT_ROOT / ".panel-state.json"
LOG_FILE = PROJECT_ROOT / "logs" / "orchestrator.log"


# =============================================================================
# Shared State
# =============================================================================

@dataclass
class PipelineState:
    """Shared state between orchestrator and web panel."""
    # Component states
    components: Dict[str, Dict[str, Any]] = field(default_factory=lambda: {
        "face_swap": {"running": False, "fps": 0, "latency_ms": 0},
        "voice_transform": {"running": False, "latency_ms": 0},
        "obs": {"connected": False, "streaming": False},
        "multistream": {"active_platforms": []},
        "web_panel": {"running": True},
    })
    # Current persona
    active_persona: str = "default"
    available_personas: List[str] = field(default_factory=list)
    # Voice settings
    voice_settings: Dict[str, Any] = field(default_factory=lambda: {
        "pitch_shift": 0,
        "noise_gate": True,
        "noise_gate_threshold": -40,
        "formant_shift": 0,
    })
    # Stream platforms
    platforms: Dict[str, Dict[str, Any]] = field(default_factory=lambda: {
        "twitch": {"enabled": False, "live": False},
        "youtube": {"enabled": False, "live": False},
        "tiktok": {"enabled": False, "live": False},
        "kick": {"enabled": False, "live": False},
    })
    # Metrics
    uptime_seconds: float = 0
    start_time: float = field(default_factory=time.time)


def load_state(state_file: Path) -> PipelineState:
    """Load pipeline state from shared JSON file."""
    if state_file.exists():
        try:
            with open(state_file, "r") as f:
                data = json.load(f)
            state = PipelineState()
            for key, value in data.items():
                if hasattr(state, key):
                    setattr(state, key, value)
            return state
        except (json.JSONDecodeError, Exception) as e:
            logger.warning(f"Failed to load state file: {e}")
    return PipelineState()


def save_state(state: PipelineState, state_file: Path):
    """Save pipeline state to shared JSON file."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(state)
    data["uptime_seconds"] = time.time() - state.start_time
    with open(state_file, "w") as f:
        json.dump(data, f, indent=2)


def get_available_personas() -> List[str]:
    """Scan personas/presets/ for available persona presets."""
    presets_dir = PROJECT_ROOT / "personas" / "presets"
    if not presets_dir.exists():
        return []
    return [d.name for d in presets_dir.iterdir() if d.is_dir()]


MAX_LOG_LINES = 500  # Upper bound for log line requests
MAX_LOG_READ_BYTES = 2 * 1024 * 1024  # 2 MB max read from end of log file


def get_recent_logs(lines: int = 100) -> List[str]:
    """
    Read recent log lines from the orchestrator log file.
    Uses a tail-style reverse read to avoid loading the entire file into memory.
    The lines parameter is capped at MAX_LOG_LINES.
    """
    lines = min(max(1, lines), MAX_LOG_LINES)

    if not LOG_FILE.exists():
        return ["No logs available yet."]
    try:
        file_size = LOG_FILE.stat().st_size
        if file_size == 0:
            return ["Log file is empty."]

        # Read at most MAX_LOG_READ_BYTES from the end of the file
        read_size = min(file_size, MAX_LOG_READ_BYTES)
        with open(LOG_FILE, "rb") as f:
            f.seek(max(0, file_size - read_size))
            chunk = f.read(read_size)

        all_lines = chunk.decode("utf-8", errors="replace").splitlines()
        return [line.rstrip() for line in all_lines[-lines:]]
    except Exception as e:
        return [f"Error reading logs: {e}"]


# =============================================================================
# Atomic File Writes
# =============================================================================

def atomic_write_json(path: Path, data: dict):
    """
    Write JSON data to a file atomically via write-to-tempfile-then-rename.
    Prevents partial/corrupt reads from concurrent writers or readers.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, str(path))
    except BaseException:
        # Clean up temp file on failure
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


# =============================================================================
# Authentication Middleware
# =============================================================================

# Global auth token - set via --token CLI arg or PERSONA_STREAM_TOKEN env var
_auth_token: Optional[str] = None


def _check_auth(request: Request):
    """
    Validate bearer token if authentication is enabled.
    Raises HTTPException(401) if the token is missing or invalid.
    """
    if _auth_token is None:
        return  # Auth disabled

    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
    else:
        token = request.query_params.get("token", "")

    if token != _auth_token:
        raise HTTPException(status_code=401, detail="Unauthorized")


# =============================================================================
# Input Validation
# =============================================================================

# Allowed ranges for voice settings
VOICE_SETTING_RANGES = {
    "pitch_shift": {"type": (int, float), "min": -24, "max": 24},
    "noise_gate": {"type": (bool,)},
    "noise_gate_threshold": {"type": (int, float), "min": -80, "max": 0},
    "formant_shift": {"type": (int, float), "min": -10, "max": 10},
}


def validate_voice_settings(payload: dict) -> dict:
    """
    Validate and sanitize voice settings payload.
    Returns a dict of validated settings or raises HTTPException on invalid input.
    """
    validated = {}
    for key in ["pitch_shift", "noise_gate", "noise_gate_threshold", "formant_shift"]:
        if key not in payload:
            continue
        value = payload[key]
        spec = VOICE_SETTING_RANGES[key]

        # Type check
        if not isinstance(value, spec["type"]):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid type for '{key}': expected {[t.__name__ for t in spec['type']]}, got {type(value).__name__}",
            )

        # Range check (for numeric types)
        if "min" in spec:
            if value < spec["min"] or value > spec["max"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"Value for '{key}' out of range [{spec['min']}, {spec['max']}]: {value}",
                )

        validated[key] = value
    return validated


# =============================================================================
# Persona Validation Helpers
# =============================================================================

def _persona_has_assets(preset_dir: Path) -> bool:
    """Check if a persona preset directory contains at least one usable asset (face or voice)."""
    if not preset_dir.is_dir():
        return False

    # Check for face images
    face_exts = (".jpg", ".jpeg", ".png", ".webp")
    for f in preset_dir.iterdir():
        if f.is_file() and f.suffix.lower() in face_exts:
            return True

    # Check for voice models
    voice_exts = (".pth", ".pt", ".onnx")
    for f in preset_dir.iterdir():
        if f.is_file() and f.suffix.lower() in voice_exts:
            return True

    return False


# =============================================================================
# FastAPI Application
# =============================================================================

app = FastAPI(
    title="Persona Stream Control Panel",
    description="Web-based management interface for the Persona Stream pipeline",
    version="1.0.0",
)

# Global state reference
_state_file: Path = STATE_FILE


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Apply bearer token authentication to all /api/ endpoints."""
    if request.url.path.startswith("/api/"):
        _check_auth(request)
    response = await call_next(request)
    return response


@app.get("/", response_class=HTMLResponse)
async def serve_index():
    """Serve the main control panel HTML page."""
    index_path = WEB_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path, media_type="text/html")
    return HTMLResponse(content="<h1>Web panel files not found</h1>", status_code=404)


@app.get("/api/status")
async def get_status():
    """Get current pipeline status and component health."""
    state = load_state(_state_file)
    state.available_personas = get_available_personas()
    state.uptime_seconds = time.time() - state.start_time
    return asdict(state)


@app.post("/api/persona/switch")
async def switch_persona(payload: dict):
    """Switch to a different persona preset."""
    name = payload.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="Missing 'name' field")

    # Sanitize the name to prevent path traversal
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(status_code=400, detail="Invalid persona name")

    preset_dir = PROJECT_ROOT / "personas" / "presets" / name
    if not preset_dir.exists():
        raise HTTPException(status_code=404, detail=f"Persona preset '{name}' not found")

    # Validate that the preset contains usable assets (face or voice files)
    if not _persona_has_assets(preset_dir):
        raise HTTPException(
            status_code=400,
            detail=f"Persona preset '{name}' contains no usable face or voice assets",
        )

    # Write reload trigger for the pipeline components (atomic write)
    trigger = {
        "action": "switch_persona",
        "name": name,
        "timestamp": time.time(),
    }
    trigger_file = PROJECT_ROOT / ".persona-reload.json"
    atomic_write_json(trigger_file, trigger)

    # Update state
    state = load_state(_state_file)
    state.active_persona = name
    save_state(state, _state_file)

    logger.info(f"Persona switch requested: {name}")
    return {"status": "ok", "persona": name}


@app.post("/api/components/{name}/toggle")
async def toggle_component(name: str, payload: dict):
    """Toggle a pipeline component on or off."""
    valid_components = ["face_swap", "voice_transform", "obs", "multistream"]
    if name not in valid_components:
        raise HTTPException(status_code=400, detail=f"Unknown component: {name}")

    enable = payload.get("enable", True)

    # Write command trigger for orchestrator (atomic write)
    trigger = {
        "action": "toggle_component",
        "component": name,
        "enable": enable,
        "timestamp": time.time(),
    }
    trigger_file = PROJECT_ROOT / ".component-command.json"
    atomic_write_json(trigger_file, trigger)

    # Update state
    state = load_state(_state_file)
    if name in state.components:
        state.components[name]["running"] = enable
    save_state(state, _state_file)

    action = "enabled" if enable else "disabled"
    logger.info(f"Component {name} {action}")
    return {"status": "ok", "component": name, "enabled": enable}


@app.post("/api/voice/settings")
async def update_voice_settings(payload: dict):
    """Update voice transformation settings (pitch, noise gate, etc.)."""
    # Validate input types and ranges
    validated = validate_voice_settings(payload)

    if not validated:
        raise HTTPException(status_code=400, detail="No valid voice settings provided")

    state = load_state(_state_file)

    # Update only validated fields
    for key, value in validated.items():
        state.voice_settings[key] = value

    save_state(state, _state_file)

    # Write voice settings trigger for voice_transform.py to pick up (atomic write)
    trigger = {
        "action": "update_voice_settings",
        "settings": state.voice_settings,
        "timestamp": time.time(),
    }
    trigger_file = PROJECT_ROOT / ".voice-settings.json"
    atomic_write_json(trigger_file, trigger)

    logger.info(f"Voice settings updated: {state.voice_settings}")
    return {"status": "ok", "settings": state.voice_settings}


@app.post("/api/stream/{platform}/{action}")
async def control_stream(platform: str, action: str):
    """Start or stop streaming to a specific platform."""
    valid_platforms = ["twitch", "youtube", "tiktok", "kick"]
    valid_actions = ["start", "stop"]

    if platform not in valid_platforms:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {platform}")
    if action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Invalid action: {action}")

    # Write stream command trigger (atomic write)
    trigger = {
        "action": f"stream_{action}",
        "platform": platform,
        "timestamp": time.time(),
    }
    trigger_file = PROJECT_ROOT / ".stream-command.json"
    atomic_write_json(trigger_file, trigger)

    # Update state
    state = load_state(_state_file)
    if platform in state.platforms:
        state.platforms[platform]["live"] = (action == "start")
        state.platforms[platform]["enabled"] = True
    save_state(state, _state_file)

    logger.info(f"Stream {action} requested for {platform}")
    return {"status": "ok", "platform": platform, "action": action}


@app.get("/api/logs")
async def get_logs(lines: int = 100):
    """Get recent log lines from the orchestrator."""
    log_lines = get_recent_logs(lines)
    return {"logs": log_lines}


# =============================================================================
# Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Persona Stream — Web Control Panel"
    )
    parser.add_argument(
        "--port", type=int, default=8080,
        help="Port to serve the web panel on (default: 8080)"
    )
    parser.add_argument(
        "--host", default="127.0.0.1",
        help="Host to bind to (default: 127.0.0.1; use 0.0.0.0 to expose on LAN)"
    )
    parser.add_argument(
        "--token", default=None,
        help="Bearer token for API authentication (or set PERSONA_STREAM_TOKEN env var)"
    )
    parser.add_argument(
        "--state-file", default=str(STATE_FILE),
        help="Path to shared state JSON file"
    )
    parser.add_argument(
        "--log-level", default="info",
        choices=["debug", "info", "warning", "error"],
        help="Logging level (default: info)"
    )
    args = parser.parse_args()

    # Configure logging
    logger.remove()
    logger.add(sys.stderr, level=args.log_level.upper(),
               format="<green>{time:HH:mm:ss}</green> | <level>{message}</level>")
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    logger.add(str(log_dir / "web_panel.log"), level="DEBUG", rotation="10 MB")

    # Set auth token (CLI arg takes priority over env var)
    global _auth_token
    _auth_token = args.token or os.environ.get("PERSONA_STREAM_TOKEN")
    if _auth_token:
        logger.info("API authentication enabled (bearer token required)")
    else:
        logger.warning("No auth token set - API endpoints are unprotected. "
                       "Use --token or PERSONA_STREAM_TOKEN env var for production.")

    # Set state file path
    global _state_file
    _state_file = Path(args.state_file)

    # Initialize state
    state = PipelineState()
    state.available_personas = get_available_personas()
    save_state(state, _state_file)

    logger.info(f"Starting Persona Stream Web Panel on http://{args.host}:{args.port}")
    logger.info(f"State file: {_state_file}")

    # Run the server
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        access_log=False,
    )


if __name__ == "__main__":
    main()
