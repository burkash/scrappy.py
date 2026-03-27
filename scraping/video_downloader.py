from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable, Optional

from utils.logger import logger


@dataclass
class VideoDownloadConfig:
    urls: list[str]
    output_dir: str
    quality: str = "Best Available"
    format: str = "MP4"
    embed_thumbnail: bool = False
    embed_metadata: bool = True


class VideoDownloader:
    """Wraps yt-dlp to download videos with progress reporting."""

    QUALITY_MAP = {
        "Best Available": "bestvideo+bestaudio/best",
        "4K (2160p)": "bestvideo[height<=2160][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=2160]+bestaudio/best",
        "1080p": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best",
        "720p": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best",
        "480p": "bestvideo[height<=480]+bestaudio/best[height<=480]",
        "360p": "bestvideo[height<=360]+bestaudio/best[height<=360]",
        "Audio Only": "bestaudio/best",
    }

    AUDIO_FORMATS = {"MP3 (Audio)", "AAC (Audio)", "FLAC (Audio)"}

    FORMAT_CODEC = {
        "MP4": "mp4",
        "WebM": "webm",
        "MKV": "mkv",
        "MP3 (Audio)": "mp3",
        "AAC (Audio)": "aac",
        "FLAC (Audio)": "flac",
    }

    def __init__(
        self,
        config: VideoDownloadConfig,
        on_progress: Optional[Callable[[dict], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ):
        self.config = config
        self.on_progress = on_progress
        self.on_log = on_log
        self.should_stop = should_stop or (lambda: False)

    def _progress_hook(self, d: dict):
        if self.should_stop():
            raise Exception("Download stopped by user.")
        if self.on_progress:
            self.on_progress(d)

    def _log(self, msg: str):
        logger.info(msg)
        if self.on_log:
            self.on_log(msg)

    def _build_ydl_opts(self) -> dict:
        quality_key = self.config.quality
        format_key = self.config.format
        is_audio_only = quality_key == "Audio Only" or format_key in self.AUDIO_FORMATS

        format_str = "bestaudio/best" if is_audio_only else self.QUALITY_MAP.get(quality_key, "bestvideo+bestaudio/best")
        ext = self.FORMAT_CODEC.get(format_key, "mp4")

        outtmpl = os.path.join(self.config.output_dir, "%(title)s.%(ext)s")

        opts: dict = {
            "format": format_str,
            "outtmpl": outtmpl,
            "progress_hooks": [self._progress_hook],
            "quiet": True,
            "no_warnings": False,
            "ignoreerrors": False,
        }

        postprocessors: list[dict] = []

        if is_audio_only:
            postprocessors.append({
                "key": "FFmpegExtractAudio",
                "preferredcodec": ext if ext in ("mp3", "aac", "flac") else "mp3",
                "preferredquality": "0",
            })
        elif ext == "mp4":
            opts["merge_output_format"] = "mp4"
        elif ext == "mkv":
            opts["merge_output_format"] = "mkv"

        if self.config.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})

        if self.config.embed_thumbnail and not is_audio_only:
            postprocessors.append({"key": "EmbedThumbnail"})
            opts["writethumbnail"] = True

        if postprocessors:
            opts["postprocessors"] = postprocessors

        return opts

    def download(self):
        try:
            import yt_dlp
        except ImportError:
            raise ImportError(
                "yt-dlp is not installed. Install it with: pip install yt-dlp"
            )

        os.makedirs(self.config.output_dir, exist_ok=True)
        opts = self._build_ydl_opts()
        total = len(self.config.urls)

        for i, url in enumerate(self.config.urls):
            if self.should_stop():
                self._log("Download stopped by user.")
                break

            self._log(f"[{i + 1}/{total}] Fetching: {url}")
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                self._log(f"[{i + 1}/{total}] Done: {url}")
            except Exception as e:
                msg = str(e)
                if "stopped by user" in msg.lower():
                    self._log("Download stopped by user.")
                    break
                self._log(f"[{i + 1}/{total}] Error: {e}")
                logger.error(f"Video download error for {url}: {e}")
