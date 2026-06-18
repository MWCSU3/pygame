"""
Voice Transformation Pipeline — Real-time voice conversion using RVC
=====================================================================
Captures microphone audio, applies AI voice conversion (RVC) or pitch shifting,
and outputs transformed audio to a virtual audio device. Runs as a standalone
process managed by the orchestrator.

Usage:
    python scripts/voice_transform.py --config config/voice.yaml
    python scripts/voice_transform.py --model personas/active/voice.pth --pitch -2
"""

import sys
import time
import signal
import argparse
import threading
import queue
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

import numpy as np
import yaml
from loguru import logger

# Conditional imports
try:
    import sounddevice as sd
except ImportError:
    sd = None
    logger.error("sounddevice not installed — audio pipeline will not function")

try:
    import torch
except ImportError:
    torch = None
    logger.warning("PyTorch not installed — RVC voice conversion unavailable")

try:
    import librosa
except ImportError:
    librosa = None
    logger.warning("librosa not installed — some audio processing features unavailable")

try:
    from scipy.signal import butter, lfilter, sosfilt
    from scipy.signal import resample as scipy_resample
except ImportError:
    butter = lfilter = sosfilt = scipy_resample = None
    logger.warning("scipy not installed — audio filtering unavailable")


# =============================================================================
# Configuration
# =============================================================================

@dataclass
class VoiceConfig:
    """Runtime configuration loaded from voice.yaml."""
    # Engine
    backend: str = "rvc"
    device: str = "cuda"

    # Audio input
    input_device: str = "default"
    sample_rate: int = 48000
    channels: int = 1
    buffer_size: int = 1024

    # Audio output
    output_device: str = "PersonaVoice"
    output_sample_rate: int = 48000
    output_channels: int = 1

    # RVC settings
    model_path: str = "personas/active/voice.pth"
    index_path: str = "personas/active/voice.index"
    index_ratio: float = 0.75
    pitch_shift: int = 0
    f0_method: str = "rmvpe"
    filter_radius: int = 3
    resample_rate: int = 0
    rms_mix_rate: float = 0.25
    protect: float = 0.33

    # Pitch shift (simple mode)
    pitch_semitones: int = -4
    formant_ratio: float = 0.85

    # Noise gate
    noise_gate_enabled: bool = True
    noise_gate_threshold_db: float = -40
    noise_gate_attack_ms: float = 5
    noise_gate_release_ms: float = 150

    # Latency
    target_latency_ms: int = 100
    chunk_ms: int = 40
    lookahead_ms: int = 20

    # Monitoring
    local_monitor: bool = False
    local_monitor_device: str = "default"
    local_monitor_volume: float = 0.3

    @classmethod
    def from_yaml(cls, path: str) -> "VoiceConfig":
        """Load configuration from YAML file."""
        config = cls()
        yaml_path = Path(path)
        if not yaml_path.exists():
            logger.warning(f"Config not found: {path}, using defaults")
            return config

        with open(yaml_path) as f:
            data = yaml.safe_load(f)

        if not data:
            return config

        engine = data.get("engine", {})
        config.backend = engine.get("backend", config.backend)
        config.device = engine.get("device", config.device)

        ai = data.get("audio_input", {})
        config.input_device = ai.get("device", config.input_device)
        config.sample_rate = ai.get("sample_rate", config.sample_rate)
        config.channels = ai.get("channels", config.channels)
        config.buffer_size = ai.get("buffer_size", config.buffer_size)

        ao = data.get("audio_output", {})
        config.output_device = ao.get("device", config.output_device)
        config.output_sample_rate = ao.get("sample_rate", config.output_sample_rate)
        config.output_channels = ao.get("channels", config.output_channels)

        rvc = data.get("rvc", {})
        config.model_path = rvc.get("model_path", config.model_path)
        config.index_path = rvc.get("index_path", config.index_path)
        config.index_ratio = rvc.get("index_ratio", config.index_ratio)
        config.pitch_shift = rvc.get("pitch_shift", config.pitch_shift)
        config.f0_method = rvc.get("f0_method", config.f0_method)
        config.filter_radius = rvc.get("filter_radius", config.filter_radius)
        config.resample_rate = rvc.get("resample_rate", config.resample_rate)
        config.rms_mix_rate = rvc.get("rms_mix_rate", config.rms_mix_rate)
        config.protect = rvc.get("protect", config.protect)

        ps = data.get("pitch_shift", {})
        config.pitch_semitones = ps.get("semitones", config.pitch_semitones)
        config.formant_ratio = ps.get("formant_ratio", config.formant_ratio)

        ng = data.get("noise_gate", {})
        config.noise_gate_enabled = ng.get("enabled", config.noise_gate_enabled)
        config.noise_gate_threshold_db = ng.get("threshold_db", config.noise_gate_threshold_db)
        config.noise_gate_attack_ms = ng.get("attack_ms", config.noise_gate_attack_ms)
        config.noise_gate_release_ms = ng.get("release_ms", config.noise_gate_release_ms)

        lat = data.get("latency", {})
        config.target_latency_ms = lat.get("target_ms", config.target_latency_ms)
        config.chunk_ms = lat.get("chunk_ms", config.chunk_ms)
        config.lookahead_ms = lat.get("lookahead_ms", config.lookahead_ms)

        mon = data.get("monitoring", {})
        config.local_monitor = mon.get("local_monitor", config.local_monitor)
        config.local_monitor_device = mon.get("local_monitor_device", config.local_monitor_device)
        config.local_monitor_volume = mon.get("local_monitor_volume", config.local_monitor_volume)

        return config


