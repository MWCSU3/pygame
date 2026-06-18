"""
Persona Stream Launcher — Cross-platform Python launcher
==========================================================
Mirrors the functionality of launch.sh for Windows/cross-platform use.
Performs pre-flight checks, activates virtual environment if present,
and launches the orchestrator with all CLI arguments passed through.

Referenced by scripts/setup-windows.ps1.

Usage:
    python scripts/launch.py
    python scripts/launch.py --no-voice
    python scripts/launch.py --platforms twitch tiktok youtube
"""

import os
import sys
import signal
import shutil
import argparse
import subprocess
from pathlib import Path

from loguru import logger

# Conditional imports
try:
    import torch
except ImportError:
    torch = None

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
except ImportError:
    Console = None
    Panel = None
    Table = None


# =============================================================================
# Constants
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# =============================================================================
# Pre-flight Checks
# =============================================================================

def check_persona_files() -> bool:
    """Check that persona face image exists."""
    face_path = PROJECT_ROOT / "personas" / "active" / "face.jpg"
    if not face_path.exists():
        logger.warning(
            f"No persona face found at {face_path.relative_to(PROJECT_ROOT)}"
        )
        logger.warning(
            "Place a target face image there before starting face swap."
        )
        return False
    return True


def check_stream_keys() -> bool:
    """Check that stream keys are configured."""
    keys_path = PROJECT_ROOT / "config" / "stream-keys.env"
    example_path = PROJECT_ROOT / "config" / "stream-keys.example.env"
    if not keys_path.exists():
        logger.warning("No stream keys found.")
        logger.warning(
            f"Copy {example_path.relative_to(PROJECT_ROOT)} -> "
            f"{keys_path.relative_to(PROJECT_ROOT)} and fill in your platform stream keys."
        )
        return False
    return True


def check_gpu() -> dict:
    """Detect GPU availability via torch.cuda.is_available()."""
    info = {"available": False, "name": "N/A", "vram_free": "N/A"}

    if torch is None:
        logger.warning("PyTorch not installed - cannot detect GPU")
        return info

    if torch.cuda.is_available():
        info["available"] = True
        try:
            info["name"] = torch.cuda.get_device_name(0)
            free_mem = torch.cuda.mem_get_info(0)[0]
            info["vram_free"] = f"{free_mem / (1024**3):.1f} GB"
        except Exception as e:
            logger.debug(f"GPU info query failed: {e}")
            info["name"] = "CUDA device detected"
    else:
        logger.warning("No NVIDIA GPU detected - performance will be limited")

    return info


def activate_venv() -> bool:
    """Activate .venv if it exists (modifies PATH for child processes)."""
    venv_path = PROJECT_ROOT / ".venv"
    if not venv_path.exists():
        return False

    if sys.platform == "win32":
        scripts_dir = venv_path / "Scripts"
        python_path = scripts_dir / "python.exe"
    else:
        scripts_dir = venv_path / "bin"
        python_path = scripts_dir / "python"

    if python_path.exists():
        # Prepend venv to PATH for subprocess calls
        os.environ["PATH"] = str(scripts_dir) + os.pathsep + os.environ.get("PATH", "")
        os.environ["VIRTUAL_ENV"] = str(venv_path)
        logger.info(f"Activated virtual environment: {venv_path}")
        return True

    return False


# =============================================================================
# Display
# =============================================================================

def print_banner():
    """Print the pre-flight banner."""
    if Console and Panel:
        console = Console()
        console.print(Panel(
            "[bold cyan]PERSONA STREAM[/bold cyan] - Pre-flight Checks",
            border_style="cyan",
        ))
    else:
        print("")
        print("+" + "-" * 41 + "+")
        print("|      PERSONA STREAM - Pre-flight        |")
        print("+" + "-" * 41 + "+")
        print("")


def print_status(label: str, ok: bool, detail: str = ""):
    """Print a status line."""
    if Console:
        console = Console()
        icon = "[green]OK[/green]" if ok else "[yellow]WARN[/yellow]"
        msg = f"  {icon}  {label}"
        if detail:
            msg += f" ({detail})"
        console.print(msg)
    else:
        icon = "OK" if ok else "WARN"
        msg = f"  [{icon}] {label}"
        if detail:
            msg += f" ({detail})"
        print(msg)


# =============================================================================
# Main
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Persona Stream Launcher - cross-platform pipeline starter",
        epilog="All additional arguments are passed through to the orchestrator.",
    )
    parser.add_argument(
        "--skip-checks",
        action="store_true",
        help="Skip pre-flight checks and launch immediately",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run pre-flight checks only, do not launch orchestrator",
    )

    # Parse known args; everything else goes to the orchestrator
    args, orchestrator_args = parser.parse_known_args()

    # Configure logging
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{message}</level>")

    # Ensure logs directory exists
    logs_dir = PROJECT_ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    # Activate virtual environment
    activate_venv()

    # Pre-flight checks
    if not args.skip_checks:
        print_banner()

        persona_ok = check_persona_files()
        print_status("Persona face image", persona_ok)

        keys_ok = check_stream_keys()
        print_status("Stream keys", keys_ok)

        gpu_info = check_gpu()
        print_status(
            "GPU",
            gpu_info["available"],
            detail=gpu_info["name"] if gpu_info["available"] else "CPU-only mode",
        )

        # Check ffmpeg
        ffmpeg_ok = shutil.which("ffmpeg") is not None
        print_status("FFmpeg", ffmpeg_ok)

        print("")

    if args.dry_run:
        logger.info("Dry run complete - not launching orchestrator.")
        sys.exit(0)

    # Launch orchestrator
    orchestrator_path = PROJECT_ROOT / "scripts" / "orchestrator.py"
    if not orchestrator_path.exists():
        logger.error(f"Orchestrator not found at: {orchestrator_path}")
        sys.exit(1)

    logger.info("Starting orchestrator...")

    # Determine Python executable
    python_exe = sys.executable

    cmd = [python_exe, str(orchestrator_path)] + orchestrator_args
    logger.debug(f"Command: {' '.join(cmd)}")

    # Replace current process (exec) on Unix, or run subprocess on Windows
    if sys.platform != "win32":
        os.execv(python_exe, cmd)
    else:
        # On Windows, os.execv behavior is different; use subprocess
        try:
            result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
            sys.exit(result.returncode)
        except KeyboardInterrupt:
            logger.info("Interrupted by user")
            sys.exit(130)


if __name__ == "__main__":
    main()
