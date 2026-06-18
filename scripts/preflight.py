"""
Pre-Stream Validation Script — Checks all components before going live
========================================================================
Validates GPU, persona files, virtual devices, OBS connectivity, stream keys,
FFmpeg availability, and disk space. Outputs a summary table with pass/fail/warn.

Usage:
    python scripts/preflight.py
    python scripts/preflight.py --config config/face-swap.yaml
    python scripts/preflight.py --json
"""

import os
import sys
import shutil
import signal
import argparse
import subprocess
import json as json_module
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, List

import yaml
from loguru import logger

# Conditional imports
try:
    import torch
except ImportError:
    torch = None

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
except ImportError:
    Console = None
    Table = None
    Panel = None

try:
    import insightface
except ImportError:
    insightface = None

try:
    import cv2
except ImportError:
    cv2 = None


# =============================================================================
# Constants
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Minimum VRAM in GB for comfortable operation
MIN_VRAM_GB = 6.0
# Minimum disk space for logs in GB
MIN_DISK_GB = 1.0


# =============================================================================
# Check Results
# =============================================================================

@dataclass
class CheckResult:
    """Result of a single pre-flight check."""
    name: str
    status: str  # "pass", "fail", "warn"
    detail: str = ""


# =============================================================================
# Individual Checks
# =============================================================================

def check_gpu() -> CheckResult:
    """Check GPU availability and VRAM."""
    if torch is None:
        return CheckResult(
            name="GPU (PyTorch)",
            status="fail",
            detail="PyTorch not installed",
        )

    if not torch.cuda.is_available():
        return CheckResult(
            name="GPU (CUDA)",
            status="fail",
            detail="No CUDA-capable GPU detected",
        )

    try:
        device_name = torch.cuda.get_device_name(0)
        free_mem, total_mem = torch.cuda.mem_get_info(0)
        free_gb = free_mem / (1024**3)
        total_gb = total_mem / (1024**3)

        if free_gb < MIN_VRAM_GB:
            return CheckResult(
                name="GPU VRAM",
                status="warn",
                detail=f"{device_name} - {free_gb:.1f}/{total_gb:.1f} GB free (recommend {MIN_VRAM_GB}+ GB)",
            )

        return CheckResult(
            name="GPU",
            status="pass",
            detail=f"{device_name} - {free_gb:.1f}/{total_gb:.1f} GB free",
        )
    except Exception as e:
        return CheckResult(
            name="GPU",
            status="warn",
            detail=f"CUDA available but info query failed: {e}",
        )


def check_persona_face() -> CheckResult:
    """Check persona face image exists and contains a detectable face."""
    face_path = PROJECT_ROOT / "personas" / "active" / "face.jpg"

    if not face_path.exists():
        return CheckResult(
            name="Persona Face",
            status="fail",
            detail=f"Not found: {face_path.relative_to(PROJECT_ROOT)}",
        )

    # Try to detect a face in the image
    if insightface is not None and cv2 is not None:
        try:
            img = cv2.imread(str(face_path))
            if img is None:
                return CheckResult(
                    name="Persona Face",
                    status="fail",
                    detail="Image file exists but could not be read",
                )

            from insightface.app import FaceAnalysis
            app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=-1, det_size=(640, 640))
            faces = app.get(img)

            if not faces:
                return CheckResult(
                    name="Persona Face",
                    status="warn",
                    detail="Image exists but no face detected - use a clear front-facing photo",
                )

            return CheckResult(
                name="Persona Face",
                status="pass",
                detail=f"Detected {len(faces)} face(s) in image",
            )
        except Exception as e:
            # If face detection fails, just confirm file exists
            return CheckResult(
                name="Persona Face",
                status="pass",
                detail=f"File exists (face detection skipped: {e})",
            )
    else:
        return CheckResult(
            name="Persona Face",
            status="pass",
            detail="File exists (insightface not available for face detection)",
        )


def check_voice_model() -> CheckResult:
    """Check voice model file exists and is loadable."""
    voice_path = PROJECT_ROOT / "personas" / "active" / "voice.pth"

    if not voice_path.exists():
        return CheckResult(
            name="Voice Model",
            status="warn",
            detail=f"Not found: {voice_path.relative_to(PROJECT_ROOT)} (voice transform will be skipped)",
        )

    if torch is not None:
        try:
            # Try to load the model file (just check it's a valid PyTorch file)
            torch.load(str(voice_path), map_location="cpu", weights_only=False)
            return CheckResult(
                name="Voice Model",
                status="pass",
                detail=f"Loadable: {voice_path.relative_to(PROJECT_ROOT)}",
            )
        except Exception as e:
            return CheckResult(
                name="Voice Model",
                status="warn",
                detail=f"File exists but failed to load: {e}",
            )
    else:
        # Can't validate without torch, but file exists
        file_size_mb = voice_path.stat().st_size / (1024 * 1024)
        return CheckResult(
            name="Voice Model",
            status="pass",
            detail=f"File exists ({file_size_mb:.1f} MB, PyTorch not available for validation)",
        )