# =============================================================================
# Noise Gate
# =============================================================================

class NoiseGate:
    """
    Simple noise gate that mutes audio below a threshold.
    Includes attack/release smoothing to avoid clicking.
    """

    def __init__(self, threshold_db: float, attack_ms: float, release_ms: float, sample_rate: int):
        self.threshold = 10 ** (threshold_db / 20.0)
        self.attack_coeff = self._time_to_coeff(attack_ms, sample_rate)
        self.release_coeff = self._time_to_coeff(release_ms, sample_rate)
        self.envelope = 0.0
        self.gate_open = False

    @staticmethod
    def _time_to_coeff(time_ms: float, sample_rate: int) -> float:
        if time_ms <= 0:
            return 1.0
        samples = (time_ms / 1000.0) * sample_rate
        return 1.0 - np.exp(-1.0 / samples) if samples > 0 else 1.0

    def process(self, audio: np.ndarray) -> np.ndarray:
        """Apply noise gate to audio buffer."""
        output = np.zeros_like(audio)
        for i in range(len(audio)):
            level = abs(audio[i])

            # Envelope follower
            if level > self.envelope:
                self.envelope += self.attack_coeff * (level - self.envelope)
            else:
                self.envelope += self.release_coeff * (level - self.envelope)

            # Gate decision
            if self.envelope >= self.threshold:
                self.gate_open = True
                output[i] = audio[i]
            else:
                self.gate_open = False
                output[i] = audio[i] * (self.envelope / self.threshold) if self.threshold > 0 else 0

        return output


# =============================================================================
# Voice Transformation Engines
# =============================================================================

