"""
Persona Hot-Swap Utility — Change personas mid-stream
=======================================================
Swaps the active persona (face + voice) without stopping the pipeline.
Uses file-based IPC: writes a reload trigger that running pipelines detect.

Usage:
    python scripts/persona_swap.py --name anime_girl
    python scripts/persona_swap.py --face /path/to/face.jpg --voice /path/to/voice.pth
    python scripts/persona_swap.py --list
"""

import os
import sys
import json
import time
import signal
import shutil
import tempfile
import argparse
from pathlib import Path
from dataclasses import dataclass
from typing import Optional, List

import yaml
from loguru import logger

try:
    from rich.console import Console
    from rich.table import Table
except ImportError:
    Console = None
    Table = None


# =============================================================================
# Constants
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PRESETS_DIR = PROJECT_ROOT / "personas" / "presets"
ACTIVE_DIR = PROJECT_ROOT / "personas" / "active"
RELOAD_TRIGGER_FILE = PROJECT_ROOT / ".persona-reload.json"


# =============================================================================
# Persona Management
# =============================================================================

def list_presets() -> List[str]:
    """Enumerate available persona presets in personas/presets/."""
    if not PRESETS_DIR.exists():
        return []

    presets = []
    for entry in sorted(PRESETS_DIR.iterdir()):
        if entry.is_dir():
            presets.append(entry.name)
    return presets


def print_presets(presets: List[str]):
    """Display available presets."""
    if not presets:
        logger.info("No persona presets found.")
        logger.info(f"Create presets in: {PRESETS_DIR.relative_to(PROJECT_ROOT)}/")
        logger.info("Each preset directory should contain face.jpg and/or voice.pth")
        return

    if Console and Table:
        console = Console()
        table = Table(title="Available Persona Presets")
        table.add_column("Name", style="cyan")
        table.add_column("Face", style="green")
        table.add_column("Voice", style="green")

        for name in presets:
            preset_dir = PRESETS_DIR / name
            has_face = "yes" if _find_face_file(preset_dir) else "no"
            has_voice = "yes" if _find_voice_file(preset_dir) else "no"
            table.add_row(name, has_face, has_voice)

        console.print(table)
    else:
        print("\nAvailable Persona Presets:")
        print("-" * 40)
        for name in presets:
            preset_dir = PRESETS_DIR / name
            has_face = "face" if _find_face_file(preset_dir) else "    "
            has_voice = "voice" if _find_voice_file(preset_dir) else "     "
            print(f"  {name:<20} [{has_face}] [{has_voice}]")
        print("")


def _find_face_file(directory: Path) -> Optional[Path]:
    """Find a face image file in the directory."""
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        candidate = directory / f"face{ext}"
        if candidate.exists():
            return candidate
    # Also check for any image file named with 'face' in it
    for f in directory.iterdir():
        if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            if "face" in f.stem.lower():
                return f
    return None


def _find_voice_file(directory: Path) -> Optional[Path]:
    """Find a voice model file in the directory."""
    for ext in (".pth", ".pt", ".onnx"):
        candidate = directory / f"voice{ext}"
        if candidate.exists():
            return candidate
    # Also check for any model file named with 'voice' in it
    for f in directory.iterdir():
        if f.is_file() and f.suffix.lower() in (".pth", ".pt", ".onnx"):
            if "voice" in f.stem.lower():
                return f
    return None


def swap_from_preset(name: str) -> bool:
    """
    Load a persona preset by name.
    Copies face and voice files from personas/presets/<name>/ to personas/active/.
    """
    preset_dir = PRESETS_DIR / name
    if not preset_dir.exists():
        logger.error(f"Preset not found: {name}")
        logger.error(f"Available presets: {', '.join(list_presets()) or 'none'}")
        return False

    logger.info(f"Loading persona preset: {name}")

    # Ensure active directory exists
    ACTIVE_DIR.mkdir(parents=True, exist_ok=True)

    swapped_face = False
    swapped_voice = False

    # Copy face file
    face_file = _find_face_file(preset_dir)
    if face_file:
        dest = ACTIVE_DIR / "face.jpg"
        shutil.copy2(face_file, dest)
        logger.info(f"  Face: {face_file.name} -> personas/active/face.jpg")
        swapped_face = True
    else:
        logger.warning(f"  No face image found in preset '{name}'")

    # Copy voice file
    voice_file = _find_voice_file(preset_dir)
    if voice_file:
        dest = ACTIVE_DIR / "voice.pth"
        shutil.copy2(voice_file, dest)
        logger.info(f"  Voice: {voice_file.name} -> personas/active/voice.pth")
        swapped_voice = True

        # Also copy index file if present
        index_file = preset_dir / "voice.index"
        if index_file.exists():
            shutil.copy2(index_file, ACTIVE_DIR / "voice.index")
            logger.info("  Voice index: voice.index -> personas/active/voice.index")
    else:
        logger.warning(f"  No voice model found in preset '{name}'")

    if not swapped_face and not swapped_voice:
        logger.error(f"Preset '{name}' contains no usable files")
        return False

    return True


