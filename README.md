# CutStudio Pro

CutStudio Pro — Windows desktop video editor built with PySide6 and FFmpeg.

## Editing features

- Multi-track timeline with independent video, audio and title tracks.
- Drag media from the library to a track; move clips along the timeline and between compatible tracks. Trim clip edges directly with the mouse.
- Timeline snapping to clip edges and playhead positioning; Ctrl + mouse wheel changes zoom.
- Split a selected clip at the playhead, move/delete clips, and adjust source in/out and timeline position numerically.
- Add title overlays with centered text, fade in and fade out.
- Per-clip brightness, contrast and saturation controls.
- Per-clip audio volume and fade controls; mix source video audio with separate audio clips.
- Track visibility and audio mute controls.
- Undo/redo history (100 states).
- Project save/open in .cutstudio format; v1 projects are migrated to the multi-track layout.
- Atomic project save with a backup copy, periodic autosave, recovery prompt after restart and crash log.
- MP4 export in HD, Full HD, vertical 9:16, square 1:1, QHD or 4K at 24/25/30/50/60 FPS using H.264 and AAC.

## Current editing workflow

1. Import video and audio into the media library.
2. Drag assets to the appropriate V/A track, or double-click an item.
3. Move clips across time and between matching tracks. Use Ctrl + mouse wheel to zoom.
4. Select a clip and adjust its in/out points, timeline start, volume, fades and image controls in the Inspector.
5. Place the playhead and press Split to cut a clip. Add a title via + Титр.
6. Save the .cutstudio project and export an MP4.

The preview panel currently previews the selected source video clip. It is not yet a real-time composite playback of all layers. Track composition, title rendering, audio mixing, fades and basic image adjustments are applied during final export.

## Build on Windows

Requires Python 3.12:

    py -3.12 -m venv .venv
    .venv\Scripts\Activate.ps1
    python -m pip install --upgrade pip
    pip install -r requirements.txt
    python -m compileall -q app.py cutstudio tests
    python -m unittest discover -s tests -v
    python build_windows.py

The build script creates a standalone dist/CutStudio.exe. FFmpeg and Pillow are bundled.

## GitHub Actions

Pushes to main run syntax checks, FFmpeg regression tests and the Windows x64 PyInstaller build. The resulting CutStudio.exe is uploaded as a workflow artifact for 14 days.

## Scope

This is a growing desktop editor, not feature-parity with CapCut, Premiere Pro or DaVinci Resolve. The current milestone provides multi-track assembly, titles, basic effects, audio mixing, project recovery and MP4 export. Later milestones can add real-time composite preview, waveform rendering, transition presets, keyframes, proxy media, GPU encoding, color scopes and a native installer.
