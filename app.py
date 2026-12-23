import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlparse

import imageio_ffmpeg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
# Files only live here until the user's browser has had time to fetch them.
TEMP_DIR = Path(tempfile.mkdtemp(prefix="video_downloader_"))
FILE_TTL_SECONDS = int(os.environ.get("FILE_TTL_SECONDS", "3600"))
CLEANUP_INTERVAL_SECONDS = 60
ALLOWED_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
STATIC_DIR = BASE_DIR / "static"


def _cleanup_expired_jobs() -> None:
    cutoff = time.time() - FILE_TTL_SECONDS
    with jobs_lock:
        expired = [
            job_id
            for job_id, job in jobs.items()
            if job["finished_at"] is not None and job["finished_at"] < cutoff
        ]
        for job_id in expired:
            del jobs[job_id]
    for job_id in expired:
        shutil.rmtree(TEMP_DIR / job_id, ignore_errors=True)


def _cleanup_loop(stop: threading.Event) -> None:
    while not stop.wait(CLEANUP_INTERVAL_SECONDS):
        _cleanup_expired_jobs()


@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = threading.Event()
    threading.Thread(target=_cleanup_loop, args=(stop,), daemon=True).start()
    yield
    stop.set()
    shutil.rmtree(TEMP_DIR, ignore_errors=True)


app = FastAPI(title="Video Downloader", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

QUALITY_FORMATS = {
    "720p": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
    "1080p": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
    "480p": "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
    "best": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
    "audio": "bestaudio[ext=m4a]/bestaudio/best",
}


class DownloadRequest(BaseModel):
    url: str
    quality: str = "720p"


# In-memory job store
jobs: Dict[str, dict] = {}
jobs_lock = threading.Lock()


def get_yt_dlp_cmd() -> list[str]:
    venv_yt_dlp = Path(sys.executable).parent / "yt-dlp"
    if venv_yt_dlp.exists():
        return [str(venv_yt_dlp)]
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    if shutil.which("uvx"):
        return ["uvx", "yt-dlp"]
    return [sys.executable, "-m", "yt_dlp"]


def _run_download(job_id: str, url: str, quality: str) -> None:
    fmt = QUALITY_FORMATS.get(quality, QUALITY_FORMATS["720p"])
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
    job_dir = TEMP_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(job_dir / "%(title).80s [%(id)s].%(ext)s")

    cmd = [
        *get_yt_dlp_cmd(),
        "--no-playlist",
        "--progress",
        "--newline",
        "--js-runtimes",
        "node",
        "--remote-components",
        "ejs:github",
        "--ffmpeg-location",
        ffmpeg_path,
        "-f",
        fmt,
        "-o",
        output_template,
        "--print",
        "after_move:FINAL_PATH:%(filepath)s",
    ]
    if quality != "audio":
        cmd.extend(["--merge-output-format", "mp4"])
    cmd.append(url)

    with jobs_lock:
        jobs[job_id]["status"] = "downloading"
        jobs[job_id]["message"] = "Starting download..."

    progress_re = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")
    final_path: Optional[str] = None
    last_lines: list[str] = []

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            last_lines.append(line)
            if len(last_lines) > 25:
                last_lines.pop(0)

            if line.startswith("FINAL_PATH:"):
                final_path = line[len("FINAL_PATH:") :].strip()
                continue

            match = progress_re.search(line)
            if match:
                pct = float(match.group(1))
                with jobs_lock:
                    jobs[job_id]["progress"] = pct
                    jobs[job_id]["message"] = line
            elif "[Merger]" in line or "Merging formats" in line:
                with jobs_lock:
                    jobs[job_id]["progress"] = 99.0
                    jobs[job_id]["message"] = "Merging video and audio..."
            elif "[ExtractAudio]" in line:
                with jobs_lock:
                    jobs[job_id]["progress"] = 99.0
                    jobs[job_id]["message"] = "Processing audio..."
            else:
                with jobs_lock:
                    jobs[job_id]["message"] = line

        return_code = proc.wait()
        if return_code != 0:
            err_msg = "\n".join(last_lines[-5:]) or f"yt-dlp exited with code {return_code}"
            with jobs_lock:
                jobs[job_id]["status"] = "error"
                jobs[job_id]["error"] = err_msg
                jobs[job_id]["message"] = "Download failed"
            return

        if not final_path or not Path(final_path).is_file():
            raise RuntimeError("Download finished but no output file was produced.")
        with jobs_lock:
            jobs[job_id]["status"] = "completed"
            jobs[job_id]["progress"] = 100.0
            jobs[job_id]["filename"] = Path(final_path).name
            jobs[job_id]["message"] = "Download complete!"
    except Exception as exc:
        with jobs_lock:
            jobs[job_id]["status"] = "error"
            jobs[job_id]["error"] = str(exc)
            jobs[job_id]["message"] = "Download failed"
    finally:
        with jobs_lock:
            jobs[job_id]["finished_at"] = time.time()
            failed = jobs[job_id]["status"] == "error"
        if failed:
            shutil.rmtree(job_dir, ignore_errors=True)


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


def _is_youtube_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and any(
        host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS
    )


@app.post("/api/download")
def start_download(req: DownloadRequest):
    url = req.url.strip()
    if not _is_youtube_url(url):
        raise HTTPException(status_code=400, detail="Please enter a valid YouTube URL.")

    job_id = uuid.uuid4().hex
    with jobs_lock:
        jobs[job_id] = {
            "id": job_id,
            "url": url,
            "quality": req.quality,
            "status": "queued",
            "progress": 0.0,
            "message": "Queued...",
            "filename": None,
            "error": None,
            "finished_at": None,
        }

    thread = threading.Thread(
        target=_run_download, args=(job_id, url, req.quality), daemon=True
    )
    thread.start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(job)


@app.get("/api/jobs/{job_id}/file")
def download_job_file(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        filename = job["filename"] if job else None
    file_path = TEMP_DIR / job_id / filename if filename else None
    if file_path is None or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found or expired")
    # Sent as an attachment, so the browser saves it to the user's own device.
    return FileResponse(path=file_path, filename=filename)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
    )
