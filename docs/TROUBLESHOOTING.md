# Troubleshooting Guide

Common issues and solutions for Persona Stream.

---

## Face Swap Issues

### "No face detected in source image"

**Cause**: The reference photo in `personas/active/face.jpg` doesn't contain a clearly visible face.

**Fix**:
- Use a clear, front-facing photo with good lighting
- Minimum resolution: 512x512 pixels
- No sunglasses, heavy shadows, or extreme angles
- One face per image (the largest face is used)

### Face swap looks glitchy / flickering

**Cause**: Temporal smoothing is too low, or frame skip is too high.

**Fix** (in `config/face-swap.yaml`):
```yaml
performance:
  temporal_smoothing: true
  temporal_smoothing_factor: 0.9    # Increase (0.8–0.95)
  frame_skip: 1                     # Set to 1 (process every frame)
  detection_interval_ms: 50         # Lower = more responsive
```

### Face swap has visible seam / color mismatch

**Fix** (in `config/face-swap.yaml`):
```yaml
color_correction:
  enabled: true
  method: "lab_transfer"
  boundary_blur_radius: 20          # Increase for softer edges
  boundary_feather: 0.4             # Increase for more blending
```

### Low FPS (< 20fps) on face swap

**Causes & Fixes**:
1. **Wrong execution provider** — Ensure `execution_provider: "cuda"` in config
2. **Input resolution too high** — Drop to 720p: `width: 1280, height: 720`
3. **Face enhancer too slow** — Try `face_enhancer: "none"` or reduce `enhancer_blend`
4. **TensorRT not enabled** — Set `use_tensorrt: true` if TensorRT is installed
5. **Other GPU processes** — Close other GPU-heavy apps

Check GPU utilization:
```bash
watch -n 1 nvidia-smi
```

### "Cannot open camera" error

**Fix**:
```bash
# List available cameras
ls /dev/video*
# or
v4l2-ctl --list-devices

# Test camera directly
ffplay -f v4l2 -i /dev/video0
```

- Ensure no other application has exclusive access to the camera
- Try a different device index in config: `camera_device: "/dev/video2"`
- On Windows, use the device index (0, 1, 2...) instead of a path

---

## Voice Transform Issues

### No audio output / silence

**Checklist**:
1. Check input device is correct:
   ```bash
   python scripts/voice_transform.py --list-devices
   ```
2. Verify virtual audio sink exists:
   ```bash
   pactl list short sinks | grep PersonaVoice
   ```
3. If missing, recreate:
   ```bash
   pactl load-module module-null-sink sink_name=PersonaVoice
   pactl load-module module-virtual-source source_name=PersonaVoiceSrc master=PersonaVoice.monitor
   ```
4. Check OBS is capturing from "PersonaVoiceSrc" (not your physical mic)

### Voice sounds robotic / artifacted

**Causes**:
- Buffer too small — increase `buffer_size` in `config/voice.yaml`
- Chunk size too small — increase `chunk_ms` to 60 or 80
- Poor voice model — retrain with cleaner audio (see `docs/VOICE-TRAINING.md`)

**Fix** (in `config/voice.yaml`):
```yaml
audio_input:
  buffer_size: 2048              # Increase from 1024

latency:
  chunk_ms: 60                   # Increase from 40
  target_ms: 150                 # Allow more latency for quality
```

### Voice has too much latency (noticeable delay)

**Fix** — Reduce buffers (trade stability for speed):
```yaml
audio_input:
  buffer_size: 512

latency:
  chunk_ms: 20
  target_ms: 60
  lookahead_ms: 10
```

Also ensure you're using GPU (`device: "cuda"`) and `f0_method: "dio"` (fastest, lower quality).

### RVC model won't load

**Check**:
- Model file exists: `ls personas/active/voice.pth`
- PyTorch has CUDA: `python -c "import torch; print(torch.cuda.is_available())"`
- Model was trained with compatible RVC version
- Try CPU fallback: `python scripts/voice_transform.py --cpu`

### Noise gate cutting off speech

**Fix** (in `config/voice.yaml`):
```yaml
noise_gate:
  threshold_db: -50              # Lower threshold (more sensitive)
  attack_ms: 2                   # Faster opening
  release_ms: 300                # Slower closing
```

---

## Virtual Device Issues

### v4l2loopback won't load (Linux)

