from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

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
        details = (result.stderr or result.stdout or "FFmpeg завершился с неизвестной ошибкой").strip()
        raise RuntimeError(details[-9000:])


def _clamp(value, minimum, maximum, default):
    try:
        return max(minimum, min(maximum, float(value)))
    except (TypeError, ValueError):
        return default


def _make_title_image(text: str, width: int, height: int, font_size: int, color: str, target: Path) -> None:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    font_path = Path("C:/Windows/Fonts/arialbd.ttf")
    if not font_path.is_file():
        font_path = Path("C:/Windows/Fonts/arial.ttf")
    try:
        font = ImageFont.truetype(str(font_path), font_size) if font_path.is_file() else ImageFont.load_default()
    except OSError:
        font = ImageFont.load_default()

    lines = (text or "Текст").splitlines()[:5]
    spacing = max(8, font_size // 5)
    boxes = [draw.textbbox((0, 0), line, font=font, stroke_width=max(1, font_size // 28)) for line in lines]
    heights = [box[3] - box[1] for box in boxes]
    total_h = sum(heights) + spacing * max(0, len(lines) - 1)
    y = (height - total_h) // 2

    for line, box, line_h in zip(lines, boxes, heights):
        line_w = box[2] - box[0]
        x = max(0, (width - line_w) // 2)
        draw.text(
            (x, y - box[1]),
            line,
            font=font,
            fill=color,
            stroke_width=max(2, font_size // 24),
            stroke_fill=(0, 0, 0, 190),
        )
        y += line_h + spacing

    image.save(target, "PNG")


def export_timeline(
    clips: list[dict],
    tracks: list[dict],
    output_path: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    progress: Callable[[int, str], None] | None = None,
) -> None:
    if not clips:
        raise ValueError("Монтажная последовательность пуста.")

    output = Path(output_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    source_paths = {str(Path(c["path"]).resolve()) for c in clips if c.get("path")}
    if str(output) in source_paths:
        raise ValueError("Нельзя перезаписать исходный медиафайл файлом экспорта.")

    def report(value: int, message: str) -> None:
        if progress:
            progress(value, message)

    valid_clips: list[dict] = []
    total_duration = 0.0
    for original in clips:
        clip = dict(original)
        kind = clip.get("kind", "video")
        source_start = max(0.0, _clamp(clip.get("source_start", 0), 0, 1_000_000, 0))
        source_end = _clamp(clip.get("source_end", 0), source_start + 0.05, 1_000_000, source_start + 0.05)
        timeline_start = max(0.0, _clamp(clip.get("timeline_start", 0), 0, 1_000_000, 0))
        duration = source_end - source_start
        if duration < 0.05:
            raise ValueError(f"Некорректная длительность клипа: {clip.get('text') or clip.get('path')}")
        if kind != "title":
            path = Path(str(clip.get("path", ""))).resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Медиафайл не найден: {path}")
            clip["path"] = str(path)
        clip["source_start"] = source_start
        clip["source_end"] = source_end
        clip["timeline_start"] = timeline_start
        valid_clips.append(clip)
        total_duration = max(total_duration, timeline_start + duration)

    if total_duration <= 0:
        raise ValueError("Продолжительность проекта должна быть больше нуля.")

    ffmpeg = ffmpeg_path()
    report(2, "Подготовка проекта к экспорту")
    temp_output = output.with_name(f".{output.stem}.cutstudio_tmp.mp4")
    if temp_output.exists():
        temp_output.unlink()

    try:
        with tempfile.TemporaryDirectory(prefix="cutstudio_render_") as temporary:
            temp_dir = Path(temporary)
            command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
            input_indexes: dict[str, int] = {}
            title_paths: dict[str, Path] = {}

            for clip in valid_clips:
                clip_id = clip["id"]
                if clip.get("kind") == "title":
                    image_path = temp_dir / f"title_{clip_id}.png"
                    font_size = int(_clamp(clip.get("font_size", 76), 18, 220, 76))
                    color = str(clip.get("color", "#FFFFFF"))
                    if not color.startswith("#") or len(color) not in (4, 7, 9):
                        color = "#FFFFFF"
                    _make_title_image(str(clip.get("text", "Текст")), width, height, font_size, color, image_path)
                    duration = clip["source_end"] - clip["source_start"]
                    command += ["-loop", "1", "-framerate", str(fps), "-t", f"{duration:.4f}", "-i", str(image_path)]
                    title_paths[clip_id] = image_path
                else:
                    command += ["-i", clip["path"]]
                input_indexes[clip_id] = len(input_indexes)

            track_map = {track["id"]: track for track in tracks}
            def track_for(clip):
                return track_map.get(clip.get("track_id"), {})

            video_clips = [
                c for c in valid_clips
                if c.get("kind", "video") in ("video", "title")
                and track_for(c).get("visible", True)
            ]
            audio_clips = [
                c for c in valid_clips
                if not track_for(c).get("muted", False)
                and (
                    c.get("kind") == "audio"
                    or (c.get("kind", "video") == "video" and c.get("has_audio", False) and c.get("include_audio", True))
                )
            ]

            filter_parts = [
                f"color=c=black:s={width}x{height}:r={fps}:d={total_duration:.4f},format=yuv420p[canvas0]"
            ]
            current_video = "canvas0"
            clip_track_order = {track["id"]: i for i, track in enumerate(tracks)}
            # UI order is top-to-bottom; composite bottom layers first.
            video_clips.sort(key=lambda c: (-clip_track_order.get(c.get("track_id"), 0), c["timeline_start"]))

            for index, clip in enumerate(video_clips):
                input_index = input_indexes[clip["id"]]
                duration = clip["source_end"] - clip["source_start"]
                timeline_start = clip["timeline_start"]
                timeline_end = timeline_start + duration
                incoming = "title" if clip.get("kind") == "title" else "video"
                next_label = f"layer{index + 1}"
                if incoming == "title":
                    source_label = f"[{input_index}:v:0]"
                    chain = (
                        f"{source_label}trim=duration={duration:.4f},"
                        f"setpts=PTS-STARTPTS+{timeline_start:.6f}/TB,"
                        "format=rgba"
                    )
                else:
                    brightness = _clamp(clip.get("brightness", 0), -1, 1, 0)
                    contrast = _clamp(clip.get("contrast", 1), 0.2, 3, 1)
                    saturation = _clamp(clip.get("saturation", 1), 0, 3, 1)
                    chain = (
                        f"[{input_index}:v:0]trim=start={clip['source_start']:.4f}:end={clip['source_end']:.4f},"
                        f"setpts=PTS-STARTPTS+{timeline_start:.6f}/TB,"
                        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                        f"setsar=1,fps={fps},"
                        f"eq=brightness={brightness:.4f}:contrast={contrast:.4f}:saturation={saturation:.4f},"
                        "format=rgba"
                    )

                fade_in = _clamp(clip.get("fade_in", 0), 0, min(5, duration / 2), 0)
                fade_out = _clamp(clip.get("fade_out", 0), 0, min(5, duration / 2), 0)
                if fade_in > 0:
                    chain += f",fade=t=in:st={timeline_start:.3f}:d={fade_in:.3f}:alpha=1"
                if fade_out > 0:
                    chain += f",fade=t=out:st={max(timeline_start, timeline_end - fade_out):.3f}:d={fade_out:.3f}:alpha=1"
                video_source_label = f"vsrc{index}"
                filter_parts.append(chain + f"[{video_source_label}]")
                filter_parts.append(
                    f"[{current_video}][{video_source_label}]overlay=x=0:y=0:"
                    f"eof_action=pass:shortest=0:repeatlast=0:"
                    f"enable='between(t,{timeline_start:.6f},{timeline_end:.6f})'[{next_label}]"
                )
                current_video = next_label

            filter_parts.append(f"[{current_video}]format=yuv420p[vout]")

            audio_labels: list[str] = []
            for index, clip in enumerate(audio_clips):
                input_index = input_indexes[clip["id"]]
                duration = clip["source_end"] - clip["source_start"]
                timeline_start = clip["timeline_start"]
                volume = _clamp(clip.get("volume", 1.0), 0, 2, 1)
                fade_in = _clamp(clip.get("audio_fade_in", clip.get("fade_in", 0)), 0, min(10, duration / 2), 0)
                fade_out = _clamp(clip.get("audio_fade_out", clip.get("fade_out", 0)), 0, min(10, duration / 2), 0)
                label = f"aud{index}"
                chain = (
                    f"[{input_index}:a:0]atrim=start={clip['source_start']:.4f}:end={clip['source_end']:.4f},"
                    f"asetpts=PTS-STARTPTS,aresample=48000,"
                    f"volume={volume:.4f}"
                )
                if fade_in > 0:
                    chain += f",afade=t=in:st=0:d={fade_in:.3f}"
                if fade_out > 0:
                    chain += f",afade=t=out:st={max(0, duration - fade_out):.3f}:d={fade_out:.3f}"
                delay_ms = int(timeline_start * 1000)
                chain += f",adelay={delay_ms}|{delay_ms},atrim=duration={total_duration:.4f}[{label}]"
                filter_parts.append(chain)
                audio_labels.append(f"[{label}]")

            if audio_labels:
                mix = "".join(audio_labels)
                filter_parts.append(
                    f"{mix}amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=2,"
                    f"atrim=duration={total_duration:.4f},alimiter=limit=0.95[aout]"
                )
            else:
                filter_parts.append(
                    f"anullsrc=r=48000:cl=stereo,atrim=duration={total_duration:.4f}[aout]"
                )

            command += [
                "-filter_complex", ";".join(filter_parts),
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "320k",
                "-r", str(fps), "-t", f"{total_duration:.4f}",
                "-movflags", "+faststart", "-threads", "0",
                str(temp_output),
            ]
            report(12, "Сборка видеодорожек и обработка эффектов")
            _run(command)
            if not temp_output.is_file() or temp_output.stat().st_size < 4096:
                raise RuntimeError("FFmpeg не создал корректный выходной MP4-файл.")
            report(96, "Проверка итогового файла")
            os.replace(temp_output, output)
            report(100, "Экспорт завершён")
    except Exception:
        try:
            if temp_output.exists():
                temp_output.unlink()
        except OSError:
            pass
        raise
