
import re
import uuid
import shutil
import subprocess
import textwrap
from pathlib import Path

from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE = Path(__file__).parent
STATIC = BASE / "static"
WORK = BASE / "jobs"
WORK.mkdir(exist_ok=True)

app = FastAPI(title="HeroStudio AI")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

JOBS = {}


class AnalyzeIn(BaseModel):
    url: str


class GenerateIn(BaseModel):
    title: str = "My Superhero Documentary"
    script: str
    reference_url: str = ""
    visual_direction: str = "Comic book motion graphics"
    voice: str = ""
    scenes: int = 8


def run(cmd):
    result = subprocess.run(
        cmd, capture_output=True, text=True
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-2000:])


def split_script(script, count):
    sentences = re.split(r"(?<=[.!?])\s+", script.strip())
    sentences = [s.strip() for s in sentences if s.strip()]

    if not sentences:
        return []

    count = max(1, min(count, 12))
    size = max(1, (len(sentences) + count - 1) // count)

    return [
        " ".join(sentences[i:i + size])
        for i in range(0, len(sentences), size)
    ]


def subtitle_time(seconds):
    ms = int(seconds * 1000)
    hours = ms // 3600000
    ms %= 3600000
    minutes = ms // 60000
    ms %= 60000
    secs = ms // 1000
    ms %= 1000
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def generate_job(job_id, data):
    folder = WORK / job_id
    folder.mkdir(parents=True, exist_ok=True)

    try:
        JOBS[job_id].update(
            status="working",
            progress=2,
            message="Preparing your documentary..."
        )

        chunks = split_script(data.script, data.scenes)

        if not chunks:
            raise RuntimeError("Your script is empty.")

        clips = []
        subtitles = []
        cursor = 0

        backgrounds = [
            "0x10152b",
            "0x24132e",
            "0x152638",
            "0x30171e",
            "0x17172f",
            "0x252018"
        ]

        for i, chunk in enumerate(chunks):
            JOBS[job_id].update(
                progress=int(5 + (i / len(chunks)) * 75),
                message=f"Creating animated scene {i + 1} of {len(chunks)}..."
            )

            words = chunk.split()
            duration = max(8, len(words) / 2.5)

            wrapped = "\n".join(
                textwrap.wrap(chunk, width=38)
            )

            text_file = folder / f"scene_{i + 1}.txt"
            text_file.write_text(wrapped, encoding="utf-8")

            clip = folder / f"scene_{i + 1}.mp4"
            color = backgrounds[i % len(backgrounds)]

            filter_text = (
                f"drawtext=textfile={text_file}:"
                "fontcolor=white:"
                "fontsize=38:"
                "line_spacing=16:"
                "x=(w-text_w)/2:"
                "y=h-t*25:"
                "box=1:"
                "boxcolor=black@0.45:"
                "boxborderw=24"
            )

            run([
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i", f"color=c={color}:s=1280x720:r=24:d={duration}",
                "-vf", filter_text,
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-pix_fmt", "yuv420p",
                "-t", str(duration),
                "-an",
                "-movflags", "+faststart",
                str(clip)
            ])

            sentences = re.split(r"(?<=[.!?])\s+", chunk)
            sentence_cursor = cursor

            for sentence in sentences:
                sentence = sentence.strip()
                if not sentence:
                    continue

                sentence_duration = max(
                    1.5, len(sentence.split()) / 2.5
                )

                subtitles.append(
                    (sentence_cursor,
                     sentence_cursor + sentence_duration,
                     sentence)
                )

                sentence_cursor += sentence_duration

            cursor += duration
            clips.append(clip)

        JOBS[job_id].update(
            progress=85,
            message="Joining scenes and adding subtitles..."
        )

        concat_file = folder / "concat.txt"
        concat_file.write_text(
            "\n".join(
                f"file '{clip.name}'" for clip in clips
            ),
            encoding="utf-8"
        )

        silent_video = folder / "video.mp4"

        run([
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_file),
            "-c", "copy",
            str(silent_video)
        ])

        srt_file = folder / "captions.srt"

        with srt_file.open("w", encoding="utf-8") as f:
            for number, (start, end, sentence) in enumerate(subtitles, 1):
                f.write(
                    f"{number}\n"
                    f"{subtitle_time(start)} --> {subtitle_time(end)}\n"
                    f"{sentence}\n\n"
                )

        final_video = folder / "herostudio_video.mp4"

        run([
            "ffmpeg", "-y",
            "-i", str(silent_video),
            "-i", str(srt_file),
            "-map", "0:v:0",
            "-map", "1:s:0",
            "-c:v", "copy",
            "-c:s", "mov_text",
            "-movflags", "+faststart",
            str(final_video)
        ])

        JOBS[job_id].update(
            status="done",
            progress=100,
            message="Your video is ready!",
            download=f"/api/download/{job_id}"
        )

    except Exception as error:
        JOBS[job_id].update(
            status="error",
            message=str(error)[:500]
        )


@app.get("/", response_class=HTMLResponse)
def home():
    return (STATIC / "index.html").read_text(encoding="utf-8")


@app.post("/api/analyze")
def analyze(data: AnalyzeIn):
    match = re.search(
        r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|embed/|shorts/))([A-Za-z0-9_-]{11})",
        data.url
    )

    if not match:
        raise HTTPException(400, "Invalid YouTube link.")

    return {
        "video_id": match.group(1),
        "transcript": "",
        "message": "Reference link received. Paste your original script below."
    }


@app.post("/api/generate")
def generate(data: GenerateIn, background: BackgroundTasks):
    if len(data.script.strip()) < 80:
        raise HTTPException(
            400,
            "Please paste a script with at least 80 characters."
        )

    if not shutil.which("ffmpeg"):
        raise HTTPException(500, "FFmpeg is missing on the server.")

    job_id = uuid.uuid4().hex[:12]

    JOBS[job_id] = {
        "status": "queued",
        "progress": 0,
        "message": "Your project is queued..."
    }

    background.add_task(generate_job, job_id, data)

    return {"job_id": job_id}


@app.get("/api/status/{job_id}")
def status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "Job not found.")

    return JOBS[job_id]


@app.get("/api/download/{job_id}")
def download(job_id: str):
    path = WORK / job_id / "herostudio_video.mp4"

    if not path.exists():
        raise HTTPException(404, "Video is not ready.")

    return FileResponse(
        path,
        media_type="video/mp4",
        filename="HeroStudio-documentary.mp4"
    )
