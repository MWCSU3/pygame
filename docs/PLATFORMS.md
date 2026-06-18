# Platform-Specific Setup

How to get streaming working on each platform with Persona Stream.

---

## Twitch

### Getting Your Stream Key
1. Go to [Twitch Dashboard](https://dashboard.twitch.tv/settings/stream)
2. Click "Show" next to your Primary Stream Key
3. Copy it to `config/stream-keys.env`:
   ```
   TWITCH_STREAM_KEY=live_xxxxxxxxxxxxxxxxxxxx
   TWITCH_INGEST_URL=rtmp://live.twitch.tv/app
   ```

### Recommended Settings
- **Resolution**: 1920x1080 or 1280x720
- **Bitrate**: 6000 kbps (non-partners), up to 8500 kbps (partners)
- **Keyframe interval**: 2 seconds (required)
- **Encoder**: NVENC or x264
- **FPS**: 30 or 60

### Twitch-Specific Notes
- Enable "Low Latency" in Twitch Dashboard for better chat interaction
- Twitch now allows simulcasting to other platforms (with conditions)
- Virtual persona content is allowed — no disclosure requirement (but recommended)

---

## TikTok LIVE

### Requirements
- **1,000+ followers** to access TikTok LIVE
- Must be 16+ years old (18+ for gifts)
- Account in good standing

### Getting Your Stream Key
1. Open **TikTok LIVE Studio** (desktop app) — download from TikTok
2. Or: TikTok app → Go LIVE → select "PC/Console" → Copy stream key/URL
3. Add to `config/stream-keys.env`:
   ```
   TIKTOK_STREAM_KEY=xxxxxxxxxxxxxxxxxxxx
   TIKTOK_INGEST_URL=rtmp://push.tiktokcdn.com/live
   ```

### Recommended Settings
- **Resolution**: 1080x1920 (vertical!) or 1920x1080 (landscape)
- **Bitrate**: 2500–4000 kbps
- **FPS**: 30
- **Keyframe interval**: 2 seconds

### TikTok-Specific Notes
- TikTok prefers **vertical video** (9:16). Consider setting OBS canvas to 1080x1920
- Stream keys expire — get a new one each session
- Dual canvas in OBS: create a vertical scene for TikTok alongside horizontal for Twitch
- AI/synthetic content may need disclosure under TikTok's community guidelines

### OBS Dual Canvas for TikTok (Vertical + Horizontal)

In OBS 30+, you can use the **Dual Output** feature:
1. Settings → Video → Base Canvas: 1920x1080
2. Add a second output profile at 1080x1920
3. Create a vertical scene with your persona cam cropped/zoomed to fill

---

## YouTube Live

### Getting Your Stream Key
1. Go to [YouTube Studio](https://studio.youtube.com)
2. Click "Go Live" or "Create" → "Go Live"
3. Select "Stream" tab → Copy Stream Key
4. Add to `config/stream-keys.env`:
   ```
   YOUTUBE_STREAM_KEY=xxxx-xxxx-xxxx-xxxx-xxxx
   YOUTUBE_INGEST_URL=rtmp://a.rtmp.youtube.com/live2
   ```

### Requirements
- Channel must be verified (phone number)
- No live streaming restrictions in last 90 days
- First-time streamers: 24-hour activation delay

### Recommended Settings
- **Resolution**: 1920x1080 (or 2560x1440 / 3840x2160 for higher tiers)
- **Bitrate**: 4500–9000 kbps (1080p30), up to 51000 kbps (4K)
- **Keyframe interval**: 2 seconds
- **FPS**: 30 or 60
- **Audio**: AAC, 128 kbps stereo

### YouTube-Specific Notes
- YouTube supports higher bitrates than most platforms
- "Ultra Low Latency" mode available (similar to Twitch low latency)
- YouTube's synthetic content policy requires disclosure of AI-generated content
- Add "Altered or synthetic content" label in YouTube Studio

---

## Kick

### Getting Your Stream Key
1. Go to [Kick Dashboard](https://kick.com/dashboard/settings/stream)
2. Copy Stream Key and RTMP URL
3. Add to `config/stream-keys.env`:
   ```
   KICK_STREAM_KEY=xxxxxxxxxxxxxxxxxxxx
   KICK_INGEST_URL=rtmp://fa723fc1b171.global-contribute.live-video.net/app
   ```

### Recommended Settings
- **Resolution**: 1920x1080
- **Bitrate**: 6000–8000 kbps
- **Keyframe interval**: 2 seconds
- **FPS**: 30 or 60

### Kick-Specific Notes
- Kick has fewer restrictions on content than Twitch
- Higher bitrate support than Twitch for non-partners
- Growing platform — good for building audience alongside Twitch

---

## Multi-Platform Simulcasting

### Option A: FFmpeg Local Relay (Built-in)

The default method. OBS streams to a local RTMP server, FFmpeg copies to each platform.

**Pros**: Free, full control, no third-party dependency
**Cons**: Uses your bandwidth for each platform separately

Setup:
1. Install nginx-rtmp or use the built-in FFmpeg listener
2. Point OBS custom stream to: `rtmp://127.0.0.1:1935/live/stream`
3. The orchestrator handles the rest

### Option B: Restream.io (Recommended for 3+ platforms)

Cloud service that redistributes your stream. Only uses bandwidth for one stream.

**Pros**: Single upload, handles all platforms, analytics dashboard
**Cons**: $16/month, adds slight latency

Setup:
1. Sign up at [restream.io](https://restream.io)
2. Connect your Twitch, TikTok, YouTube accounts
3. Get your Restream RTMP key
4. Set in `config/stream-keys.env`:
   ```
   RESTREAM_KEY=xxxxxxxxxxxxxxxxxxxx
   RESTREAM_URL=rtmp://live.restream.io/live
   ```
5. Set `method: "restream"` in `config/multistream.yaml`
6. Point OBS directly to Restream URL

### Option C: OBS Multi-Output Plugin

Use OBS's built-in multiple output capability.

Setup:
1. Install "Multiple RTMP Outputs" plugin for OBS
2. Configure each output with platform's RTMP URL + key
3. Disable the built-in multistream in orchestrator: `--no-stream`
4. Let OBS handle all platform outputs directly

---

## Platform ToS Considerations

| Platform | AI/Virtual Persona Policy |
|----------|--------------------------|
| Twitch | Allowed. No specific disclosure required, but recommended |
| TikTok | Must label AI-generated content under community guidelines |
| YouTube | Requires "Altered or synthetic content" disclosure label |
| Kick | No specific AI content policy as of 2026 |

**Best Practice**: Always disclose in your channel bio/about section that you stream using a virtual persona. This builds trust and avoids potential issues if policies change.