def check_virtual_camera() -> CheckResult:
    """Check virtual camera device exists."""
    if sys.platform == "linux":
        # Check for v4l2loopback device
        video_dev = Path("/dev/video10")
        if video_dev.exists():
            return CheckResult(
                name="Virtual Camera",
                status="pass",
                detail="/dev/video10 (v4l2loopback)",
            )

        # Check if any v4l2loopback device exists
        video_devices = list(Path("/dev").glob("video*"))
        if video_devices:
            return CheckResult(
                name="Virtual Camera",
                status="warn",
                detail=f"v4l2loopback at /dev/video10 not found, but {len(video_devices)} video device(s) exist",
            )

        return CheckResult(
            name="Virtual Camera",
            status="fail",
            detail="No v4l2loopback device - run: sudo modprobe v4l2loopback",
        )

    elif sys.platform == "win32":
        # Check for OBS Virtual Camera via registry or device enumeration
        # This is best-effort on Windows
        return CheckResult(
            name="Virtual Camera",
            status="warn",
            detail="Install OBS Virtual Camera plugin (cannot auto-detect on Windows)",
        )

    elif sys.platform == "darwin":
        return CheckResult(
            name="Virtual Camera",
            status="warn",
            detail="Use OBS Virtual Camera on macOS",
        )

    return CheckResult(
        name="Virtual Camera",
        status="warn",
        detail=f"Platform check not implemented for {sys.platform}",
    )