class PitchShiftEngine:
    """
    Simple pitch/formant shifting using phase vocoder or resampling.
    Lightweight — works on CPU with minimal latency.
    """

    def __init__(self, semitones: int, formant_ratio: float, sample_rate: int):
        self.semitones = semitones
        self.formant_ratio = formant_ratio
        self.sample_rate = sample_rate
        self.pitch_factor = 2.0 ** (semitones / 12.0)
        logger.info(f"PitchShift: {semitones} semitones, formant ratio: {formant_ratio}")

    def process(self, audio: np.ndarray) -> np.ndarray:
        """Apply pitch shift to audio chunk."""
        if self.semitones == 0 and self.formant_ratio == 1.0:
            return audio

        if librosa is None:
            # Fallback: simple resampling (changes pitch but also speed)
            return self._resample_shift(audio)

        try:
            # Use librosa for proper pitch shifting
            shifted = librosa.effects.pitch_shift(
                audio.astype(np.float32),
                sr=self.sample_rate,
                n_steps=self.semitones,
            )
            return shifted
        except Exception as e:
            logger.debug(f"Pitch shift failed: {e}")
            return audio

    def _resample_shift(self, audio: np.ndarray) -> np.ndarray:
        """Simple resample-based pitch shift (changes duration too)."""
        if scipy_resample is None:
            return audio
        n_samples = int(len(audio) / self.pitch_factor)
        shifted = scipy_resample(audio, n_samples)
        # Pad or trim to original length
        if len(shifted) < len(audio):
            shifted = np.pad(shifted, (0, len(audio) - len(shifted)))
        else:
            shifted = shifted[:len(audio)]
        return shifted


class RVCEngine:
    """
    RVC (Retrieval-based Voice Conversion) engine.
    Provides high-quality AI voice cloning in real-time.
    Requires a trained voice model (.pth) and optional index file.
    """

    def __init__(self, config: VoiceConfig):
        self.config = config
        self.model = None
        self.index = None
        self.hubert_model = None
        self.is_loaded = False
        self._processing_lock = threading.Lock()

    def initialize(self) -> bool:
        """Load RVC model and prepare for inference."""
        if torch is None:
            logger.error("PyTorch not available — cannot use RVC engine")
            return False

        model_path = Path(self.config.model_path)
        if not model_path.exists():
            logger.error(f"RVC model not found: {model_path}")
            logger.error("Train a voice model first — see docs/VOICE-TRAINING.md")
            return False

        try:
            device = self.config.device
            if device == "cuda" and not torch.cuda.is_available():
                logger.warning("CUDA not available, falling back to CPU")
                device = "cpu"

            logger.info(f"Loading RVC model: {model_path}")
            logger.info(f"Device: {device}")

            # Load the model checkpoint
            checkpoint = torch.load(str(model_path), map_location=device)

            # Extract model configuration
            if "config" in checkpoint:
                self.model_config = checkpoint["config"]
            else:
                logger.warning("No config in checkpoint, using defaults")
                self.model_config = {}

            # Load the synthesis model
            # Note: Full RVC model loading requires the RVC codebase
            # This is a simplified interface — the actual inference delegates
            # to the RVC library installed in third-party/RVC
            self._setup_rvc_inference(checkpoint, device)

            # Load index file if available
            index_path = Path(self.config.index_path)
            if index_path.exists():
                logger.info(f"Loading voice index: {index_path}")
                try:
                    import faiss
                    self.index = faiss.read_index(str(index_path))
                    logger.info("✓ Voice index loaded")
                except ImportError:
                    logger.warning("faiss not installed — index-based retrieval disabled")

            self.is_loaded = True
            logger.info("✓ RVC model loaded successfully")
            return True

        except Exception as e:
            logger.error(f"Failed to load RVC model: {e}")
            return False

    def _setup_rvc_inference(self, checkpoint: dict, device: str):
        """
        Set up the RVC inference pipeline.
        This integrates with the full RVC codebase in third-party/RVC.
        """
        # Add RVC to path for imports
        rvc_path = Path("third-party/RVC")
        if rvc_path.exists():
            sys.path.insert(0, str(rvc_path))

        try:
            # Try to import RVC's inference modules
            from infer.modules.vc.modules import VC
            self.vc = VC()
            self.vc.get_vc(str(self.config.model_path))
            logger.info("✓ RVC inference module loaded")
        except ImportError:
            logger.warning("RVC inference modules not found — using simplified pipeline")
            self.vc = None
            # Store model weights for simplified inference
            self.model_weights = checkpoint
            self.device = device

    def process(self, audio: np.ndarray) -> np.ndarray:
        """
        Apply RVC voice conversion to audio chunk.
        Thread-safe — uses a lock to prevent concurrent inference.
        """
        if not self.is_loaded:
            return audio

        with self._processing_lock:
            try:
                if self.vc is not None:
                    # Use full RVC pipeline
                    return self._rvc_full_inference(audio)
                else:
                    # Simplified inference
                    return self._simplified_inference(audio)
            except Exception as e:
                logger.debug(f"RVC inference failed: {e}")
                return audio

    def _rvc_full_inference(self, audio: np.ndarray) -> np.ndarray:
        """Full RVC inference using the RVC library."""
        try:
            # RVC expects specific format
            audio_16k = librosa.resample(
                audio.astype(np.float32),
                orig_sr=self.config.sample_rate,
                target_sr=16000,
            )

            # Run inference
            result = self.vc.vc_single(
                sid=0,
                input_audio=audio_16k,
                f0_up_key=self.config.pitch_shift,
                f0_method=self.config.f0_method,
                index_file=str(self.config.index_path) if Path(self.config.index_path).exists() else "",
                index_rate=self.config.index_ratio,
                filter_radius=self.config.filter_radius,
                resample_sr=self.config.resample_rate,
                rms_mix_rate=self.config.rms_mix_rate,
                protect=self.config.protect,
            )

            # Resample back to output rate
            if result is not None:
                output = librosa.resample(
                    result.astype(np.float32),
                    orig_sr=16000,
                    target_sr=self.config.output_sample_rate,
                )
                # Match length to input
                if len(output) > len(audio):
                    output = output[:len(audio)]
                elif len(output) < len(audio):
                    output = np.pad(output, (0, len(audio) - len(output)))
                return output

            return audio
        except Exception as e:
            logger.debug(f"Full RVC inference error: {e}")
            return audio

    def _simplified_inference(self, audio: np.ndarray) -> np.ndarray:
        """
        Simplified inference when full RVC library isn't available.
        Falls back to basic pitch shifting.
        """
        # Without the full RVC pipeline, use pitch shifting as approximation
        if librosa is not None:
            return librosa.effects.pitch_shift(
                audio.astype(np.float32),
                sr=self.config.sample_rate,
                n_steps=self.config.pitch_shift,
            )
        return audio