def swap_from_files(face_path: Optional[str], voice_path: Optional[str]) -> bool:
    """
    Ad-hoc persona swap from explicit file paths.
    Copies the provided face/voice files into personas/active/.
    """
    ACTIVE_DIR.mkdir(parents=True, exist_ok=True)

    if face_path:
        src = Path(face_path)
        if not src.exists():
            logger.error(f"Face file not found: {face_path}")
            return False
        dest = ACTIVE_DIR / "face.jpg"
        shutil.copy2(src, dest)
        logger.info(f"  Face: {src.name} -> personas/active/face.jpg")

    if voice_path:
        src = Path(voice_path)
        if not src.exists():
            logger.error(f"Voice file not found: {voice_path}")
            return False
        dest = ACTIVE_DIR / "voice.pth"
        shutil.copy2(src, dest)
        logger.info(f"  Voice: {src.name} -> personas/active/voice.pth")

    if not face_path and not voice_path:
        logger.error("Must provide at least --face or --voice")
        return False

    return True


# =============================================================================
# IPC - Reload Trigger
# =============================================================================

def _atomic_write_json(path: Path, data: dict):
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
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def send_reload_signal(face_changed: bool, voice_changed: bool):
    """
    Notify running pipelines to reload their models.

    Strategy:
    1. Write a JSON trigger file (.persona-reload.json) that running pipelines
       watch via watchdog or periodic file stat.
    2. On Linux/macOS, also attempt to send SIGHUP to running pipeline processes.
    """
    # Write trigger file (cross-platform, primary mechanism)
    # Uses atomic write-via-rename to prevent corrupt reads from race conditions
    trigger_data = {
        "timestamp": time.time(),
        "face_changed": face_changed,
        "voice_changed": voice_changed,
        "active_dir": str(ACTIVE_DIR),
    }

    try:
        _atomic_write_json(RELOAD_TRIGGER_FILE, trigger_data)
        logger.info(f"Reload trigger written: {RELOAD_TRIGGER_FILE.name}")
    except OSError as e:
        logger.error(f"Failed to write reload trigger: {e}")

    # On Unix, also try SIGHUP to running pipelines
    if sys.platform != "win32":
        _send_sighup_to_pipelines()


def _send_sighup_to_pipelines():
    """Send SIGHUP to running face_swap.py and voice_transform.py processes."""
    try:
        import psutil
    except ImportError:
        logger.debug("psutil not available - skipping SIGHUP signal")
        return

    targets = ("face_swap.py", "voice_transform.py")
    signaled = 0

    try:
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmdline = proc.info.get("cmdline") or []
                cmd_str = " ".join(cmdline)
                for target in targets:
                    if target in cmd_str:
                        os.kill(proc.info["pid"], signal.SIGHUP)
                        logger.info(f"  Sent SIGHUP to {target} (PID {proc.info['pid']})")
                        signaled += 1
                        break
            except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
                continue
    except Exception as e:
        logger.debug(f"SIGHUP delivery error: {e}")

    if signaled == 0:
        logger.info("  No running pipelines found for SIGHUP (using file trigger only)")


# =============================================================================
# Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Persona Hot-Swap Utility - change personas mid-stream",
    )

    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--name",
        metavar="PRESET",
        help="Load a named preset from personas/presets/<name>/",
    )
    group.add_argument(
        "--list",
        action="store_true",
        help="List available persona presets",
    )

    parser.add_argument(
        "--face",
        metavar="PATH",
        help="Path to face image (for ad-hoc swap)",
    )
    parser.add_argument(
        "--voice",
        metavar="PATH",
        help="Path to voice model .pth file (for ad-hoc swap)",
    )
    parser.add_argument(
        "--no-signal",
        action="store_true",
        help="Do not send reload signal to running pipelines",
    )

    args = parser.parse_args()

    # Configure logging
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{message}</level>")

    # List mode
    if args.list:
        presets = list_presets()
        print_presets(presets)
        sys.exit(0)

    # Swap mode
    face_changed = False
    voice_changed = False

    if args.name:
        # Preset-based swap
        success = swap_from_preset(args.name)
        if not success:
            sys.exit(1)
        # Determine what changed by checking preset contents
        preset_dir = PRESETS_DIR / args.name
        face_changed = _find_face_file(preset_dir) is not None
        voice_changed = _find_voice_file(preset_dir) is not None
    elif args.face or args.voice:
        # Ad-hoc swap
        success = swap_from_files(args.face, args.voice)
        if not success:
            sys.exit(1)
        face_changed = args.face is not None
        voice_changed = args.voice is not None
    else:
        parser.print_help()
        sys.exit(1)

    # Send reload signal
    if not args.no_signal:
        send_reload_signal(face_changed, voice_changed)

    logger.info("Persona swap complete!")


if __name__ == "__main__":
    main()
