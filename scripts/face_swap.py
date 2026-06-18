"""
Face Swap Pipeline — Real-time face replacement using Deep-Live-Cam / InsightFace
==================================================================================
Captures webcam frames, performs face swap with target persona image, and outputs
the result to a virtual camera device. Designed to run as a standalone process
managed by the orchestrator.

Usage:
    python scripts/face_swap.py --config config/face-swap.yaml
    python scripts/face_swap.py --source personas/active/face.jpg --camera 0
"""

import sys
import time
import signal
import argparse
import threading
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np
import yaml
from loguru import logger

# Conditional imports — fail gracefully with useful error messages
try:
    import pyvirtualcam
except ImportError:
    pyvirtualcam = None
    logger.warning("pyvirtualcam not installed — virtual camera output disabled")

try:
    import onnxruntime as ort
except ImportError:
    ort = None
    logger.error("onnxruntime not installed — face swap will not function")

try:
    import insightface
    from insightface.app import FaceAnalysis
except ImportError:
    insightface = None
    logger.error("insightface not installed — face swap will not function")


# =============================================================================
# Configuration
# =============================================================================

@dataclass
class FaceSwapConfig:
    """Runtime configuration loaded from face-swap.yaml."""
    # Engine
    execution_provider: str = "cuda"
    execution_threads: int = 4

    # Input
    camera_device: str = "/dev/video0"
    input_width: int = 1280
    input_height: int = 720
    input_fps: int = 30

    # Output
    virtual_camera: str = "/dev/video10"
    output_width: int = 1280
    output_height: int = 720
    output_fps: int = 30

    # Face swap
    source_face: str = "personas/active/face.jpg"
    swap_model: str = "models/face-swap/inswapper_128.onnx"
    enhancer_model: str = "models/face-swap/GFPGANv1.4.onnx"
    face_enhancer: str = "gfpgan"
    enhancer_blend: float = 0.8
    detection_threshold: float = 0.5
    single_face_mode: bool = True
    alignment_mode: str = "balanced"

    # Performance
    frame_skip: int = 1
    temporal_smoothing: bool = True
    temporal_smoothing_factor: float = 0.85
    detection_interval_ms: int = 100
    gpu_memory_limit_mb: int = 0
    use_tensorrt: bool = False

    # Color correction
    color_correction_enabled: bool = True
    color_correction_method: str = "lab_transfer"
    boundary_blur_radius: int = 15
    boundary_feather: float = 0.3

    # Debug
    show_fps: bool = False
    show_detection: bool = False
    log_performance: bool = True
    mirror_output: bool = False

    @classmethod
    def from_yaml(cls, path: str) -> "FaceSwapConfig":
        """Load configuration from YAML file."""
        config = cls()
        yaml_path = Path(path)
        if not yaml_path.exists():
            logger.warning(f"Config file not found: {path}, using defaults")
            return config

        with open(yaml_path) as f:
            data = yaml.safe_load(f)

        if not data:
            return config

        # Map nested YAML structure to flat config
        engine = data.get("engine", {})
        config.execution_provider = engine.get("execution_provider", config.execution_provider)
        config.execution_threads = engine.get("execution_threads", config.execution_threads)

        inp = data.get("input", {})
        config.camera_device = str(inp.get("camera_device", config.camera_device))
        config.input_width = inp.get("width", config.input_width)
        config.input_height = inp.get("height", config.input_height)
        config.input_fps = inp.get("fps", config.input_fps)

        out = data.get("output", {})
        config.virtual_camera = str(out.get("virtual_camera", config.virtual_camera))
        config.output_width = out.get("width", config.output_width)
        config.output_height = out.get("height", config.output_height)
        config.output_fps = out.get("fps", config.output_fps)

        fs = data.get("face_swap", {})
        config.source_face = fs.get("source_face", config.source_face)
        config.swap_model = fs.get("swap_model", config.swap_model)
        config.enhancer_model = fs.get("enhancer_model", config.enhancer_model)
        config.face_enhancer = fs.get("face_enhancer", config.face_enhancer)
        config.enhancer_blend = fs.get("enhancer_blend", config.enhancer_blend)
        config.detection_threshold = fs.get("detection_threshold", config.detection_threshold)
        config.single_face_mode = fs.get("single_face_mode", config.single_face_mode)
        config.alignment_mode = fs.get("alignment_mode", config.alignment_mode)

        perf = data.get("performance", {})
        config.frame_skip = perf.get("frame_skip", config.frame_skip)
        config.temporal_smoothing = perf.get("temporal_smoothing", config.temporal_smoothing)
        config.temporal_smoothing_factor = perf.get("temporal_smoothing_factor", config.temporal_smoothing_factor)
        config.detection_interval_ms = perf.get("detection_interval_ms", config.detection_interval_ms)
        config.gpu_memory_limit_mb = perf.get("gpu_memory_limit_mb", config.gpu_memory_limit_mb)
        config.use_tensorrt = perf.get("use_tensorrt", config.use_tensorrt)

        cc = data.get("color_correction", {})
        config.color_correction_enabled = cc.get("enabled", config.color_correction_enabled)
        config.color_correction_method = cc.get("method", config.color_correction_method)
        config.boundary_blur_radius = cc.get("boundary_blur_radius", config.boundary_blur_radius)
        config.boundary_feather = cc.get("boundary_feather", config.boundary_feather)

        debug = data.get("debug", {})
        config.show_fps = debug.get("show_fps", config.show_fps)
        config.show_detection = debug.get("show_detection", config.show_detection)
        config.log_performance = debug.get("log_performance", config.log_performance)
        config.mirror_output = debug.get("mirror_output", config.mirror_output)

        return config