# =============================================================================
# Audio Pipeline
# =============================================================================

class AudioPipeline:
    """
    Manages the full audio pipeline:
    microphone → noise gate → voice transform → virtual audio output
    """

    def __init__(self, config: VoiceConfig):
        self.config = config
        self.running = False
        self.audio_queue = queue.Queue(maxsize=100)
        self.output_queue = queue.Queue(maxsize=100)
        self.engine = None
        self.noise_gate = None
        self.input_stream = None
        self.output_stream = None
        self.monitor_stream = None
        self.stats = {"processed_chunks": 0, "dropped_chunks": 0, "avg_latency_ms": 0.0}
        self._latencies = []

    def start(self):
        """Initialize and run the audio pipeline."""
        logger.info("=" * 60)
        logger.info("  Voice Transform Pipeline — Starting")
        logger.info("=" * 60)

        if sd is None:
            logger.error("sounddevice not available — cannot start audio pipeline")
            sys.exit(1)

        # Initialize voice engine
        self._init_engine()

        # Initialize noise gate
        if self.config.noise_gate_enabled:
            self.noise_gate = NoiseGate(
                threshold_db=self.config.noise_gate_threshold_db,
                attack_ms=self.config.noise_gate_attack_ms,
                release_ms=self.config.noise_gate_release_ms,
                sample_rate=self.config.sample_rate,
            )
            logger.info("✓ Noise gate enabled")

        # Start audio streams
        self.running = True
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        self._start_streams()

        # Processing loop
        logger.info("✓ Voice pipeline running — press Ctrl+C to stop")
        self._processing_loop()

    def _init_engine(self):
        """Initialize the voice transformation engine."""
        if self.config.backend == "rvc":
            self.engine = RVCEngine(self.config)
            if not self.engine.initialize():
                logger.warning("RVC initialization failed — falling back to pitch shift")
                self.engine = PitchShiftEngine(
                    semitones=self.config.pitch_semitones,
                    formant_ratio=self.config.formant_ratio,
                    sample_rate=self.config.sample_rate,
                )
        elif self.config.backend == "pitch":
            self.engine = PitchShiftEngine(
                semitones=self.config.pitch_semitones,
                formant_ratio=self.config.formant_ratio,
                sample_rate=self.config.sample_rate,
            )
        elif self.config.backend == "none":
            self.engine = None
            logger.info("Voice transform: pass-through mode (no transformation)")
        else:
            logger.warning(f"Unknown backend: {self.config.backend}, using pitch shift")
            self.engine = PitchShiftEngine(
                semitones=self.config.pitch_semitones,
                formant_ratio=self.config.formant_ratio,
                sample_rate=self.config.sample_rate,
            )

    def _start_streams(self):
        """Start input and output audio streams."""
        # Calculate chunk size from latency config
        chunk_samples = int(self.config.sample_rate * self.config.chunk_ms / 1000)

        # Find devices
        input_device = self._find_device(self.config.input_device, kind="input")
        output_device = self._find_device(self.config.output_device, kind="output")

        logger.info(f"Input device: {input_device}")
        logger.info(f"Output device: {output_device}")
        logger.info(f"Chunk size: {chunk_samples} samples ({self.config.chunk_ms}ms)")

        # Input stream (microphone)
        self.input_stream = sd.InputStream(
            device=input_device,
            samplerate=self.config.sample_rate,
            channels=self.config.channels,
            blocksize=chunk_samples,
            dtype="float32",
            callback=self._input_callback,
        )
        self.input_stream.start()

        # Output stream (virtual audio device)
        self.output_stream = sd.OutputStream(
            device=output_device,
            samplerate=self.config.output_sample_rate,
            channels=self.config.output_channels,
            blocksize=chunk_samples,
            dtype="float32",
            callback=self._output_callback,
        )
        self.output_stream.start()

        # Monitor stream (optional — local headphone feedback)
        if self.config.local_monitor:
            monitor_device = self._find_device(self.config.local_monitor_device, kind="output")
            self.monitor_stream = sd.OutputStream(
                device=monitor_device,
                samplerate=self.config.output_sample_rate,
                channels=self.config.output_channels,
                blocksize=chunk_samples,
                dtype="float32",
            )
            self.monitor_stream.start()
            logger.info(f"Local monitoring enabled on: {monitor_device}")

    def _find_device(self, name: str, kind: str = "input") -> Optional[int]:
        """Find audio device by name or return default."""
        if name == "default":
            return None  # sounddevice uses system default

        devices = sd.query_devices()
        for i, dev in enumerate(devices):
            if name.lower() in dev["name"].lower():
                if kind == "input" and dev["max_input_channels"] > 0:
                    return i
                elif kind == "output" and dev["max_output_channels"] > 0:
                    return i

        logger.warning(f"Device '{name}' not found, using default")
        return None

    def _input_callback(self, indata, frames, time_info, status):
        """Callback for audio input — pushes chunks to processing queue."""
        if status:
            logger.debug(f"Input status: {status}")
        try:
            self.audio_queue.put_nowait(indata.copy())
        except queue.Full:
            self.stats["dropped_chunks"] += 1

    def _output_callback(self, outdata, frames, time_info, status):
        """Callback for audio output — pulls processed chunks from output queue."""
        if status:
            logger.debug(f"Output status: {status}")
        try:
            data = self.output_queue.get_nowait()
            # Ensure correct shape
            if data.ndim == 1:
                data = data.reshape(-1, 1)
            if len(data) < len(outdata):
                outdata[:len(data)] = data
                outdata[len(data):] = 0
            else:
                outdata[:] = data[:len(outdata)]
        except queue.Empty:
            outdata[:] = 0

    def _processing_loop(self):
        """Main processing loop — dequeues audio, transforms, enqueues output."""
        while self.running:
            try:
                # Get input chunk (with timeout to allow shutdown)
                chunk = self.audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            start_time = time.time()

            # Convert to mono float32
            audio = chunk.flatten().astype(np.float32)

            # Apply noise gate
            if self.noise_gate:
                audio = self.noise_gate.process(audio)

            # Apply voice transformation
            if self.engine:
                audio = self.engine.process(audio)

            # Track latency
            latency_ms = (time.time() - start_time) * 1000
            self._latencies.append(latency_ms)
            if len(self._latencies) > 100:
                self._latencies.pop(0)
            self.stats["avg_latency_ms"] = sum(self._latencies) / len(self._latencies)
            self.stats["processed_chunks"] += 1

            # Enqueue for output
            try:
                self.output_queue.put_nowait(audio.reshape(-1, 1))
            except queue.Full:
                self.stats["dropped_chunks"] += 1

            # Local monitoring
            if self.monitor_stream and self.config.local_monitor:
                monitor_audio = audio * self.config.local_monitor_volume
                try:
                    self.monitor_stream.write(monitor_audio.reshape(-1, 1))
                except Exception:
                    pass

            # Periodic stats logging
            if self.stats["processed_chunks"] % 500 == 0:
                logger.info(
                    f"Voice stats: processed={self.stats['processed_chunks']}, "
                    f"dropped={self.stats['dropped_chunks']}, "
                    f"avg_latency={self.stats['avg_latency_ms']:.1f}ms"
                )

        self._cleanup()

    def _cleanup(self):
        """Stop all audio streams."""
        logger.info("Shutting down voice pipeline...")
        self.running = False
        if self.input_stream:
            self.input_stream.stop()
            self.input_stream.close()
        if self.output_stream:
            self.output_stream.stop()
            self.output_stream.close()
        if self.monitor_stream:
            self.monitor_stream.stop()
            self.monitor_stream.close()
        logger.info("✓ Voice pipeline stopped")
        logger.info(f"Final stats: {self.stats}")

    def _signal_handler(self, signum, frame):
        """Handle shutdown signals."""
        logger.info(f"Received signal {signum}, shutting down...")
        self.running = False