```bash
# Check if module is available
modinfo v4l2loopback

# If not installed:
sudo apt install v4l2loopback-dkms

# If kernel headers are missing:
sudo apt install linux-headers-$(uname -r)

# Load manually:
sudo modprobe v4l2loopback devices=1 video_nr=10 card_label="PersonaStream" exclusive_caps=1

# Check it's loaded:
lsmod | grep v4l2loopback
ls /dev/video10
```

### VB-CABLE not showing up (Windows)

- Run the VB-CABLE installer as **Administrator**
- Reboot after installation
- Check in Sound Settings → Input/Output devices for "CABLE Input" / "CABLE Output"
- If still missing, try the VB-CABLE-A+B package (provides 2 extra virtual cables)

### PulseAudio sink disappears after reboot

Add to your `.bashrc` or create a systemd user service:
```bash
# In ~/.config/pulse/default.pa (or run manually)
pactl load-module module-null-sink sink_name=PersonaVoice sink_properties=device.description="PersonaStream_Voice"
pactl load-module module-virtual-source source_name=PersonaVoiceSrc master=PersonaVoice.monitor
```

Or use the setup script which handles persistence:
```bash
./scripts/setup.sh
```

---

## OBS Issues

### "Cannot connect to OBS" from orchestrator

1. **OBS must be running first** — Start OBS before running `launch.sh`
2. **Enable WebSocket server**: OBS → Tools → WebSocket Server Settings → Enable
3. **Check port**: Default is 4455. Ensure it matches `--obs-port`
4. **Check password**: If you set one in OBS, pass it via `--obs-password`

### OBS not picking up virtual camera

- On Linux: Add "Video Capture Device (V4L2)" source → select `/dev/video10`
- On Windows: Add "Video Capture Device" → select "OBS Virtual Camera" or your virtual cam
- Ensure face swap pipeline is running BEFORE adding the source in OBS

### OBS encoding overload

**Fix**:
- Switch encoder to NVENC: Output → Encoder: "NVIDIA NVENC H.264"
- Lower output resolution: Settings → Video → Output: 1280x720
- Lower FPS to 30
- Reduce bitrate to 4500 kbps

---

## Multi-Platform Streaming Issues

### FFmpeg relay fails to connect

**Check**:
1. Stream keys are correct in `config/stream-keys.env`
2. Ingest URLs are current (platforms occasionally change them)
3. Your network allows outbound RTMP (port 1935)
4. Test with one platform first:
   ```bash
   ffmpeg -re -i test.mp4 -c copy -f flv "rtmp://live.twitch.tv/app/YOUR_KEY"
   ```

### TikTok LIVE not working

- **Requirement**: 1000+ followers to access TikTok LIVE
- Get stream key from TikTok LIVE Studio (desktop app) or creator tools
- TikTok RTMP URLs rotate — get a fresh one each session

### Stream drops / reconnects

- Check your upload bandwidth: `speedtest-cli --simple`
- Reduce total bitrate across all platforms
- Use a restreaming service (Restream.io) instead of local relay — offloads bandwidth
- Set `auto_restart: true` in `config/multistream.yaml`

---

## General Issues

### GPU out of memory (CUDA OOM)

Running face swap + voice on the same GPU requires careful memory management.

**Fixes**:
- Reduce face swap input resolution to 640x480
- Disable face enhancer: `face_enhancer: "none"`
- Use CPU for voice transform: `device: "cpu"` in voice config
- Close other GPU applications (games, browsers with hardware acceleration)
- Monitor usage: `watch -n 1 nvidia-smi`

### Everything crashes on startup

**Debug steps**:
1. Run components individually to isolate the failure:
   ```bash
   python scripts/face_swap.py --config config/face-swap.yaml
   # (in another terminal)
   python scripts/voice_transform.py --config config/voice.yaml
   ```
2. Check logs: `cat logs/face_swap.log` and `cat logs/voice_transform.log`
3. Verify Python environment: `pip list | grep -E "torch|onnx|opencv"`

### How to test without streaming

```bash
# Run face swap only (shows window, no virtual cam needed):
python scripts/face_swap.py --show-fps --no-enhance

# Run voice only with local monitoring:
python scripts/voice_transform.py --monitor --backend pitch

# Run orchestrator without OBS or streaming:
./launch.sh --no-obs --no-stream
```
