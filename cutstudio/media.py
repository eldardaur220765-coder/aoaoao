from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg


@dataclass
class MediaInfo:
    path: str
    duration: float
    has_audio: bool
    has_video: bool


def ffmpeg_path() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def inspect_media(path: str) -> MediaInfo:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Файл не найден: {path}")

    command = [ffmpeg_path(), "-hide_banner", "-i", str(file_path)]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    if not match:
        raise ValueError("FFmpeg не смог определить длительность файла. Формат может не поддерживаться.")

    hours, minutes, seconds = match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise ValueError("Медиафайл имеет нулевую длительность.")

    has_audio = bool(re.search(r"\bAudio:", output, re.IGNORECASE))
    has_video = bool(re.search(r"\bVideo:", output, re.IGNORECASE))
    if not has_audio and not has_video:
        raise ValueError("В файле не найден аудио- или видеопоток.")

    return MediaInfo(str(file_path.resolve()), duration, has_audio, has_video)


def format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