# =============================================================================
# Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Real-time Voice Transformation Pipeline")
    parser.add_argument("--config", default="config/voice.yaml", help="Path to config YAML")
    parser.add_argument("--model", help="Override: path to RVC voice model (.pth)")
    parser.add_argument("--pitch", type=int, help="Override: pitch shift in semitones")
    parser.add_argument("--backend", choices=["rvc", "pitch", "none"], help="Override: transform backend")
    parser.add_argument("--input-device", help="Override: input audio device name")
    parser.add_argument("--output-device", help="Override: output audio device name")
    parser.add_argument("--monitor", action="store_true", help="Enable local audio monitoring")
    parser.add_argument("--cpu", action="store_true", help="Force CPU execution")
    parser.add_argument("--list-devices", action="store_true", help="List audio devices and exit")
    args = parser.parse_args()

    # List devices mode
    if args.list_devices:
        if sd:
            print("\n=== Available Audio Devices ===\n")
            print(sd.query_devices())
            print(f"\nDefault input:  {sd.query_devices(kind='input')['name']}")
            print(f"Default output: {sd.query_devices(kind='output')['name']}")
        else:
            print("sounddevice not installed")
        sys.exit(0)

    # Load config
    config = VoiceConfig.from_yaml(args.config)

    # Apply CLI overrides
    if args.model:
        config.model_path = args.model
    if args.pitch is not None:
        config.pitch_shift = args.pitch
        config.pitch_semitones = args.pitch
    if args.backend:
        config.backend = args.backend
    if args.input_device:
        config.input_device = args.input_device
    if args.output_device:
        config.output_device = args.output_device
    if args.monitor:
        config.local_monitor = True
    if args.cpu:
        config.device = "cpu"

    # Start pipeline
    pipeline = AudioPipeline(config)
    pipeline.start()


if __name__ == "__main__":
    main()
