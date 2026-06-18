# Performance Tuning Guide

Optimize Persona Stream for your hardware. The goal: smooth 30fps face swap + low-latency voice with zero dropped frames.

---

## Performance Targets

| Metric | Minimum Viable | Ideal |
|--------|---------------|-------|
| Face swap FPS | 24 fps | 30 fps |
| Voice latency | < 200ms | < 100ms |
| OBS dropped frames | < 2% | 0% |
| GPU utilization | < 95% | 60-80% |
| CPU utilization | < 80% | < 50% |
| RAM usage | < 12 GB | < 8 GB |

---

## GPU Memory Budget

Typical VRAM usage (at 720p):

| Component | VRAM Usage |
|-----------|-----------|
| Face swap model (inswapper_128) | ~1.5 GB |
| Face analysis (buffalo_l) | ~1.0 GB |
| Face enhancer (GFPGAN) | ~1.0 GB |
| RVC voice model | ~1.5 GB |
| OBS NVENC encoder | ~0.5 GB |
| CUDA/framework overhead | ~1.0 GB |
| **Total** | **~6.5 GB** |

### Recommendations by GPU:
- **8 GB VRAM (RTX 3060/4060)**: Disable face enhancer OR run voice on CPU
- **12 GB VRAM (RTX 3060 Ti/4070)**: Full pipeline, comfortable headroom
- **16+ GB VRAM (RTX 4080/4090)**: Full pipeline at 1080p with enhancement

---

## Tuning Face Swap Performance

### Resolution vs. Quality Tradeoff

```yaml
# config/face-swap.yaml

# FAST (720p, no enhancement) — ~45 FPS on RTX 3060
input:
  width: 1280
  height: 720
face_swap:
  face_enhancer: "none"
performance:
  frame_skip: 1

# BALANCED (720p, light enhancement) — ~30 FPS on RTX 3060
input:
  width: 1280
  height: 720
face_swap:
  face_enhancer: "gfpgan"
  enhancer_blend: 0.5
performance:
  frame_skip: 1

# QUALITY (1080p, full enhancement) — ~30 FPS on RTX 4070+
input:
  width: 1920
  height: 1080
face_swap:
  face_enhancer: "gfpgan"
  enhancer_blend: 0.8
performance:
  frame_skip: 1
```

### Frame Skip Strategy

If you can't maintain 30fps, use frame skip with interpolation:

```yaml
performance:
  frame_skip: 2                    # Process every 2nd frame
  temporal_smoothing: true         # Smooths between processed frames
  temporal_smoothing_factor: 0.9   # Higher = smoother but more ghosting
```

This effectively halves GPU load while maintaining visual smoothness.

### Detection Interval

Face detection is expensive. If the subject doesn't move rapidly:

```yaml
performance:
  detection_interval_ms: 200       # Re-detect face every 200ms instead of 100ms
```

### TensorRT Optimization

If you have NVIDIA TensorRT installed, enable it for 30-50% speedup:

```yaml
performance:
  use_tensorrt: true
```

Install TensorRT:
```bash
pip install tensorrt
# Or download from NVIDIA developer portal
```

---

## Tuning Voice Performance

### Latency vs. Quality Tradeoff

```yaml
# config/voice.yaml

# LOW LATENCY (gaming/interactive) — ~60ms total
latency:
  chunk_ms: 20
  lookahead_ms: 10
  target_ms: 60
rvc:
  f0_method: "dio"              # Fastest pitch detection

# BALANCED (streaming) — ~100ms total
latency:
  chunk_ms: 40
  lookahead_ms: 20
  target_ms: 100
rvc:
  f0_method: "rmvpe"            # Best quality/speed balance

# HIGH QUALITY (pre-recorded feel) — ~200ms total
latency:
  chunk_ms: 80
  lookahead_ms: 40
  target_ms: 200
rvc:
  f0_method: "crepe"            # Highest quality pitch detection
```

### F0 Method Comparison

| Method | Speed | Quality | GPU Required |
|--------|-------|---------|-------------|
| dio | Fastest | Good | No |
| harvest | Slow | Better | No |
| rmvpe | Fast | Best | Yes |
| crepe | Slow | Excellent | Yes |

