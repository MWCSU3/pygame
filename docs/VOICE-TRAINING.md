# Voice Model Training Guide

How to train a custom RVC voice model for your persona.

---

## Overview

RVC (Retrieval-based Voice Conversion) can clone a voice from as little as 10 minutes of clean audio. The resulting model converts your voice to sound like the target in real-time.

---

## What You Need

1. **10–30 minutes** of clean target voice audio (more = better quality)
2. **NVIDIA GPU** with 6+ GB VRAM for training
3. **RVC WebUI** (installed by setup script in `third-party/RVC/`)

---

## Step 1: Collect Training Audio

### Best Sources
- YouTube videos of the target voice (use `yt-dlp` to download)
- Audiobooks or podcasts
- AI-generated voice samples (from ElevenLabs, etc.)
- For fictional personas: record yourself speaking in the target style, then use that as training data

### Audio Requirements
- **Clean speech only** — no background music, no other speakers
- **Consistent quality** — same mic/recording conditions throughout
- **Variety** — different emotions, speeds, sentences (not just one repeated phrase)
- **Format**: WAV or FLAC, mono, 44.1kHz or 48kHz

### Downloading from YouTube
```bash
# Install yt-dlp if not present
pip install yt-dlp

# Download audio only
yt-dlp -x --audio-format wav --audio-quality 0 "https://youtube.com/watch?v=VIDEO_ID"

# Download specific segments
yt-dlp -x --audio-format wav --download-sections "*00:05:00-00:15:00" "URL"
```

---

## Step 2: Clean the Audio

Remove silence, noise, and non-speech segments.

### Using FFmpeg
```bash
# Remove silence at start/end
ffmpeg -i raw_audio.wav -af "silenceremove=start_periods=1:start_silence=0.5:start_threshold=-40dB,areverse,silenceremove=start_periods=1:start_silence=0.5:start_threshold=-40dB,areverse" cleaned.wav

# Noise reduction (simple high-pass + normalization)
ffmpeg -i raw_audio.wav -af "highpass=f=80,lowpass=f=12000,loudnorm" cleaned.wav
```

### Using Audacity (GUI)
1. Import audio
2. Select a noise-only segment → Effect → Noise Reduction → Get Noise Profile
3. Select all → Effect → Noise Reduction → Apply
4. Effect → Normalize
5. Export as WAV (mono, 44100 Hz)

### Splitting into Segments
RVC works best with 5–15 second segments:
```bash
# Split into 10-second chunks
ffmpeg -i cleaned.wav -f segment -segment_time 10 -c copy segments/chunk_%03d.wav
```

---

## Step 3: Train the Model

### Using RVC WebUI
```bash
cd third-party/RVC
python infer-web.py
# Opens browser UI at http://localhost:7865
```

In the WebUI:
1. **Train** tab
2. Enter experiment name (e.g., "my_persona")
3. Set training data path to your cleaned audio folder
4. Settings:
   - **Sample rate**: 48000 (match your streaming config)
   - **Training epochs**: 200–500 (more = better, but diminishing returns past 300)
   - **Batch size**: Adjust based on VRAM (8 for 8GB, 16 for 12GB+)
   - **Save frequency**: Every 50 epochs
5. Click "Train"
6. Training takes 30–120 minutes depending on data and GPU

### Using Command Line
```bash
cd third-party/RVC

# Preprocess
python trainset_preprocess_pipeline_print.py \
    /path/to/audio/segments 48000 4 logs/my_persona True

# Extract features
python extract_f0_print.py logs/my_persona 4 rmvpe

# Train
python train_nsf_sim_cache_sid_load_pretrain.py \
    -e my_persona \
    -sr 48k \
    -f0 1 \
    -bs 16 \
    -te 300 \
    -se 50 \
    -pg pretrained_v2/f0G48k.pth \
    -pd pretrained_v2/f0D48k.pth \
    -l 1 \
    -c 0
```

### Output Files
After training, you'll find:
- `logs/my_persona/G_XXXXX.pth` — Generator model (this is your voice model)
- `logs/my_persona/added_*.index` — Feature index (improves quality)

---

## Step 4: Deploy the Model

Copy the trained model to your persona:
```bash
# Copy model
cp third-party/RVC/logs/my_persona/G_300.pth personas/active/voice.pth

# Copy index (optional but recommended)
cp third-party/RVC/logs/my_persona/added_*.index personas/active/voice.index
```

Update `config/voice.yaml`:
```yaml
rvc:
  model_path: "personas/active/voice.pth"
  index_path: "personas/active/voice.index"
  index_ratio: 0.75
```

---

## Step 5: Test and Tune

```bash
# Test with local monitoring (hear the result in headphones)
python scripts/voice_transform.py --monitor --model personas/active/voice.pth

# Adjust pitch if needed (semitones)
python scripts/voice_transform.py --monitor --pitch -2
```

### Tuning Tips
- **pitch_shift**: If your natural pitch is far from the target, shift it
  - Male → Female: try `pitch_shift: 8` to `12`
  - Female → Male: try `pitch_shift: -8` to `-12`
  - Same gender: usually `0` to `±4`
- **index_ratio**: Higher (0.8+) = more "target-like" but may sound less natural
- **protect**: Higher (0.4+) = preserves more consonants, prevents muffled speech
- **rms_mix_rate**: Lower = more dynamic range preserved from your voice

---

## Tips for Best Results

1. **More data is better** — 30 minutes produces noticeably better results than 10
2. **Quality over quantity** — 10 minutes of clean audio beats 60 minutes of noisy audio
3. **Match pitch range** — training data should cover the vocal range you'll use when streaming
4. **Test with long sentences** — short words sound fine; problems emerge on longer phrases
5. **Retrain periodically** — as you find edge cases, add training data and retrain
6. **Save presets** — store trained models in `personas/presets/` for quick persona switching