# =============================================================================
# Face Swap Engine
# =============================================================================

class FaceSwapEngine:
    """
    Core face swap engine. Handles:
    - Face detection and landmark extraction (InsightFace)
    - Face swap via inswapper_128 ONNX model
    - Optional face enhancement (GFPGAN)
    - Color correction and boundary blending
    - Temporal smoothing for flicker-free output
    """

    def __init__(self, config: FaceSwapConfig):
        self.config = config
        self.face_analyser: Optional[FaceAnalysis] = None
        self.swap_model = None
        self.enhancer_session = None
        self.source_face_embedding = None
        self.prev_frame: Optional[np.ndarray] = None
        self.frame_count = 0
        self.last_detection_time = 0.0
        self.cached_target_face = None
        self._lock = threading.Lock()

    def initialize(self) -> bool:
        """Load models and prepare source face embedding."""
        if not insightface or not ort:
            logger.error("Required packages (insightface, onnxruntime) not available")
            return False

        # Configure execution providers
        providers = self._get_providers()
        logger.info(f"Using execution providers: {providers}")

        # Initialize face analyser
        logger.info("Loading face analysis model...")
        self.face_analyser = FaceAnalysis(
            name="buffalo_l",
            providers=providers,
        )
        ctx_id = 0 if "CUDAExecutionProvider" in providers else -1
        self.face_analyser.prepare(ctx_id=ctx_id, det_size=(640, 640))

        # Load swap model
        logger.info(f"Loading swap model: {self.config.swap_model}")
        swap_model_path = Path(self.config.swap_model)
        if not swap_model_path.exists():
            logger.error(f"Swap model not found: {swap_model_path}")
            return False

        self.swap_model = insightface.model_zoo.get_model(
            str(swap_model_path),
            providers=providers,
        )

        # Load face enhancer
        if self.config.face_enhancer != "none":
            enhancer_path = Path(self.config.enhancer_model)
            if enhancer_path.exists():
                logger.info(f"Loading face enhancer: {enhancer_path}")
                self.enhancer_session = ort.InferenceSession(
                    str(enhancer_path),
                    providers=providers,
                )
            else:
                logger.warning(f"Enhancer model not found: {enhancer_path}, skipping")

        # Analyse source face
        return self._load_source_face()

    def _get_providers(self) -> list:
        """Get ONNX Runtime execution providers based on config."""
        if self.config.execution_provider == "cuda":
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        elif self.config.execution_provider == "coreml":
            return ["CoreMLExecutionProvider", "CPUExecutionProvider"]
        else:
            return ["CPUExecutionProvider"]

    def _load_source_face(self) -> bool:
        """Load and analyse the target persona face image."""
        source_path = Path(self.config.source_face)
        if not source_path.exists():
            logger.error(f"Source face image not found: {source_path}")
            return False

        logger.info(f"Loading source face: {source_path}")
        source_img = cv2.imread(str(source_path))
        if source_img is None:
            logger.error(f"Could not read image: {source_path}")
            return False

        faces = self.face_analyser.get(source_img)
        if not faces:
            logger.error("No face detected in source image! Use a clear, front-facing photo.")
            return False

        # Use the largest face found
        self.source_face_embedding = sorted(faces, key=lambda x: x.bbox[2] - x.bbox[0])[-1]
        logger.info("✓ Source face loaded and analysed")
        return True

    def process_frame(self, frame: np.ndarray) -> np.ndarray:
        """
        Process a single video frame:
        1. Detect face in frame
        2. Swap with source face
        3. Enhance (optional)
        4. Color correct and blend
        5. Apply temporal smoothing
        """
        self.frame_count += 1

        # Frame skip for performance
        if self.config.frame_skip > 1 and self.frame_count % self.config.frame_skip != 0:
            if self.prev_frame is not None:
                return self.prev_frame
            return frame

        # Detect face (with interval throttling)
        current_time = time.time() * 1000
        if (current_time - self.last_detection_time) >= self.config.detection_interval_ms:
            target_faces = self.face_analyser.get(frame)
            self.last_detection_time = current_time

            if target_faces:
                if self.config.single_face_mode:
                    # Pick the largest face
                    self.cached_target_face = sorted(
                        target_faces, key=lambda x: (x.bbox[2] - x.bbox[0]) * (x.bbox[3] - x.bbox[1])
                    )[-1]
                else:
                    self.cached_target_face = target_faces

        if self.cached_target_face is None:
            # No face detected — return original frame
            return frame

        # Perform face swap
        try:
            if self.config.single_face_mode:
                result = self.swap_model.get(frame, self.cached_target_face, self.source_face_embedding, paste_back=True)
            else:
                result = frame.copy()
                for face in self.cached_target_face:
                    result = self.swap_model.get(result, face, self.source_face_embedding, paste_back=True)
        except Exception as e:
            logger.debug(f"Swap failed on frame {self.frame_count}: {e}")
            return self.prev_frame if self.prev_frame is not None else frame

        # Face enhancement
        if self.enhancer_session and self.config.face_enhancer != "none":
            result = self._enhance_face(result)

        # Color correction
        if self.config.color_correction_enabled:
            result = self._color_correct(frame, result)

        # Temporal smoothing
        if self.config.temporal_smoothing and self.prev_frame is not None:
            alpha = self.config.temporal_smoothing_factor
            result = cv2.addWeighted(result, 1.0 - alpha * 0.1, self.prev_frame, alpha * 0.1, 0)

        self.prev_frame = result.copy()
        return result

    def _enhance_face(self, frame: np.ndarray) -> np.ndarray:
        """Apply GFPGAN or CodeFormer face enhancement."""
        try:
            # Prepare input for GFPGAN
            img = cv2.resize(frame, (512, 512))
            img = img.astype(np.float32) / 255.0
            img = np.transpose(img, (2, 0, 1))
            img = np.expand_dims(img, axis=0)

            # Run inference
            input_name = self.enhancer_session.get_inputs()[0].name
            output = self.enhancer_session.run(None, {input_name: img})
            enhanced = output[0][0]

            # Post-process
            enhanced = np.transpose(enhanced, (1, 2, 0))
            enhanced = np.clip(enhanced * 255, 0, 255).astype(np.uint8)
            enhanced = cv2.resize(enhanced, (frame.shape[1], frame.shape[0]))

            # Blend with original based on config
            blend = self.config.enhancer_blend
            result = cv2.addWeighted(enhanced, blend, frame, 1.0 - blend, 0)
            return result
        except Exception as e:
            logger.debug(f"Enhancement failed: {e}")
            return frame

    def _color_correct(self, original: np.ndarray, swapped: np.ndarray) -> np.ndarray:
        """Match color/lighting of swapped face to the original frame."""
        if self.config.color_correction_method == "lab_transfer":
            return self._lab_color_transfer(original, swapped)
        elif self.config.color_correction_method == "histogram":
            return self._histogram_match(original, swapped)
        else:
            return swapped

    def _lab_color_transfer(self, source: np.ndarray, target: np.ndarray) -> np.ndarray:
        """Transfer color statistics in LAB color space."""
        try:
            source_lab = cv2.cvtColor(source, cv2.COLOR_BGR2LAB).astype(np.float32)
            target_lab = cv2.cvtColor(target, cv2.COLOR_BGR2LAB).astype(np.float32)

            # Compute mean and std for each channel
            s_mean, s_std = source_lab.mean(axis=(0, 1)), source_lab.std(axis=(0, 1))
            t_mean, t_std = target_lab.mean(axis=(0, 1)), target_lab.std(axis=(0, 1))

            # Transfer: normalize target, then apply source statistics
            # Only transfer luminance (L channel) to preserve face identity color
            result_lab = target_lab.copy()
            result_lab[:, :, 0] = (target_lab[:, :, 0] - t_mean[0]) * (s_std[0] / (t_std[0] + 1e-6)) + s_mean[0]

            result_lab = np.clip(result_lab, 0, 255).astype(np.uint8)
            return cv2.cvtColor(result_lab, cv2.COLOR_LAB2BGR)
        except Exception:
            return target

    def _histogram_match(self, source: np.ndarray, target: np.ndarray) -> np.ndarray:
        """Simple histogram matching between frames."""
        try:
            result = target.copy()
            for i in range(3):
                s_hist, _ = np.histogram(source[:, :, i].flatten(), 256, [0, 256])
                t_hist, _ = np.histogram(target[:, :, i].flatten(), 256, [0, 256])
                s_cdf = s_hist.cumsum()
                t_cdf = t_hist.cumsum()
                s_cdf_normalized = s_cdf * t_hist.max() / s_cdf.max()
                lut = np.interp(t_cdf, s_cdf_normalized, np.arange(256))
                result[:, :, i] = lut[target[:, :, i]]
            return result.astype(np.uint8)
        except Exception:
            return target


