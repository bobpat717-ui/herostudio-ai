# HeroStudio AI

A deployable, mobile-friendly script-to-video web app. It retrieves available YouTube captions as a reference, then creates a new video from the user's original script using generated illustrations, narration, slow camera motion, and subtitle tracks.

## Deploy free on Render
1. Create a GitHub account and a new public or private repository.
2. Upload all files in this folder to the repository (keep `Dockerfile`, `render.yaml`, `main.py`, `requirements.txt`, and `static/index.html` at the repository root as shown).
3. Sign in at https://render.com and choose **New → Blueprint**.
4. Connect your repository and deploy the `herostudio-ai` service using the Free plan.
5. Open the `*.onrender.com` URL Render gives you in Safari or Chrome.

No API key or purchase is needed for the Pollinations classic image endpoint. It is rate-limited to approximately one image per 45 seconds per IP and includes a watermark. The app waits between image requests. Narration uses Edge TTS; this is a community library relying on an online Microsoft speech endpoint, not a guaranteed commercial API. If that endpoint changes or blocks requests, narration generation may fail.

## Important limitations
- The YouTube URL is used to retrieve available captions and provide an embedded preview. The app does not download or copy the source video, and it does not automatically inspect every visual frame.
- Generated scenes are original AI illustrations based on script excerpts. This produces a narrated motion-comic/slideshow with pan-and-zoom effects, not full character animation.
- Free Render instances can sleep when idle, have limited CPU/RAM, and use ephemeral storage. Jobs can be slow; generated MP4s should be downloaded promptly and may disappear after restarts.
- Pollinations' classic endpoint currently limits image generation to about one image per 45 seconds per IP. A 10-scene video can take several minutes just for images.
- This is a starter app for personal use, not a hardened multi-user production service. Do not expose private scripts or secrets.

## Run locally
Requires Python 3.11+, FFmpeg, and ffprobe.

```bash
pip install -r requirements.txt
uvicorn main:app --reload
```
Open http://127.0.0.1:8000.