def check_virtual_audio() -> CheckResult:
    """Check virtual audio sink exists."""
    if sys.platform == "linux":
        # Check PulseAudio/PipeWire virtual sinks
        try:
            result = subprocess.run(
                ["pactl", "list", "sinks", "short"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                sinks = result.stdout.strip()
                if "persona" in sinks.lower() or "virtual" in sinks.lower():
                    return CheckResult(
                        name="Virtual Audio Sink",
                        status="pass",
                        detail="Virtual audio sink detected",
                    )
                else:
                    return CheckResult(
                        name="Virtual Audio Sink",
                        status="warn",
                        detail="PulseAudio active but no virtual sink found - run setup script",
                    )
            else:
                return CheckResult(
                    name="Virtual Audio Sink",
                    status="fail",
                    detail="pactl not available - PulseAudio/PipeWire not running",
                )
        except FileNotFoundError:
            return CheckResult(
                name="Virtual Audio Sink",
                status="fail",
                detail="pactl not found - install PulseAudio/PipeWire",
            )
        except subprocess.TimeoutExpired:
            return CheckResult(
                name="Virtual Audio Sink",
                status="warn",
                detail="pactl timed out",
            )
    elif sys.platform == "win32":
        return CheckResult(
            name="Virtual Audio Sink",
            status="warn",
            detail="Check VB-Audio Virtual Cable is installed (cannot auto-detect)",
        )
    else:
        return CheckResult(
            name="Virtual Audio Sink",
            status="warn",
            detail=f"Audio sink check not implemented for {sys.platform}",
        )


def check_obs_websocket() -> CheckResult:
    """Check OBS is reachable via WebSocket."""
    try:
        import obsws_python as obsws
    except ImportError:
        return CheckResult(
            name="OBS WebSocket",
            status="warn",
            detail="obsws-python not installed - OBS integration unavailable",
        )

    # Load OBS config for connection details
    obs_host = "localhost"
    obs_port = 4455
    obs_password = ""

    obs_config_path = PROJECT_ROOT / "config" / "obs-scenes.json"
    if obs_config_path.exists():
        try:
            with open(obs_config_path) as f:
                obs_config = json_module.load(f)
            connection = obs_config.get("connection", {})
            obs_host = connection.get("host", obs_host)
            obs_port = connection.get("port", obs_port)
            obs_password = connection.get("password", obs_password)
        except Exception:
            pass

    try:
        client = obsws.ReqClient(host=obs_host, port=obs_port, password=obs_password, timeout=3)
        version = client.get_version()
        client.disconnect()
        return CheckResult(
            name="OBS WebSocket",
            status="pass",
            detail=f"Connected to OBS {version.obs_version} (ws v{version.obs_web_socket_version})",
        )
    except Exception as e:
        return CheckResult(
            name="OBS WebSocket",
            status="warn",
            detail=f"Cannot connect to OBS ({obs_host}:{obs_port}): {e}",
        )


def check_stream_keys() -> CheckResult:
    """Check stream keys are configured."""
    keys_path = PROJECT_ROOT / "config" / "stream-keys.env"

    if not keys_path.exists():
        return CheckResult(
            name="Stream Keys",
            status="fail",
            detail="config/stream-keys.env not found - copy from stream-keys.example.env",
        )

    # Check if file has any non-empty, non-comment lines
    try:
        with open(keys_path) as f:
            lines = [
                line.strip()
                for line in f
                if line.strip() and not line.strip().startswith("#")
            ]

        configured = [l for l in lines if "=" in l and not l.split("=", 1)[1].strip().startswith("your_")]
        if not configured:
            return CheckResult(
                name="Stream Keys",
                status="warn",
                detail="File exists but no keys appear to be configured",
            )

        return CheckResult(
            name="Stream Keys",
            status="pass",
            detail=f"{len(configured)} platform key(s) configured",
        )
    except Exception as e:
        return CheckResult(
            name="Stream Keys",
            status="warn",
            detail=f"Error reading stream keys: {e}",
        )


def check_ffmpeg() -> CheckResult:
    """Check FFmpeg is in PATH."""
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path is None:
        return CheckResult(
            name="FFmpeg",
            status="fail",
            detail="ffmpeg not found in PATH - required for streaming",
        )

    # Get version
    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        first_line = result.stdout.split("\n")[0] if result.stdout else "unknown version"
        return CheckResult(
            name="FFmpeg",
            status="pass",
            detail=first_line,
        )
    except Exception:
        return CheckResult(
            name="FFmpeg",
            status="pass",
            detail=f"Found at {ffmpeg_path}",
        )


def check_disk_space() -> CheckResult:
    """Check sufficient disk space for logs."""
    logs_dir = PROJECT_ROOT / "logs"
    check_path = logs_dir if logs_dir.exists() else PROJECT_ROOT

    try:
        usage = shutil.disk_usage(str(check_path))
        free_gb = usage.free / (1024**3)

        if free_gb < MIN_DISK_GB:
            return CheckResult(
                name="Disk Space",
                status="fail",
                detail=f"Only {free_gb:.1f} GB free (need {MIN_DISK_GB}+ GB for logs)",
            )

        return CheckResult(
            name="Disk Space",
            status="pass",
            detail=f"{free_gb:.1f} GB free",
        )
    except Exception as e:
        return CheckResult(
            name="Disk Space",
            status="warn",
            detail=f"Could not check disk space: {e}",
        )


# =============================================================================
# Report
# =============================================================================

def print_report(results: List[CheckResult], use_json: bool = False):
    """Print the pre-flight check report."""
    if use_json:
        output = [
            {"name": r.name, "status": r.status, "detail": r.detail}
            for r in results
        ]
        print(json_module.dumps(output, indent=2))
        return

    passes = sum(1 for r in results if r.status == "pass")
    warns = sum(1 for r in results if r.status == "warn")
    fails = sum(1 for r in results if r.status == "fail")

    if Console and Table:
        console = Console()
        console.print("")
        console.print(Panel(
            "[bold cyan]PERSONA STREAM[/bold cyan] - Pre-flight Validation",
            border_style="cyan",
        ))

        table = Table(show_header=True, header_style="bold")
        table.add_column("Check", style="white", min_width=20)
        table.add_column("Status", justify="center", min_width=6)
        table.add_column("Detail", style="dim")

        for r in results:
            if r.status == "pass":
                status_str = "[green]PASS[/green]"
            elif r.status == "warn":
                status_str = "[yellow]WARN[/yellow]"
            else:
                status_str = "[red]FAIL[/red]"

            table.add_row(r.name, status_str, r.detail)

        console.print(table)
        console.print("")

        summary = f"  [green]{passes} passed[/green]"
        if warns:
            summary += f", [yellow]{warns} warnings[/yellow]"
        if fails:
            summary += f", [red]{fails} failed[/red]"
        console.print(summary)
        console.print("")

        if fails > 0:
            console.print("[red]Some critical checks failed. Fix them before streaming.[/red]")
        elif warns > 0:
            console.print("[yellow]Some warnings detected. Streaming may work with reduced functionality.[/yellow]")
        else:
            console.print("[green]All checks passed! Ready to stream.[/green]")
        console.print("")
    else:
        print("")
        print("=" * 60)
        print("  PERSONA STREAM - Pre-flight Validation")
        print("=" * 60)
        print("")

        for r in results:
            status_str = r.status.upper().ljust(4)
            print(f"  [{status_str}] {r.name}: {r.detail}")

        print("")
        print(f"  Summary: {passes} passed, {warns} warnings, {fails} failed")
        print("")

        if fails > 0:
            print("  Some critical checks failed. Fix them before streaming.")
        elif warns > 0:
            print("  Some warnings detected. Streaming may work with reduced functionality.")
        else:
            print("  All checks passed! Ready to stream.")
        print("")


# =============================================================================
# Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Pre-stream validation - checks all components before going live",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with error code if any check fails (ignores warnings)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to face-swap config YAML (for device paths)",
    )
    args = parser.parse_args()

    # Configure logging
    logger.remove()
    if not args.json:
        logger.add(sys.stderr, level="WARNING", format="<level>{message}</level>")

    # Run all checks
    results: List[CheckResult] = []

    results.append(check_gpu())
    results.append(check_persona_face())
    results.append(check_voice_model())
    results.append(check_virtual_camera())
    results.append(check_virtual_audio())
    results.append(check_obs_websocket())
    results.append(check_stream_keys())
    results.append(check_ffmpeg())
    results.append(check_disk_space())

    # Print report
    print_report(results, use_json=args.json)

    # Exit code
    fails = sum(1 for r in results if r.status == "fail")
    if args.strict and fails > 0:
        sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
