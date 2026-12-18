import os, re, uuid, time, asyncio, subprocess, shutil, textwrap
from pathlib import Path
from urllib.parse import quote
from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import requests
import edge_tts
from youtube_transcript_api import YouTubeTranscriptApi

BASE = Path(__file__).parent
WORK = BASE / "jobs"
WORK.mkdir(exist_ok=True)
app = FastAPI(title="HeroStudio AI")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
JOBS = {}

class AnalyzeIn(BaseModel):
    url: str

class GenerateIn(BaseModel):
    title: str = "My superhero documentary"
    script: str
    reference_url: str = ""
    visual_direction: str = "cinematic comic-book illustration, dramatic lighting, dynamic composition"
    voice: str = "en-US-GuyNeural"
    scenes: int = 8


def video_id(url):
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|embed/|shorts/))([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None

@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE / "static" / "index.html").read_text(encoding="utf-8")

@app.post("/api/analyze")
def analyze(data: AnalyzeIn):
    vid = video_id(data.url)
    if not vid:
        raise HTTPException(400, "That doesn't look like a valid YouTube link.")
    try:
        transcript = YouTubeTranscriptApi().fetch(vid)
        lines = [x.text for x in transcript]
        text = " ".join(lines)
        return {"video_id": vid, "transcript": text[:18000], "message": "Transcript retrieved. Use it as a reference; write your own original script."}
    except Exception as e:
        return {"video_id": vid, "transcript": "", "message": "Could not retrieve captions for this video. It may have captions disabled or unavailable. You can still use the link as a visual reference and paste your own script."}


def split_script(script, count):
    paras = [p.strip() for p in re.split(r"\n\s*\n", script) if p.strip()]
    if len(paras) >= 2:
        groups = paras[:]
    else:
        sentences = re.split(r"(?<=[.!?])\s+", script.strip())
        groups = []
        n = max(1, count)
        size = max(1, (len(sentences) + n - 1) // n)
        for i in range(0, len(sentences), size):
            groups.append(" ".join(sentences[i:i+size]))
    # merge if user supplied more than requested scenes
    if len(groups) > count:
        merged=[]
        for i in range(count):
            start = round(i*len(groups)/count); end = round((i+1)*len(groups)/count)
            merged.append(" ".join(groups[start:end]))
        groups=merged
    return groups[:max(1,count)]


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-2500:])

async def make_voice(text, voice, out):
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+0%")
    await communicate.save(str(out))

def get_duration(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)], text=True)
    return float(out.strip())

def srt_time(sec):
    ms = int(sec*1000); h=ms//3600000; ms%=3600000; m=ms//60000; ms%=60000; s=ms//1000; ms%=1000
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def generate_job(job_id, data: GenerateIn):
    jobdir = WORK / job_id
    jobdir.mkdir(parents=True, exist_ok=True)
    try:
        JOBS[job_id].update(status="working", progress=1, message="Preparing your script…")
        chunks = split_script(data.script, max(1,min(data.scenes,12)))
        segments=[]; subtitle_entries=[]; cursor=0
        for i, chunk in enumerate(chunks):
            JOBS[job_id].update(progress=int(5 + i/len(chunks)*80), message=f"Creating scene {i+1} of {len(chunks)}. Free image generation is rate-limited; this can take a while…")
            prompt = f"{data.visual_direction}. Original superhero documentary illustration, no words, no logos, no copyrighted character exact likeness. Scene concept: {chunk[:650]}"
            img = jobdir / f"scene_{i+1:02}.jpg"
            image_url = "https://image.pollinations.ai/prompt/" + quote(prompt, safe="") + "?width=768&height=432"
            # Classic endpoint is anonymous and rate-limited to about one image per 45 seconds per IP.
            if i:
                time.sleep(46)
            r = requests.get(image_url, timeout=180, headers={"User-Agent":"HeroStudioAI/1.0"})
            if r.status_code != 200 or "image" not in r.headers.get("content-type", ""):
                raise RuntimeError("The free image service is busy or rate-limited. Please try again later.")
            img.write_bytes(r.content)
            audio = jobdir / f"voice_{i+1:02}.mp3"
            asyncio.run(make_voice(chunk, data.voice, audio))
            seg = jobdir / f"segment_{i+1:02}.mp4"
            vf = "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,zoompan=z='min(zoom+0.0004,1.08)':d=1:s=1280x720:fps=24,format=yuv420p"
            run(["ffmpeg","-y","-loop","1","-framerate","24","-i",str(img),"-i",str(audio),"-vf",vf,"-c:v","libx264","-preset","veryfast","-tune","stillimage","-c:a","aac","-b:a","128k","-shortest","-movflags","+faststart",str(seg)])
            dur=get_duration(audio)
            subtitle_entries.append((cursor,cursor+dur,chunk))
            cursor += dur
            segments.append(seg)
        JOBS[job_id].update(progress=90, message="Joining scenes and adding subtitles…")
        concat = jobdir / "concat.txt"
        concat.write_text("\n".join("file '"+p.name+"'" for p in segments), encoding="utf-8")
        silent = jobdir / "video_no_subs.mp4"
        run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy","-movflags","+faststart",str(silent)])
        srt=jobdir/"captions.srt"
        with srt.open("w",encoding="utf-8") as f:
            for n,(a,b,t) in enumerate(subtitle_entries,1):
                f.write(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{t}\n\n")
        final=jobdir/"herostudio_video.mp4"
        run(["ffmpeg","-y","-i",str(silent),"-i",str(srt),"-map","0:v","-map","0:a","-map","1:0","-c:v","copy","-c:a","copy","-c:s","mov_text","-metadata:s:s:0","language=eng","-movflags","+faststart",str(final)])
        JOBS[job_id].update(status="done",progress=100,message="Your video is ready!",download=f"/api/download/{job_id}",duration=round(cursor,1))
    except Exception as e:
        JOBS[job_id].update(status="error", message=str(e)[:500])

@app.post("/api/generate")
def generate(data: GenerateIn, background: BackgroundTasks):
    if len(data.script.strip()) < 80:
        raise HTTPException(400,"Please paste a longer script (at least 80 characters).")
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise HTTPException(500,"FFmpeg is missing on the server.")
    jid=uuid.uuid4().hex[:12]
    JOBS[jid]={"status":"queued","progress":0,"message":"Queued…"}
    background.add_task(generate_job,jid,data)
    return {"job_id":jid}

@app.get("/api/status/{job_id}")
def status(job_id: str):
    if job_id not in JOBS: raise HTTPException(404,"Job not found")
    return JOBS[job_id]

@app.get("/api/download/{job_id}")
def download(job_id: str):
    path=WORK/job_id/"herostudio_video.mp4"
    if not path.exists(): raise HTTPException(404,"Video is not ready or has expired.")
    return FileResponse(path, media_type="video/mp4", filename="HeroStudio-documentary.mp4")
