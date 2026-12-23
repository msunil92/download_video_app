# YouTube Video Downloader

A web application built with FastAPI and `yt-dlp` that lets users paste a YouTube URL, choose a video or audio quality, monitor live download progress (`%`), and automatically save the finished file directly to their browser's Downloads folder.

## Features

- **Browser-side downloads**: Finished files are streamed to the user's browser as an attachment (`Content-Disposition: attachment`) and saved to their local device.
- **Live progress tracking**: Displays real-time download percentage and status updates (`Downloading...`, `Merging...`, `Completed`).
- **Quality options**: Supports `720p MP4` (default), `1080p MP4`, `480p MP4`, `Best MP4`, and `Audio only (M4A)`.
- **Automatic cleanup**: Temporary files on the server are automatically removed after `FILE_TTL_SECONDS` (default: 1 hour) and on server shutdown.
- **YouTube URL validation**: Restricts downloads to YouTube domains (`youtube.com`, `youtu.be`, `youtube-nocookie.com`).

## Folder Structure

```text
download_video_app/
├── app.py              # FastAPI backend, yt-dlp download runner, job status & file delivery endpoints
├── pyproject.toml      # Project metadata and Python dependencies (managed by uv)
├── uv.lock             # Locked dependency versions
├── static/
│   └── index.html      # Single-page web UI (URL input, quality selector, live progress bar)
└── README.md           # Project documentation
```

## Prerequisites

- Python 3.10+
- [`uv`](https://docs.astral.sh/uv/)
- [Node.js](https://nodejs.org/) (used by `yt-dlp` via `--js-runtimes node`)

## Steps to Run

1. **Install dependencies**

   ```bash
   uv sync
   ```

2. **Start the application locally**

   ```bash
   uv run python app.py
   ```

3. **Open in your browser**

   Visit [http://127.0.0.1:8000](http://127.0.0.1:8000), paste a YouTube URL, select a quality, and click **Download**. Once processing finishes, the file will automatically download in your browser.

### Running on a Hosted Server

To bind to all network interfaces and customize the port or temporary file retention:

```bash
HOST=0.0.0.0 PORT=8000 FILE_TTL_SECONDS=3600 uv run python app.py
```

| Environment Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Host interface to bind the server to |
| `PORT` | `8000` | Port to listen on |
| `FILE_TTL_SECONDS` | `3600` | Seconds to keep temporary files on the server before cleanup |
