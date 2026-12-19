
import re
import uuid
import shutil
import subprocess
import requests
import wave
from pathlib import Path

from fastapi import FastAPI, BackgroundTasks, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont, ImageOps

BASE = Path(__file__).parent
STATIC = BASE / "static"
WORK = BASE / "jobs"
WORK.mkdir(exist_ok=True)

app = FastAPI(title="HeroStudio AI")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

JOBS = {}
FFMPEG = shutil.which("ffmpeg")

def split_script(script, limit=35):
    sentences = re.split(r'(?<=[.!?])\s+', script.strip())
    scenes, current = [], ""

    for sentence in sentences:
        if not sentence.strip():
            continue
        if len((current + " " + sentence).split()) > limit and current:
            scenes.append(current.strip())
            current = sentence
        else:
            current += " " + sentence

    if current.strip():
        scenes.append(current.strip())

    return scenes[:12]

def get_image(query, folder, number):
    try:
        response = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": "filetype:bitmap " + query,
                "gsrnamespace": 6,
                "gsrlimit": 5,
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": 1280,
                "format": "json"
            },
            headers={"User-Agent": "HeroStudioAI/1.0"},
            timeout=25
        )
        pages = response.json().get("query", {}).get("pages", {})
        for page in pages.values():
            info = page.get("imageinfo", [{}])[0]
            url = info.get("thumburl") or info.get("url")
            if url:
                image_data = requests.get(url, timeout=30).content
                path = folder / f"image_{number}.jpg"
                path.write_bytes(image_data)
                Image.open(path).verify()
                return path
    except Exception:
        pass
    return None

def make_scene_image(image_path, text, title, output):
    width, height = 1280, 720

    if image_path:
        try:
            background = Image.open(image_path).convert("RGB")
            background = ImageOps.fit(background, (width, height))
        except Exception:
            background = Image.new("RGB", (width, height), (20, 25, 45))
    else:
        background = Image.new("RGB", (width, height), (20, 25, 45))

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle((0, 470, width, height), fill=(0, 0, 0, 205))
    background = Image.alpha_composite(
        background.convert("RGBA"), overlay
    )
    draw = ImageDraw.Draw(background)

    try:
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 38
        )
        title_font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 25
        )
    except Exception:
        font = ImageFont.load_default()
        title_font = font

    if title:
        draw.text((55, 35), title[:65], font=title_font, fill="white")

    words = text.split()
    lines, line = [], ""
    for word in words:
        test = (line + " " + word).strip()
        if draw.textbbox((0, 0), test, font=font)[2] > 1160:
            lines.append(line)
            line = word
        else:
            line = test
    if line:
        lines.append(line)

    y = 505
    for line in lines[:4]:
        draw.text((60, y), line, font=font, fill="white")
        y += 48

    background.convert("RGB").save(output, quality=92)

def join_wavs(files, destination):
    with wave.open(str(files[0]), "rb") as first:
        params = first.getparams()
        with wave.open(str(destination), "wb") as output:
            output.setparams(params)
            for file in files:
                with wave.open(str(file), "rb") as source:
                    while True:
                        data = source.readframes(8192)
                        if not data:
                            break
                        output.writeframes(data)

def make_video(job_id, title, script, voice):
    folder = WORK / job_id
    folder.mkdir(exist_ok=True)

    try:
        if not FFMPEG:
            raise RuntimeError("FFmpeg is not installed on the server.")

        scenes = split_script(script)
        if not scenes:
            raise RuntimeError("Please enter a script.")

        audio_files = []
        image_files = []
        durations = []

        for index, scene in enumerate(scenes):
            JOBS[job_id]["progress"] = int(index / len(scenes) * 75)
            JOBS[job_id]["message"] = f"Creating scene {index + 1} of {len(scenes)}"

            image_path = get_image(
                " ".join(scene.split()[:6]), folder, index
            )
            image_files.append(image_path)

            tld = "co.uk" if "British" in voice else "com"
            mp3 = folder / f"voice_{index}.mp3"
            wav = folder / f"voice_{index}.wav"

            gTTS(text=scene, lang="en", tld=tld).save(str(mp3))

            subprocess.run(
                [FFMPEG, "-y", "-i", str(mp3), "-ar", "44100",
                 "-ac", "2", str(wav)],
                check=True, capture_output=True
            )

            with wave.open(str(wav), "rb") as audio:
                durations.append(audio.getnframes() / audio.getframerate())

            audio_files.append(wav)

        narration = folder / "narration.wav"
        join_wavs(audio_files, narration)

        list_file = folder / "scenes.txt"
        lines = []

        for index, scene in enumerate(scenes):
            frame = folder / f"scene_{index}.jpg"
            make_scene_image(
                image_files[index], scene, title if index == 0 else "", frame
            )
            lines.append(f"file '{frame}'")
            lines.append(f"duration {durations[index]:.3f}")

        lines.append(f"file '{folder / f'scene_{len(scenes)-1}.jpg'}'")
        list_file.write_text("\n".join(lines))

        output = folder / "video.mp4"
        JOBS[job_id]["message"] = "Putting the video together..."
        JOBS[job_id]["progress"] = 85

        subprocess.run(
            [
                FFMPEG, "-y",
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-i", str(narration),
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", "scale=1280:720,format=yuv420p",
                "-c:v", "libx264", "-preset", "ultrafast",
                "-r", "24", "-c:a", "aac",
                "-shortest", "-movflags", "+faststart",
                str(output)
            ],
            check=True, capture_output=True
        )

        JOBS[job_id].update({
            "status": "completed",
            "progress": 100,
            "message": "Your video is ready!",
            "download_url": f"/api/download/{job_id}"
        })

    except Exception as error:
        JOBS[job_id].update({
            "status": "failed",
            "message": "Video creation failed.",
            "error": str(error)[:1000]
        })

@app.get("/", response_class=HTMLResponse)
async def home():
    return (STATIC / "index.html").read_text()

@app.post("/api/analyze")
async def analyze(request: Request):
    data = await request.json()
    return {
        "success": True,
        "message": "Add your script and generate your video."
    }

@app.post("/api/generate")
async def generate(request: Request, background_tasks: BackgroundTasks):
    data = await request.json()
    title = str(data.get("title", "My Documentary"))[:150]
    script = str(data.get("script", "")).strip()
    voice = str(data.get("voice", "American male"))

    if len(script) < 30:
        return {"error": "Please enter a longer script."}

    job_id = str(uuid.uuid4())
    JOBS[job_id] = {
        "status": "processing",
        "progress": 0,
        "message": "Starting video creation..."
    }

    background_tasks.add_task(make_video, job_id, title, script, voice)
    return {"job_id": job_id, "status": "processing"}

@app.get("/api/status/{job_id}")
async def status(job_id: str):
    return JOBS.get(job_id, {"status": "not_found"})

@app.get("/api/download/{job_id}")
async def download(job_id: str):
    video = WORK / job_id / "video.mp4"
    if not video.exists():
        return {"error": "Video is not ready."}
    return FileResponse(
        video,
        media_type="video/mp4",
        filename="HeroStudio-Documentary.mp4"
    )