# =============================================================================
# Camera Pipeline
# =============================================================================

class CameraPipeline:
    """
    Manages the full camera pipeline:
    webcam capture → face swap → virtual camera output
    """

    def __init__(self, config: FaceSwapConfig):
        self.config = config
        self.engine = FaceSwapEngine(config)
        self.running = False
        self.cap: Optional[cv2.VideoCapture] = None
        self.vcam = None
        self.fps_counter = FPSCounter()

    def start(self):
        """Initialize and run the pipeline."""
        logger.info("=" * 60)
        logger.info("  Face Swap Pipeline — Starting")
        logger.info("=" * 60)

        # Initialize the swap engine
        if not self.engine.initialize():
            logger.error("Failed to initialize face swap engine")
            sys.exit(1)

        # Open webcam
        self._open_camera()

        # Open virtual camera output
        self._open_virtual_camera()

        # Run main loop
        self.running = True
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        logger.info("✓ Pipeline running — press Ctrl+C to stop")
        self._main_loop()

    def _open_camera(self):
        """Open the physical webcam for capture."""
        device = self.config.camera_device
        # Try to open as device index if it's a number
        try:
            device = int(device)
        except (ValueError, TypeError):
            pass

        self.cap = cv2.VideoCapture(device)
        if not self.cap.isOpened():
            logger.error(f"Cannot open camera: {device}")
            sys.exit(1)

        # Set resolution and FPS
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.input_width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.input_height)
        self.cap.set(cv2.CAP_PROP_FPS, self.config.input_fps)
        # Minimize internal buffering for lowest latency
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        actual_w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        actual_fps = self.cap.get(cv2.CAP_PROP_FPS)
        logger.info(f"Camera opened: {actual_w}x{actual_h} @ {actual_fps}fps")

    def _open_virtual_camera(self):
        """Open the virtual camera for output."""
        if pyvirtualcam is None:
            logger.warning("pyvirtualcam not available — outputting to window only")
            return

        try:
            self.vcam = pyvirtualcam.Camera(
                width=self.config.output_width,
                height=self.config.output_height,
                fps=self.config.output_fps,
                device=self.config.virtual_camera,
            )
            logger.info(f"Virtual camera opened: {self.vcam.device}")
        except Exception as e:
            logger.warning(f"Could not open virtual camera: {e}")
            logger.warning("Falling back to window display mode")
            self.vcam = None

    def _main_loop(self):
        """Main processing loop — capture, swap, output."""
        while self.running:
            ret, frame = self.cap.read()
            if not ret:
                logger.warning("Failed to read frame from camera")
                time.sleep(0.01)
                continue

            # Process frame through face swap
            result = self.engine.process_frame(frame)

            # Mirror if configured
            if self.config.mirror_output:
                result = cv2.flip(result, 1)

            # Resize to output resolution if needed
            if (result.shape[1], result.shape[0]) != (self.config.output_width, self.config.output_height):
                result = cv2.resize(result, (self.config.output_width, self.config.output_height))

            # FPS overlay
            self.fps_counter.tick()
            if self.config.show_fps:
                fps_text = f"FPS: {self.fps_counter.fps:.1f}"
                cv2.putText(result, fps_text, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)

            # Output to virtual camera
            if self.vcam:
                # pyvirtualcam expects RGB, OpenCV uses BGR
                rgb_frame = cv2.cvtColor(result, cv2.COLOR_BGR2RGB)
                self.vcam.send(rgb_frame)
                self.vcam.sleep_until_next_frame()
            else:
                # Fallback: show in window (for testing without virtual cam)
                cv2.imshow("Persona Stream - Face Swap", result)
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    self.running = False

        self._cleanup()

    def _cleanup(self):
        """Release all resources."""
        logger.info("Shutting down face swap pipeline...")
        self.running = False
        if self.cap:
            self.cap.release()
        if self.vcam:
            self.vcam.close()
        cv2.destroyAllWindows()
        logger.info("✓ Face swap pipeline stopped")

    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully."""
        logger.info(f"Received signal {signum}, shutting down...")
        self.running = False


# =============================================================================
# Utilities
# =============================================================================

class FPSCounter:
    """Simple FPS counter with rolling average."""

    def __init__(self, window_size: int = 30):
        self.window_size = window_size
        self.timestamps: list = []
        self.fps: float = 0.0

    def tick(self):
        now = time.time()
        self.timestamps.append(now)
        if len(self.timestamps) > self.window_size:
            self.timestamps.pop(0)
        if len(self.timestamps) >= 2:
            elapsed = self.timestamps[-1] - self.timestamps[0]
            self.fps = (len(self.timestamps) - 1) / elapsed if elapsed > 0 else 0


# =============================================================================
# Entry Point
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Real-time Face Swap Pipeline")
    parser.add_argument("--config", default="config/face-swap.yaml", help="Path to config YAML")
    parser.add_argument("--source", help="Override: path to source face image")
    parser.add_argument("--camera", help="Override: camera device index or path")
    parser.add_argument("--output", help="Override: virtual camera device")
    parser.add_argument("--no-enhance", action="store_true", help="Disable face enhancement")
    parser.add_argument("--show-fps", action="store_true", help="Show FPS overlay")
    parser.add_argument("--mirror", action="store_true", help="Mirror output")
    parser.add_argument("--cpu", action="store_true", help="Force CPU execution")
    args = parser.parse_args()

    # Load config
    config = FaceSwapConfig.from_yaml(args.config)

    # Apply CLI overrides
    if args.source:
        config.source_face = args.source
    if args.camera:
        config.camera_device = args.camera
    if args.output:
        config.virtual_camera = args.output
    if args.no_enhance:
        config.face_enhancer = "none"
    if args.show_fps:
        config.show_fps = True
    if args.mirror:
        config.mirror_output = True
    if args.cpu:
        config.execution_provider = "cpu"

    # Start pipeline
    pipeline = CameraPipeline(config)
    pipeline.start()


if __name__ == "__main__":
    main()
