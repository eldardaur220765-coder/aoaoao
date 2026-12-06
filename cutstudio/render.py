from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from .media import ffmpeg_path


def _run(command: list[str]) -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "Неизвестная ошибка FFmpeg").strip()
        raise RuntimeError(details[-5000:])


def _concat_quote(path: str) -> str:
    normalized = Path(path).resolve().as_posix()
    return "file '" + normalized.replace("'", "'\\''") + "'"


def export_video(
    clips: list[dict],
    output_path: str,
    music_path: str | None = None,
    music_volume: float = 0.22,
    progress: Callable[[int, str], None] | None = None,
) -> None:
    if not clips:
        raise ValueError("Монтажная последовательность пуста.")

    ffmpeg = ffmpeg_path()
    output = Path(output_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    def report(value: int, message: str) -> None:
        if progress:
            progress(value, message)

    with tempfile.TemporaryDirectory(prefix="cutstudio_") as temporary:
        temp_dir = Path(temporary)
        rendered: list[Path] = []

        for index, clip in enumerate(clips):
            source = str(Path(clip["path"]).resolve())
            start = max(0.0, float(clip["start"]))
            end = float(clip["end"])
            duration = end - start
            if duration <= 0.05:
                raise ValueError(f"Слишком короткий фрагмент: {Path(source).name}")

            has_audio = bool(clip.get("has_audio", False))
            target = temp_dir / f"part_{index:04d}.mp4"
            command = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{start:.4f}", "-i", source, "-t", f"{duration:.4f}",
            ]

            video_filter = (
                "[0:v:0]setpts=PTS-STARTPTS,"
                "scale=1920:1080:force_original_aspect_ratio=decrease,"
                "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,"
                "setsar=1,fps=30,format=yuv420p[v]"
            )

            if has_audio:
                audio_filter = (
                    "[0:a:0]aresample=48000,"
                    "aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"apad,atrim=duration={duration:.4f},"
                    "asetpts=PTS-STARTPTS[a]"
                )
            else:
                command += [
                    "-f", "lavfi", "-t", f"{duration:.4f}",
                    "-i", "anullsrc=r=48000:cl=stereo",
                ]
                audio_filter = (
                    f"[1:a:0]atrim=duration={duration:.4f},"
                    "asetpts=PTS-STARTPTS[a]"
                )

            command += [
                "-filter_complex", video_filter + ";" + audio_filter,
                "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "aac", "-b:a", "192k",
                "-t", f"{duration:.4f}", "-movflags", "+faststart",
                str(target),
            ]
            report(int((index / len(clips)) * 78), f"Обработка клипа {index + 1} из {len(clips)}")
            _run(command)
            rendered.append(target)

        concat_file = temp_dir / "concat.txt"
        concat_file.write_text(
            "\n".join(_concat_quote(str(path)) for path in rendered),
            encoding="utf-8",
        )

        report(82, "Объединение клипов")
        if music_path:
            command = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-stream_loop", "-1", "-i", str(Path(music_path).resolve()),
                "-filter_complex",
                f"[0:a:0]volume=1[a0];[1:a:0]volume={max(0.0, min(1.0, music_volume)):.3f}[a1];"
                "[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[a]",
                "-map", "0:v:0", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-shortest", "-movflags", "+faststart", str(output),
            ]
        else:
            command = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-map", "0:v:0", "-map", "0:a:0",
                "-c", "copy", "-movflags", "+faststart", str(output),
            ]

        _run(command)
        report(100, "Экспорт завершён")