### CPU vs GPU Voice Processing

If GPU VRAM is tight, voice can run on CPU with acceptable latency:

```yaml
engine:
  device: "cpu"
rvc:
  f0_method: "dio"              # Use CPU-friendly method
latency:
  chunk_ms: 60                  # Larger chunks for CPU efficiency
```

---

## OBS Encoding Settings

### NVENC (Recommended for NVIDIA GPUs)

```
Output → Encoder: NVIDIA NVENC H.264
Rate Control: CBR
Bitrate: 6000 kbps
Keyframe Interval: 2 sec
Preset: Quality (or P5)
Profile: High
Look-ahead: Off (saves latency)
Psycho Visual Tuning: On
Max B-frames: 0 (lowest latency)
```

### x264 (CPU Fallback)

```
Output → Encoder: x264
Rate Control: CBR
Bitrate: 4500 kbps
CPU Usage Preset: veryfast (or faster)
Profile: High
Tune: zerolatency
```

### Resolution & FPS

- **1080p30** — Standard quality, reasonable bandwidth (~6 Mbps)
- **720p60** — Higher motion smoothness, same bandwidth (~6 Mbps)
- **720p30** — Lower bandwidth needs (~4 Mbps), good for multi-platform

---

## Network Optimization

### Bandwidth Requirements

| Platforms | Min Upload Needed |
|-----------|------------------|
| 1 platform @ 6 Mbps | 10 Mbps |
| 2 platforms @ 6 Mbps | 15 Mbps |
| 3 platforms @ 6 Mbps | 22 Mbps |
| Restream.io (1 output) | 10 Mbps |

### Reducing Bandwidth

- Use **Restream.io** — send one stream, they redistribute (saves local bandwidth)
- Lower bitrate per platform (4000 kbps still looks good at 720p)
- Stagger platform priority in `config/multistream.yaml`

### Network Stability

- Use **wired Ethernet** (not WiFi) for streaming
- Set QoS rules on your router to prioritize RTMP traffic
- Use CBR (Constant Bit Rate) encoding — more predictable for network

---

## System-Level Optimizations

### Linux

```bash
# Set CPU governor to performance
sudo cpufreq-set -g performance

# Increase file descriptor limits
ulimit -n 65535

# Set real-time priority for audio (prevents crackling)
sudo setcap cap_sys_nice+ep $(which python3)

# Disable compositing (saves GPU resources)
# KDE: System Settings → Display → Compositor → Disable
# GNOME: already minimal overhead
```

### Windows

1. **Power Plan**: Set to "High Performance" or "Ultimate Performance"
2. **Game Mode**: Settings → Gaming → Game Mode → On
3. **GPU Scheduling**: Settings → Display → Graphics → Hardware-accelerated GPU scheduling → On
4. **Background Apps**: Disable unnecessary background applications
5. **Antivirus**: Add `persona-stream` folder to exclusions

### Process Priority

The orchestrator runs components as subprocesses. On Linux, give them higher priority:

```bash
# Run with elevated priority
sudo nice -n -10 ./launch.sh

# Or set after launch
sudo renice -10 -p $(pgrep -f face_swap.py)
sudo renice -10 -p $(pgrep -f voice_transform.py)
```

---

## Monitoring During Stream

### Real-Time Dashboard

```bash
# Terminal 1: GPU monitoring
watch -n 1 nvidia-smi

# Terminal 2: Process monitoring
htop -p $(pgrep -f "face_swap|voice_transform|orchestrator" | tr '\n' ',')

# Terminal 3: Network monitoring
iftop -i eth0
```

### Key Metrics to Watch

- **GPU Temp**: Keep below 85°C (throttling starts at ~83°C on most cards)
- **GPU Util**: Should stay below 95% (leave headroom for spikes)
- **System RAM**: Watch for memory leaks over long streams
- **Disk I/O**: Ensure logs aren't filling disk (rotation enabled by default)

### Log Files

```bash
# Live tail of all logs
tail -f logs/*.log

# Just face swap performance
tail -f logs/face_swap.log | grep -i "fps\|error"

# Just voice latency
tail -f logs/voice_transform.log | grep "latency"
```
