"""
Persona Stream Orchestrator — Master controller for all pipeline components
============================================================================
Manages the lifecycle of:
  - Face swap pipeline (face_swap.py)
  - Voice transform pipeline (voice_transform.py)
  - Virtual device setup (v4l2loopback, PulseAudio)
  - OBS Studio connection and scene management
  - Multi-platform streaming (FFmpeg relay)
  - Health monitoring and auto-recovery

Usage:
    python scripts/orchestrator.py
    python scripts/orchestrator.py --no-voice
    python scripts/orchestrator.py --no-obs --platforms twitch tiktok
"""

import os
import sys
import time
import signal
import subprocess
import threading
import argparse
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Dict, List
from enum import Enum

import yaml
from loguru import logger
from dotenv import load_dotenv

try:
    import psutil
except ImportError:
    psutil = None

try:
    import obsws_python as obsws
except ImportError:
    obsws = None



# =============================================================================
# Constants & State
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ComponentState(Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    ERROR = "error"
    RESTARTING = "restarting"


@dataclass
class ComponentStatus:
    """Tracks the state of a pipeline component."""
    name: str
    state: ComponentState = ComponentState.STOPPED
    process: Optional[subprocess.Popen] = None
    pid: Optional[int] = None
    restart_count: int = 0
    max_restarts: int = 5
    last_error: str = ""
    started_at: Optional[float] = None


@dataclass
class OrchestratorConfig:
    """Master configuration for the orchestrator."""
    # Component toggles
    enable_face_swap: bool = True
    enable_voice: bool = True
    enable_obs: bool = True
    enable_multistream: bool = True

    # Paths
    face_swap_config: str = "config/face-swap.yaml"
    voice_config: str = "config/voice.yaml"
    multistream_config: str = "config/multistream.yaml"
    stream_keys_env: str = "config/stream-keys.env"

    # OBS WebSocket
    obs_host: str = "localhost"
    obs_port: int = 4455
    obs_password: str = ""

    # Health monitoring
    health_check_interval: int = 10
    auto_restart: bool = True

    # Web control panel
    enable_web_panel: bool = False
    web_panel_port: int = 8080
    web_panel_host: str = "127.0.0.1"

    # Platforms to stream to
    platforms: List[str] = field(default_factory=lambda: ["twitch"])



# =============================================================================
# Virtual Device Manager
# =============================================================================

class VirtualDeviceManager:
    """Sets up and tears down virtual camera and audio devices."""

    def __init__(self):
        self.virtual_cam_loaded = False
        self.virtual_audio_loaded = False

    def setup_virtual_camera(self) -> bool:
        """Load v4l2loopback kernel module for virtual camera."""
        if sys.platform != "linux":
            logger.info("Virtual camera: using OBS Virtual Camera (Windows/macOS)")
            return True

        try:
            # Check if already loaded
            result = subprocess.run(
                ["lsmod"], capture_output=True, text=True
            )
            if "v4l2loopback" in result.stdout:
                logger.info("✓ v4l2loopback already loaded")
                self.virtual_cam_loaded = True
                return True

            # Load module
            logger.info("Loading v4l2loopback kernel module...")
            subprocess.run(
                ["sudo", "modprobe", "v4l2loopback",
                 "devices=1", "video_nr=10",
                 'card_label="PersonaStream"', "exclusive_caps=1"],
                check=True, capture_output=True
            )
            self.virtual_cam_loaded = True
            logger.info("✓ Virtual camera at /dev/video10")
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to load v4l2loopback: {e.stderr}")
            return False
        except FileNotFoundError:
            logger.warning("sudo not available — virtual camera may not work")
            return False

    def setup_virtual_audio(self) -> bool:
        """Create PulseAudio virtual sink for voice output."""
        if sys.platform != "linux":
            logger.info("Virtual audio: ensure VB-CABLE is installed (Windows)")
            return True

        try:
            # Check if sink already exists
            result = subprocess.run(
                ["pactl", "list", "short", "sinks"],
                capture_output=True, text=True
            )
            if "PersonaVoice" in result.stdout:
                logger.info("✓ PersonaVoice sink already exists")
                self.virtual_audio_loaded = True
                return True

            # Create null sink
            subprocess.run(
                ["pactl", "load-module", "module-null-sink",
                 "sink_name=PersonaVoice",
                 'sink_properties=device.description="PersonaStream_Voice"'],
                check=True, capture_output=True
            )

            # Create virtual source from sink monitor
            subprocess.run(
                ["pactl", "load-module", "module-virtual-source",
                 "source_name=PersonaVoiceSrc",
                 "master=PersonaVoice.monitor",
                 'source_properties=device.description="PersonaStream_VoiceSource"'],
                check=True, capture_output=True
            )

            self.virtual_audio_loaded = True
            logger.info("✓ Virtual audio devices created")
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to create virtual audio: {e}")
            return False
        except FileNotFoundError:
            logger.warning("pactl not found — PulseAudio may not be installed")
            return False

    def cleanup(self):
        """Remove virtual devices on shutdown (optional)."""
        # Usually we leave them running for the session
        logger.debug("Virtual devices left active for session")



# =============================================================================
# OBS Controller
# =============================================================================

class OBSController:
    """Manages OBS Studio via WebSocket protocol."""

    def __init__(self, host: str, port: int, password: str):
        self.host = host
        self.port = port
        self.password = password
        self.client = None
        self.connected = False

    def connect(self) -> bool:
        """Connect to OBS WebSocket server."""
        if obsws is None:
            logger.warning("obsws-python not installed — OBS control disabled")
            return False

        try:
            self.client = obsws.ReqClient(
                host=self.host,
                port=self.port,
                password=self.password,
                timeout=5,
            )
            self.connected = True
            version = self.client.get_version()
            logger.info(f"✓ Connected to OBS {version.obs_version} (WebSocket {version.obs_web_socket_version})")
            return True
        except Exception as e:
            logger.warning(f"Cannot connect to OBS: {e}")
            logger.warning("Ensure OBS is running with WebSocket server enabled (Tools → WebSocket Server Settings)")
            self.connected = False
            return False

    def set_scene(self, scene_name: str):
        """Switch to a specific OBS scene."""
        if not self.connected:
            return
        try:
            self.client.set_current_program_scene(scene_name)
            logger.info(f"OBS: Switched to scene '{scene_name}'")
        except Exception as e:
            logger.warning(f"OBS scene switch failed: {e}")

    def start_streaming(self):
        """Start OBS streaming output."""
        if not self.connected:
            return
        try:
            self.client.start_stream()
            logger.info("OBS: Streaming started")
        except Exception as e:
            logger.warning(f"OBS start stream failed: {e}")

    def stop_streaming(self):
        """Stop OBS streaming output."""
        if not self.connected:
            return
        try:
            self.client.stop_stream()
            logger.info("OBS: Streaming stopped")
        except Exception as e:
            logger.debug(f"OBS stop stream: {e}")

    def start_virtual_camera(self):
        """Start OBS virtual camera output."""
        if not self.connected:
            return
        try:
            self.client.start_virtual_cam()
            logger.info("OBS: Virtual camera started")
        except Exception as e:
            logger.debug(f"OBS virtual cam: {e}")

    def get_stream_status(self) -> dict:
        """Get current streaming status from OBS."""
        if not self.connected:
            return {"active": False}
        try:
            status = self.client.get_stream_status()
            return {
                "active": status.output_active,
                "bytes": getattr(status, "output_bytes", 0),
                "duration": getattr(status, "output_duration", 0),
                "dropped_frames": getattr(status, "output_skipped_frames", 0),
                "total_frames": getattr(status, "output_total_frames", 0),
            }
        except Exception:
            return {"active": False}

    def disconnect(self):
        """Disconnect from OBS."""
        self.connected = False
        self.client = None



# =============================================================================
# Multi-Platform Streamer (FFmpeg Relay)
# =============================================================================

class MultiPlatformStreamer:
    """
    Manages FFmpeg processes that relay the stream to multiple platforms.
    OBS streams to a local RTMP endpoint, FFmpeg copies to each platform.
    """

    def __init__(self, config_path: str, keys_env_path: str):
        self.config_path = config_path
        self.keys_env_path = keys_env_path
        self.processes: Dict[str, subprocess.Popen] = {}
        self.config = {}

    def load_config(self) -> bool:
        """Load multistream configuration and stream keys."""
        # Load stream keys from .env
        keys_path = PROJECT_ROOT / self.keys_env_path
        if keys_path.exists():
            load_dotenv(keys_path)
            logger.info(f"✓ Stream keys loaded from {keys_path}")
        else:
            logger.warning(f"Stream keys not found: {keys_path}")
            logger.warning("Copy config/stream-keys.example.env → config/stream-keys.env")

        # Load multistream config
        config_path = PROJECT_ROOT / self.config_path
        if config_path.exists():
            with open(config_path) as f:
                self.config = yaml.safe_load(f) or {}
            return True
        else:
            logger.warning(f"Multistream config not found: {config_path}")
            return False

    def start_relay(self, platforms: List[str]) -> Dict[str, bool]:
        """Start FFmpeg relay processes for each enabled platform."""
        results = {}
        platform_configs = self.config.get("platforms", {})

        for platform in platforms:
            if platform not in platform_configs:
                logger.warning(f"Platform '{platform}' not in config, skipping")
                results[platform] = False
                continue

            pconfig = platform_configs[platform]
            if not pconfig.get("enabled", False):
                logger.info(f"Platform '{platform}' is disabled in config")
                results[platform] = False
                continue

            # Get stream key and URL from environment
            key_env = f"{platform.upper()}_STREAM_KEY"
            url_env = f"{platform.upper()}_INGEST_URL"
            stream_key = os.environ.get(key_env, "")
            ingest_url = os.environ.get(url_env, "")

            if not stream_key or not ingest_url:
                logger.warning(f"Missing {key_env} or {url_env} — skipping {platform}")
                results[platform] = False
                continue

            # Build FFmpeg command
            full_url = f"{ingest_url}/{stream_key}"
            success = self._start_ffmpeg_relay(platform, full_url)
            results[platform] = success

        return results

    def _start_ffmpeg_relay(self, platform: str, rtmp_url: str) -> bool:
        """Start a single FFmpeg relay process for one platform."""
        encoding = self.config.get("encoding", {})
        video = encoding.get("video", {})
        audio = encoding.get("audio", {})

        # Get local relay endpoint
        relay_config = self.config.get("ffmpeg_relay", {})
        local_endpoint = relay_config.get("local_endpoint", "rtmp://127.0.0.1:1935/live/stream")

        # FFmpeg command: read from local RTMP, copy to platform
        cmd = [
            "ffmpeg",
            "-hide_banner", "-loglevel", "warning",
            "-i", local_endpoint,
            "-c:v", "copy",       # No re-encoding (OBS already encoded)
            "-c:a", "copy",
            "-f", "flv",
            rtmp_url,
        ]

        try:
            log_path = PROJECT_ROOT / "logs" / f"ffmpeg-{platform}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_file = open(log_path, "w")

            proc = subprocess.Popen(
                cmd,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                cwd=str(PROJECT_ROOT),
            )
            self.processes[platform] = proc
            logger.info(f"✓ FFmpeg relay started for {platform} (PID: {proc.pid})")
            return True
        except Exception as e:
            logger.error(f"Failed to start FFmpeg relay for {platform}: {e}")
            return False

    def stop_all(self):
        """Stop all FFmpeg relay processes."""
        for platform, proc in self.processes.items():
            try:
                proc.terminate()
                proc.wait(timeout=5)
                logger.info(f"FFmpeg relay stopped: {platform}")
            except subprocess.TimeoutExpired:
                proc.kill()
                logger.warning(f"FFmpeg relay killed: {platform}")
            except Exception:
                pass
        self.processes.clear()

    def check_health(self) -> Dict[str, bool]:
        """Check if all relay processes are still running."""
        health = {}
        for platform, proc in self.processes.items():
            health[platform] = proc.poll() is None  # None = still running
        return health



# =============================================================================
# Main Orchestrator
# =============================================================================

class Orchestrator:
    """
    Master orchestrator that coordinates all pipeline components.
    Handles startup sequencing, health monitoring, and graceful shutdown.
    """

    def __init__(self, config: OrchestratorConfig):
        self.config = config
        self.running = False
        self.components: Dict[str, ComponentStatus] = {}
        self.device_manager = VirtualDeviceManager()
        self.obs_controller: Optional[OBSController] = None
        self.multistreamer: Optional[MultiPlatformStreamer] = None
        self.health_thread: Optional[threading.Thread] = None

    def start(self):
        """Start all components in the correct order."""
        logger.info("=" * 60)
        logger.info("  PERSONA STREAM — Orchestrator Starting")
        logger.info("=" * 60)
        logger.info("")

        # Register signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        self.running = True

        # Step 1: Set up virtual devices
        logger.info("[1/5] Setting up virtual devices...")
        self.device_manager.setup_virtual_camera()
        self.device_manager.setup_virtual_audio()
        time.sleep(1)

        # Step 2: Start face swap pipeline
        if self.config.enable_face_swap:
            logger.info("[2/5] Starting face swap pipeline...")
            self._start_component("face_swap", [
                sys.executable, str(PROJECT_ROOT / "scripts" / "face_swap.py"),
                "--config", str(PROJECT_ROOT / self.config.face_swap_config),
            ])
            time.sleep(2)  # Give it time to load models
        else:
            logger.info("[2/5] Face swap: DISABLED")

        # Step 3: Start voice transform pipeline
        if self.config.enable_voice:
            logger.info("[3/5] Starting voice transform pipeline...")
            self._start_component("voice_transform", [
                sys.executable, str(PROJECT_ROOT / "scripts" / "voice_transform.py"),
                "--config", str(PROJECT_ROOT / self.config.voice_config),
            ])
            time.sleep(1)
        else:
            logger.info("[3/5] Voice transform: DISABLED")

        # Step 4: Connect to OBS
        if self.config.enable_obs:
            logger.info("[4/5] Connecting to OBS Studio...")
            self.obs_controller = OBSController(
                host=self.config.obs_host,
                port=self.config.obs_port,
                password=self.config.obs_password,
            )
            if self.obs_controller.connect():
                self.obs_controller.set_scene("Main - Persona Live")
            else:
                logger.warning("  OBS not connected — start OBS manually and restart orchestrator")
        else:
            logger.info("[4/5] OBS control: DISABLED")

        # Step 5: Start multi-platform streaming
        if self.config.enable_multistream:
            logger.info("[5/5] Starting multi-platform relay...")
            self.multistreamer = MultiPlatformStreamer(
                config_path=self.config.multistream_config,
                keys_env_path=self.config.stream_keys_env,
            )
            self.multistreamer.load_config()
            results = self.multistreamer.start_relay(self.config.platforms)
            for platform, success in results.items():
                status = "✓" if success else "✗"
                logger.info(f"  {status} {platform}")
        else:
            logger.info("[5/5] Multi-platform streaming: DISABLED")

        # Start health monitoring
        self.health_thread = threading.Thread(target=self._health_monitor, daemon=True)
        self.health_thread.start()

        # Optional: Start web control panel
        if self.config.enable_web_panel:
            logger.info("[+] Starting web control panel...")
            self._start_component("web_panel", [
                sys.executable, str(PROJECT_ROOT / "scripts" / "web_panel.py"),
                "--port", str(self.config.web_panel_port),
                "--host", self.config.web_panel_host,
            ])
            logger.info(f"  Web panel: http://{self.config.web_panel_host}:{self.config.web_panel_port}")

        logger.info("")
        logger.info("=" * 60)
        logger.info("  ✓ PERSONA STREAM IS LIVE")
        logger.info("=" * 60)
        logger.info("")
        logger.info("  Press Ctrl+C to stop all components")
        logger.info("")

        # Main loop — wait for shutdown
        self._main_loop()

    def _start_component(self, name: str, cmd: List[str]) -> bool:
        """Start a subprocess component with monitoring."""
        status = ComponentStatus(name=name)
        status.state = ComponentState.STARTING

        try:
            log_path = PROJECT_ROOT / "logs" / f"{name}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_file = open(log_path, "w")

            proc = subprocess.Popen(
                cmd,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                cwd=str(PROJECT_ROOT),
            )
            status.process = proc
            status.pid = proc.pid
            status.state = ComponentState.RUNNING
            status.started_at = time.time()
            self.components[name] = status
            logger.info(f"  ✓ {name} started (PID: {proc.pid})")
            return True
        except Exception as e:
            status.state = ComponentState.ERROR
            status.last_error = str(e)
            self.components[name] = status
            logger.error(f"  ✗ Failed to start {name}: {e}")
            return False

    def _health_monitor(self):
        """Background thread that monitors component health."""
        while self.running:
            time.sleep(self.config.health_check_interval)
            if not self.running:
                break

            # Check subprocess components
            for name, status in self.components.items():
                if status.state != ComponentState.RUNNING:
                    continue
                if status.process and status.process.poll() is not None:
                    # Process died
                    exit_code = status.process.returncode
                    logger.warning(f"Component '{name}' died (exit code: {exit_code})")
                    status.state = ComponentState.ERROR
                    status.last_error = f"Exit code: {exit_code}"

                    # Auto-restart if enabled
                    if self.config.auto_restart and status.restart_count < status.max_restarts:
                        self._restart_component(name)

            # Check FFmpeg relays
            if self.multistreamer:
                health = self.multistreamer.check_health()
                for platform, alive in health.items():
                    if not alive:
                        logger.warning(f"FFmpeg relay died: {platform}")

            # Check OBS stream status
            if self.obs_controller and self.obs_controller.connected:
                obs_status = self.obs_controller.get_stream_status()
                if obs_status.get("active"):
                    dropped = obs_status.get("dropped_frames", 0)
                    total = obs_status.get("total_frames", 1)
                    drop_pct = (dropped / total * 100) if total > 0 else 0
                    if drop_pct > 5:
                        logger.warning(f"OBS dropping frames: {drop_pct:.1f}%")

    def _restart_component(self, name: str):
        """Attempt to restart a failed component."""
        status = self.components.get(name)
        if not status:
            return

        status.restart_count += 1
        status.state = ComponentState.RESTARTING
        logger.info(f"Restarting {name} (attempt {status.restart_count}/{status.max_restarts})...")

        # Kill old process if still hanging
        if status.process:
            try:
                status.process.kill()
                status.process.wait(timeout=5)
            except Exception:
                pass

        time.sleep(2)

        # Rebuild the command based on component name
        if name == "face_swap":
            cmd = [
                sys.executable, str(PROJECT_ROOT / "scripts" / "face_swap.py"),
                "--config", str(PROJECT_ROOT / self.config.face_swap_config),
            ]
        elif name == "voice_transform":
            cmd = [
                sys.executable, str(PROJECT_ROOT / "scripts" / "voice_transform.py"),
                "--config", str(PROJECT_ROOT / self.config.voice_config),
            ]
        elif name == "web_panel":
            cmd = [
                sys.executable, str(PROJECT_ROOT / "scripts" / "web_panel.py"),
                "--port", str(self.config.web_panel_port),
            ]
        else:
            logger.error(f"Don't know how to restart: {name}")
            return

        # Re-launch
        try:
            log_path = PROJECT_ROOT / "logs" / f"{name}.log"
            log_file = open(log_path, "a")
            proc = subprocess.Popen(
                cmd, stdout=log_file, stderr=subprocess.STDOUT, cwd=str(PROJECT_ROOT),
            )
            status.process = proc
            status.pid = proc.pid
            status.state = ComponentState.RUNNING
            status.started_at = time.time()
            logger.info(f"  ✓ {name} restarted (PID: {proc.pid})")
        except Exception as e:
            status.state = ComponentState.ERROR
            status.last_error = str(e)
            logger.error(f"  ✗ Restart failed for {name}: {e}")

    def _main_loop(self):
        """Main loop — keeps orchestrator alive until shutdown signal."""
        while self.running:
            try:
                time.sleep(1)
            except KeyboardInterrupt:
                break

        self._shutdown()

    def _shutdown(self):
        """Graceful shutdown of all components."""
        logger.info("")
        logger.info("=" * 60)
        logger.info("  Shutting down Persona Stream...")
        logger.info("=" * 60)
        self.running = False

        # Stop OBS streaming
        if self.obs_controller:
            self.obs_controller.stop_streaming()
            self.obs_controller.disconnect()

        # Stop FFmpeg relays
        if self.multistreamer:
            self.multistreamer.stop_all()

        # Stop subprocess components
        for name, status in self.components.items():
            if status.process and status.process.poll() is None:
                logger.info(f"  Stopping {name} (PID: {status.pid})...")
                status.process.terminate()
                try:
                    status.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    status.process.kill()
                    logger.warning(f"  Force-killed {name}")

        # Cleanup virtual devices
        self.device_manager.cleanup()

        logger.info("")
        logger.info("  ✓ All components stopped. Goodbye!")
        logger.info("")

    def _signal_handler(self, signum, frame):
        """Handle shutdown signals."""
        logger.info(f"\nReceived signal {signum}")
        self.running = False



# =============================================================================
# Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Persona Stream — Master Orchestrator")
    parser.add_argument("--no-face", action="store_true", help="Disable face swap")
    parser.add_argument("--no-voice", action="store_true", help="Disable voice transform")
    parser.add_argument("--no-obs", action="store_true", help="Disable OBS integration")
    parser.add_argument("--no-stream", action="store_true", help="Disable multi-platform streaming")
    parser.add_argument("--platforms", nargs="+", default=["twitch"],
                        help="Platforms to stream to (default: twitch)")
    parser.add_argument("--obs-host", default="localhost", help="OBS WebSocket host")
    parser.add_argument("--obs-port", type=int, default=4455, help="OBS WebSocket port")
    parser.add_argument("--obs-password", default="", help="OBS WebSocket password")
    parser.add_argument("--web-panel", action="store_true",
                        help="Launch the web control panel on port 8080")
    parser.add_argument("--web-panel-port", type=int, default=8080,
                        help="Port for web control panel (default: 8080)")
    parser.add_argument("--web-panel-host", default="127.0.0.1",
                        help="Host for web control panel (default: 127.0.0.1)")
    parser.add_argument("--face-config", default="config/face-swap.yaml",
                        help="Face swap config path")
    parser.add_argument("--voice-config", default="config/voice.yaml",
                        help="Voice transform config path")
    args = parser.parse_args()

    # Configure logging
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> | <level>{message}</level>")
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    logger.add(str(log_dir / "orchestrator.log"), level="DEBUG", rotation="10 MB")

    # Build config from CLI args
    config = OrchestratorConfig(
        enable_face_swap=not args.no_face,
        enable_voice=not args.no_voice,
        enable_obs=not args.no_obs,
        enable_multistream=not args.no_stream,
        enable_web_panel=args.web_panel,
        web_panel_port=args.web_panel_port,
        web_panel_host=args.web_panel_host,
        face_swap_config=args.face_config,
        voice_config=args.voice_config,
        obs_host=args.obs_host,
        obs_port=args.obs_port,
        obs_password=args.obs_password,
        platforms=args.platforms,
    )

    # Launch orchestrator
    orchestrator = Orchestrator(config)
    orchestrator.start()


if __name__ == "__main__":
    main()
