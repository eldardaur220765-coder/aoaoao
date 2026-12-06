from __future__ import annotations

import os
import subprocess
import sys

import imageio_ffmpeg


def main() -> int:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    separator = ";" if os.name == "nt" else ":"
    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "CutStudio",
        "--collect-all", "imageio_ffmpeg",
        "--collect-all", "PIL",
        "--collect-submodules", "PySide6.QtMultimedia",
        "--collect-submodules", "PySide6.QtMultimediaWidgets",
        "--add-binary", f"{ffmpeg}{separator}.",
        "app.py",
    ]
    print("Building CutStudio executable...")
    print("Bundled FFmpeg:", ffmpeg)
    return subprocess.call(command)


if __name__ == "__main__":
    raise SystemExit(main())
