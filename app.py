from __future__ import annotations

import copy
import json
import logging
import os
import sys
import traceback
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QThread, Signal, QTimer, QMimeData
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QSplitter, QListWidget, QListWidgetItem, QPushButton, QLabel,
    QFileDialog, QMessageBox, QGroupBox, QDoubleSpinBox, QSlider,
    QProgressBar, QAbstractItemView, QFrame, QComboBox, QInputDialog,
    QFormLayout, QSpinBox, QCheckBox, QMenu, QToolButton,
)

from cutstudio.media import inspect_media, format_time
from cutstudio.render import export_timeline
from cutstudio.timeline import TimelineView


APP_NAME = "CutStudio"
PROJECT_VERSION = 2
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".mpeg", ".mpg"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".wma"}


def app_data_dir() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    folder = base / APP_NAME
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "logs").mkdir(exist_ok=True)
    return folder


def configure_logging() -> logging.Logger:
    logger = logging.getLogger(APP_NAME)
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(app_data_dir() / "logs" / "cutstudio.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(handler)
    return logger


LOGGER = configure_logging()


def install_exception_handler(app: QApplication):
    previous_hook = sys.excepthook

    def handle_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            previous_hook(exc_type, exc_value, exc_traceback)
            return
        LOGGER.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_traceback))
        details = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        QMessageBox.critical(
            None,
            "CutStudio — ошибка",
            "Произошла непредвиденная ошибка. Подробности записаны в журнал.\n\n"
            + str(exc_value)
            + "\n\nЖурнал: "
            + str(app_data_dir() / "logs" / "cutstudio.log"),
        )

    sys.excepthook = handle_exception


def make_default_tracks() -> list[dict]:
    return [
        {"id": "t1", "name": "T1", "type": "title", "muted": False, "visible": True},
        {"id": "v2", "name": "V2", "type": "video", "muted": False, "visible": True},
        {"id": "v1", "name": "V1", "type": "video", "muted": False, "visible": True},
        {"id": "a1", "name": "A1", "type": "audio", "muted": False, "visible": True},
        {"id": "a2", "name": "A2", "type": "audio", "muted": False, "visible": True},
    ]


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class MediaLibrary(QListWidget):
    def startDrag(self, supported_actions):
        item = self.currentItem()
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)


class ExportWorker(QThread):
    progress_changed = Signal(int, str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, clips, tracks, output_path, width, height, fps):
        super().__init__()
        self.clips = copy.deepcopy(clips)
        self.tracks = copy.deepcopy(tracks)
        self.output_path = output_path
        self.width = width
        self.height = height
        self.fps = fps

    def run(self):
        try:
            export_timeline(
                self.clips,
                self.tracks,
                self.output_path,
                self.width,
                self.height,
                self.fps,
                lambda value, message: self.progress_changed.emit(value, message),
            )
            self.completed.emit(self.output_path)
        except Exception as error:
            LOGGER.exception("Export failed")
            self.failed.emit(str(error))


class CutStudioWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CutStudio Pro — видеомонтаж")
        self.resize(1580, 980)
        self.setMinimumSize(1180, 760)

        self.media_library: dict[str, dict] = {}
        self.tracks: list[dict] = make_default_tracks()
        self.clips: list[dict] = []
        self.project_path: str | None = None
        self.current_clip_id: str | None = None
        self.playhead = 0.0
        self.worker: ExportWorker | None = None
        self.dirty = False
        self.history: list[dict] = []
        self.history_index = -1
        self._loading_inspector = False

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.video_widget = QVideoWidget()
        self.player.setVideoOutput(self.video_widget)
        self.player.positionChanged.connect(self._preview_position_changed)
        self.player.errorOccurred.connect(self._player_error)

        self._build_ui()
        self._apply_theme()
        self._connect_shortcuts()
        self._refresh_timeline()

        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(45_000)
        self.autosave_timer.timeout.connect(self._autosave)
        self.autosave_timer.start()

        self.statusBar().showMessage("Готово. Перетащите медиафайлы из библиотеки на дорожки таймлайна.")
        self._reset_history()
        QTimer.singleShot(500, self._offer_recovery)

    def _build_ui(self):
        root = QWidget()
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(12, 10, 12, 10)
        main_layout.setSpacing(9)

        toolbar = QHBoxLayout()
        logo = QLabel("CUTSTUDIO")
        logo.setObjectName("brand")
        version = QLabel("PRO WORKSPACE")
        version.setObjectName("muted")
        toolbar.addWidget(logo)
        toolbar.addWidget(version)
        toolbar.addSpacing(15)

        self.btn_new = QPushButton("Новый")
        self.btn_open = QPushButton("Открыть")
        self.btn_save = QPushButton("Сохранить")
        self.btn_undo = QPushButton("↶")
        self.btn_redo = QPushButton("↷")
        self.btn_import_video = QPushButton("＋ Видео")
        self.btn_import_audio = QPushButton("＋ Аудио")
        self.btn_add_title = QPushButton("＋ Титр")
        self.btn_export = QPushButton("Экспорт")
        self.btn_export.setObjectName("primary")
        for button in (self.btn_new, self.btn_open, self.btn_save, self.btn_undo, self.btn_redo):
            toolbar.addWidget(button)
        toolbar.addSpacing(8)
        toolbar.addWidget(self.btn_import_video)
        toolbar.addWidget(self.btn_import_audio)
        toolbar.addWidget(self.btn_add_title)
        toolbar.addStretch(1)

        self.profile_box = QComboBox()
        self.profile_box.addItem("720p · HD 16:9", (1280, 720))
        self.profile_box.addItem("1080p · Full HD 16:9", (1920, 1080))
        self.profile_box.addItem("1080p · Vertical 9:16", (1080, 1920))
        self.profile_box.addItem("1080p · Square 1:1", (1080, 1080))
        self.profile_box.addItem("1440p · QHD 16:9", (2560, 1440))
        self.profile_box.addItem("2160p · 4K 16:9", (3840, 2160))
        self.profile_box.setCurrentIndex(1)
        self.fps_box = QComboBox()
        self.fps_box.addItems(["24 FPS", "25 FPS", "30 FPS", "50 FPS", "60 FPS"])
        self.fps_box.setCurrentText("30 FPS")
        toolbar.addWidget(self.profile_box)
        toolbar.addWidget(self.fps_box)
        toolbar.addWidget(self.btn_export)
        main_layout.addLayout(toolbar)

        workspace = QSplitter(Qt.Orientation.Horizontal)

        # Media library
        media_panel = QWidget()
        media_layout = QVBoxLayout(media_panel)
        media_layout.setContentsMargins(0, 0, 0, 0)
        media_layout.addWidget(self._section_label("МЕДИАБИБЛИОТЕКА"))
        self.media_list = MediaLibrary()
        self.media_list.setDragEnabled(True)
        self.media_list.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.media_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.media_list.itemDoubleClicked.connect(lambda _item: self.add_selected_media())
        media_layout.addWidget(self.media_list, 1)
        self.btn_add_to_timeline = QPushButton("Добавить на таймлайн")
        media_layout.addWidget(self.btn_add_to_timeline)
        media_panel.setMinimumWidth(210)
        workspace.addWidget(media_panel)

        # Preview
        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(8, 0, 8, 0)
        preview_layout.addWidget(self._section_label("ПРЕДПРОСМОТР КЛИПА"))
        video_frame = QFrame()
        video_frame.setObjectName("videoFrame")
        video_layout = QVBoxLayout(video_frame)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.addWidget(self.video_widget)
        preview_layout.addWidget(video_frame, 1)

        preview_controls = QHBoxLayout()
        self.btn_play = QPushButton("▶ Воспроизвести")
        self.btn_pause = QPushButton("Ⅱ Пауза")
        self.preview_time = QLabel("00:00 / 00:00")
        self.preview_time.setObjectName("muted")
        preview_controls.addWidget(self.btn_play)
        preview_controls.addWidget(self.btn_pause)
        preview_controls.addStretch(1)
        preview_controls.addWidget(self.preview_time)
        preview_layout.addLayout(preview_controls)
        workspace.addWidget(preview_panel)

        # Inspector
        inspector_panel = QWidget()
        inspector_layout = QVBoxLayout(inspector_panel)
        inspector_layout.setContentsMargins(0, 0, 0, 0)
        inspector_layout.addWidget(self._section_label("ИНСПЕКТОР"))

        self.inspector_name = QLabel("Клип не выбран")
        self.inspector_name.setWordWrap(True)
        self.inspector_name.setObjectName("inspectorName")
        inspector_layout.addWidget(self.inspector_name)

        trim_group = QGroupBox("Позиция и обрезка")
        trim_form = QFormLayout(trim_group)
        self.timeline_start = self._double_spin(0, 999999, 0.05)
        self.source_start = self._double_spin(0, 999999, 0.05)
        self.source_end = self._double_spin(0.05, 999999, 0.05)
        trim_form.addRow("Позиция на таймлайне", self.timeline_start)
        trim_form.addRow("Вход (сек.)", self.source_start)
        trim_form.addRow("Выход (сек.)", self.source_end)
        inspector_layout.addWidget(trim_group)

        audio_group = QGroupBox("Звук")
        audio_form = QFormLayout(audio_group)
        self.volume = self._double_spin(0, 2, 0.05)
        self.audio_fade_in = self._double_spin(0, 10, 0.05)
        self.audio_fade_out = self._double_spin(0, 10, 0.05)
        self.include_audio = QCheckBox("Использовать звук исходного видео")
        audio_form.addRow("Громкость (0–2)", self.volume)
        audio_form.addRow("Fade in (сек.)", self.audio_fade_in)
        audio_form.addRow("Fade out (сек.)", self.audio_fade_out)
        audio_form.addRow(self.include_audio)
        inspector_layout.addWidget(audio_group)

        image_group = QGroupBox("Изображение и эффекты")
        image_form = QFormLayout(image_group)
        self.fade_in = self._double_spin(0, 5, 0.05)
        self.fade_out = self._double_spin(0, 5, 0.05)
        self.brightness = self._double_spin(-1, 1, 0.05)
        self.contrast = self._double_spin(0.2, 3, 0.05)
        self.saturation = self._double_spin(0, 3, 0.05)
        image_form.addRow("Плавное появление", self.fade_in)
        image_form.addRow("Плавное исчезновение", self.fade_out)
        image_form.addRow("Яркость", self.brightness)
        image_form.addRow("Контраст", self.contrast)
        image_form.addRow("Насыщенность", self.saturation)
        inspector_layout.addWidget(image_group)

        self.btn_apply_properties = QPushButton("Применить параметры")
        inspector_layout.addWidget(self.btn_apply_properties)
        inspector_layout.addStretch(1)
        inspector_panel.setMinimumWidth(250)
        inspector_panel.setMaximumWidth(330)
        workspace.addWidget(inspector_panel)

        workspace.setStretchFactor(0, 1)
        workspace.setStretchFactor(1, 3)
        workspace.setStretchFactor(2, 1)
        workspace.setSizes([270, 850, 330])
        main_layout.addWidget(workspace, 3)

        timeline_header = QHBoxLayout()
        timeline_header.addWidget(self._section_label("МНОГОДОРОЖЕЧНЫЙ ТАЙМЛАЙН"))
        timeline_header.addStretch(1)
        self.btn_add_video_track = QPushButton("＋ Видеодорожка")
        self.btn_add_audio_track = QPushButton("＋ Аудиодорожка")
        self.btn_add_title_track = QPushButton("＋ Дорожка титров")
        self.btn_split = QPushButton("✂ Разделить")
        self.btn_delete = QPushButton("Удалить")
        self.btn_toggle_track = QPushButton("Скрыть/включить дорожку")
        timeline_header.addWidget(self.btn_add_video_track)
        timeline_header.addWidget(self.btn_add_audio_track)
        timeline_header.addWidget(self.btn_add_title_track)
        timeline_header.addWidget(self.btn_split)
        timeline_header.addWidget(self.btn_delete)
        timeline_header.addWidget(self.btn_toggle_track)
        main_layout.addLayout(timeline_header)

        self.timeline = TimelineView()
        main_layout.addWidget(self.timeline, 2)

        footer = QHBoxLayout()
        self.playhead_label = QLabel("00:00")
        self.playhead_label.setObjectName("muted")
        self.timeline_hint = QLabel("Перетаскивайте клипы между дорожками · Ctrl + колесо: масштаб · S: разделить")
        self.timeline_hint.setObjectName("muted")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(210)
        self.progress.setRange(0, 100)
        self.progress.hide()
        footer.addWidget(self.playhead_label)
        footer.addSpacing(12)
        footer.addWidget(self.timeline_hint)
        footer.addStretch(1)
        footer.addWidget(self.progress)
        main_layout.addLayout(footer)

        self.setCentralWidget(root)

        self.btn_new.clicked.connect(self.new_project)
        self.btn_open.clicked.connect(self.open_project)
        self.btn_undo.clicked.connect(self.undo)
        self.btn_redo.clicked.connect(self.redo)
        self.btn_save.clicked.connect(self.save_project)
        self.btn_import_video.clicked.connect(self.import_video)
        self.btn_import_audio.clicked.connect(self.import_audio)
        self.btn_add_title.clicked.connect(self.add_title)
        self.btn_add_to_timeline.clicked.connect(self.add_selected_media)
        self.btn_play.clicked.connect(self.play_selected)
        self.btn_pause.clicked.connect(self.player.pause)
        self.btn_apply_properties.clicked.connect(self.apply_clip_properties)
        self.btn_add_video_track.clicked.connect(lambda: self.add_track("video"))
        self.btn_add_audio_track.clicked.connect(lambda: self.add_track("audio"))
        self.btn_add_title_track.clicked.connect(lambda: self.add_track("title"))
        self.btn_split.clicked.connect(self.split_selected_clip)
        self.btn_delete.clicked.connect(self.delete_selected_clip)
        self.btn_toggle_track.clicked.connect(self.toggle_selected_track)
        self.btn_export.clicked.connect(self.export_project)

        self.timeline.clipSelected.connect(self.select_clip)
        self.timeline.clipMoved.connect(self.move_clip)
        self.timeline.clipTrimmed.connect(self.trim_clip_from_timeline)
        self.timeline.playheadChanged.connect(self.set_playhead)
        self.timeline.mediaDropped.connect(self.add_media_to_timeline)

    @staticmethod
    def _double_spin(minimum, maximum, step):
        control = QDoubleSpinBox()
        control.setRange(minimum, maximum)
        control.setDecimals(2)
        control.setSingleStep(step)
        return control

    def _section_label(self, text):
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def _apply_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #10141c; color: #e8edf7; font-family: Segoe UI, Arial; font-size: 9pt; }
            QLabel#brand { color: #f5f7fc; font-size: 19pt; font-weight: 900; letter-spacing: 2px; }
            QLabel#section { color: #91a0b7; font-size: 9pt; font-weight: 800; padding: 5px 0; }
            QLabel#muted { color: #8492a8; }
            QLabel#inspectorName { color: #f1f4fb; font-weight: 700; padding: 5px 2px; }
            QPushButton { background: #222b3a; border: 1px solid #354258; border-radius: 6px; padding: 7px 10px; color: #e8edf7; }
            QPushButton:hover { background: #303d52; border-color: #53647f; }
            QPushButton:disabled { color: #667287; background: #1a202b; }
            QPushButton#primary { background: #6858f5; border-color: #8478ff; color: white; font-weight: 800; padding: 9px 16px; }
            QPushButton#primary:hover { background: #796cff; }
            QListWidget { background: #171e29; border: 1px solid #2d394b; border-radius: 7px; }
            QListWidget::item { padding: 9px 7px; border-bottom: 1px solid #263142; }
            QListWidget::item:selected { background: #3b3d72; }
            QGroupBox { border: 1px solid #2c394c; border-radius: 7px; margin-top: 11px; padding: 10px 8px 8px; font-weight: 700; color: #b7c3d6; }
            QGroupBox::title { subcontrol-origin: margin; left: 9px; padding: 0 4px; }
            QDoubleSpinBox, QComboBox { background: #171e29; border: 1px solid #354258; border-radius: 5px; padding: 5px; min-height: 20px; }
            QCheckBox { color: #b9c5d8; }
            QProgressBar { background: #222b3a; border: 0; border-radius: 4px; height: 8px; text-align: center; }
            QProgressBar::chunk { background: #7568ff; border-radius: 4px; }
            QStatusBar { color: #8d9bb0; }
            QFrame#videoFrame { background: #080b10; border: 1px solid #2c394c; border-radius: 7px; }
        """)

    def _connect_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+S"), self, self.save_project)
        QShortcut(QKeySequence("Ctrl+O"), self, self.open_project)
        QShortcut(QKeySequence("Ctrl+Z"), self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+I"), self, self.import_video)
        QShortcut(QKeySequence("Delete"), self, self.delete_selected_clip)
        QShortcut(QKeySequence("S"), self, self.split_selected_clip)
        QShortcut(QKeySequence("Space"), self, self._toggle_preview)

    def _capture_history_state(self):
        return {
            "tracks": copy.deepcopy(self.tracks),
            "clips": copy.deepcopy(self.clips),
            "playhead": self.playhead,
            "current_clip_id": self.current_clip_id,
        }

    def _reset_history(self):
        self.history = [self._capture_history_state()]
        self.history_index = 0
        self._update_history_buttons()

    def _commit_history(self):
        if not self.history:
            self._reset_history()
            return
        snapshot = self._capture_history_state()
        current = self.history[self.history_index]
        if snapshot == current:
            return
        self.history = self.history[:self.history_index + 1]
        self.history.append(snapshot)
        if len(self.history) > 100:
            self.history.pop(0)
        self.history_index = len(self.history) - 1
        self._update_history_buttons()

    def _update_history_buttons(self):
        if hasattr(self, "btn_undo"):
            self.btn_undo.setEnabled(self.history_index > 0)
            self.btn_redo.setEnabled(0 <= self.history_index < len(self.history) - 1)

    def _restore_history(self, index: int):
        if not 0 <= index < len(self.history):
            return
        state = copy.deepcopy(self.history[index])
        self.player.stop()
        self.tracks = state["tracks"]
        self.clips = state["clips"]
        self.playhead = state["playhead"]
        self.current_clip_id = state["current_clip_id"]
        if not self._find_clip(self.current_clip_id):
            self.current_clip_id = self.clips[0]["id"] if self.clips else None
        self.history_index = index
        self.dirty = True
        self._refresh_timeline()
        if self.current_clip_id:
            self.select_clip(self.current_clip_id)
        self._update_history_buttons()
        self.statusBar().showMessage("История изменений восстановлена.")

    def undo(self):
        if self.history_index > 0:
            self._restore_history(self.history_index - 1)

    def redo(self):
        if self.history_index < len(self.history) - 1:
            self._restore_history(self.history_index + 1)

    def toggle_selected_track(self):
        clip = self._find_clip(self.current_clip_id)
        if not clip:
            QMessageBox.information(self, "Дорожка", "Сначала выберите клип на дорожке.")
            return
        track = self._track_by_id(clip["track_id"])
        if not track:
            return
        if track["type"] == "audio":
            track["muted"] = not track.get("muted", False)
            state = "выключен звук" if track["muted"] else "звук включён"
        else:
            track["visible"] = not track.get("visible", True)
            state = "дорожка скрыта" if not track["visible"] else "дорожка видима"
        self._mark_dirty()
        self._refresh_timeline()
        self.statusBar().showMessage(f"{track['name']}: {state}")

    def _mark_dirty(self):
        self.dirty = True
        self._commit_history()

    def _find_clip(self, clip_id: str | None):
        return next((clip for clip in self.clips if clip["id"] == clip_id), None)

    def _track_by_id(self, track_id: str):
        return next((track for track in self.tracks if track["id"] == track_id), None)

    def _first_track(self, track_type: str) -> str:
        track = next((t for t in self.tracks if t["type"] == track_type), None)
        if track:
            return track["id"]
        self.add_track(track_type)
        return next(t["id"] for t in self.tracks if t["type"] == track_type)

    def add_track(self, track_type: str):
        if track_type not in {"video", "audio", "title"}:
            return
        prefix = {"video": "V", "audio": "A", "title": "T"}[track_type]
        number = 1 + sum(1 for track in self.tracks if track["type"] == track_type)
        track = {"id": new_id(), "name": f"{prefix}{number}", "type": track_type, "muted": False, "visible": True}
        if track_type == "title":
            index = next((i for i, t in enumerate(self.tracks) if t["type"] == "video"), 0)
            self.tracks.insert(index, track)
        elif track_type == "video":
            index = next((i for i, t in enumerate(self.tracks) if t["type"] == "audio"), len(self.tracks))
            self.tracks.insert(index, track)
        else:
            self.tracks.append(track)
        self._refresh_timeline()
        self._mark_dirty()
        self.statusBar().showMessage(f"Добавлена дорожка {track['name']}")

    def import_video(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Импорт видео", "",
            "Видео (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.mpeg *.mpg);;Все файлы (*.*)",
        )
        self._add_paths_to_library(paths)

    def import_audio(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Импорт аудио", "",
            "Аудио (*.mp3 *.wav *.aac *.m4a *.flac *.ogg *.wma);;Все файлы (*.*)",
        )
        self._add_paths_to_library(paths)

    def _add_paths_to_library(self, paths):
        added = 0
        for raw_path in paths:
            path = str(Path(raw_path).resolve())
            if path in self.media_library:
                continue
            try:
                info = inspect_media(path)
                self.media_library[path] = {
                    "path": path,
                    "duration": info.duration,
                    "has_audio": info.has_audio,
                    "has_video": info.has_video,
                }
                kind = "ВИДЕО" if info.has_video else "АУДИО"
                item = QListWidgetItem(f"{Path(path).name}\n{kind}  ·  {format_time(info.duration)}")
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.media_list.addItem(item)
                added += 1
            except Exception as error:
                LOGGER.warning("Cannot import %s: %s", path, error)
                QMessageBox.warning(self, "Не удалось импортировать файл", f"{Path(path).name}\n\n{error}")
        if added:
            self.statusBar().showMessage(f"Добавлено в медиабиблиотеку: {added}")
        else:
            self.statusBar().showMessage("Новых файлов не добавлено.")

    def add_selected_media(self):
        item = self.media_list.currentItem()
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        self.add_media_to_timeline(path, "", self.playhead)

    def add_media_to_timeline(self, path: str, target_track_id: str, timeline_start: float):
        try:
            path = str(Path(path).resolve())
            media = self.media_library.get(path)
            if not media:
                info = inspect_media(path)
                media = {
                    "path": path,
                    "duration": info.duration,
                    "has_audio": info.has_audio,
                    "has_video": info.has_video,
                }
                self.media_library[path] = media
                item = QListWidgetItem(f"{Path(path).name}\n{'ВИДЕО' if info.has_video else 'АУДИО'}  ·  {format_time(info.duration)}")
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.media_list.addItem(item)

            kind = "video" if media["has_video"] else "audio"
            wanted_type = "video" if kind == "video" else "audio"
            target = self._track_by_id(target_track_id) if target_track_id else None
            if not target or target["type"] != wanted_type:
                target_track_id = self._first_track(wanted_type)

            clip = {
                "id": new_id(),
                "kind": kind,
                "path": path,
                "source_start": 0.0,
                "source_end": float(media["duration"]),
                "media_duration": float(media["duration"]),
                "timeline_start": max(0.0, float(timeline_start)),
                "track_id": target_track_id,
                "has_audio": bool(media["has_audio"]),
                "include_audio": bool(media["has_audio"] and kind == "video"),
                "volume": 1.0 if kind == "video" else 0.85,
                "fade_in": 0.0,
                "fade_out": 0.0,
                "audio_fade_in": 0.0,
                "audio_fade_out": 0.0,
                "brightness": 0.0,
                "contrast": 1.0,
                "saturation": 1.0,
            }
            self.clips.append(clip)
            self.current_clip_id = clip["id"]
            self._refresh_timeline()
            self._mark_dirty()
            self.statusBar().showMessage(f"Добавлен {kind} клип: {Path(path).name}")
        except Exception as error:
            LOGGER.exception("Could not add media: %s", path)
            QMessageBox.warning(self, "Ошибка добавления медиа", str(error))

    def add_title(self):
        text, accepted = QInputDialog.getMultiLineText(
            self, "Новый титр", "Текст титра:", "ТВОЙ ТЕКСТ"
        )
        if not accepted or not text.strip():
            return
        track_id = self._first_track("title")
        clip = {
            "id": new_id(),
            "kind": "title",
            "text": text.strip(),
            "source_start": 0.0,
            "source_end": 5.0,
            "media_duration": 5.0,
            "timeline_start": self.playhead,
            "track_id": track_id,
            "font_size": 76,
            "color": "#FFFFFF",
            "fade_in": 0.35,
            "fade_out": 0.35,
            "volume": 0.0,
        }
        self.clips.append(clip)
        self.current_clip_id = clip["id"]
        self._refresh_timeline()
        self._mark_dirty()
        self.statusBar().showMessage("Титр добавлен на дорожку T.")

    def _refresh_timeline(self):
        self.timeline.set_project(self.tracks, self.clips, self.current_clip_id)
        self.timeline.set_playhead(self.playhead)
        if self.current_clip_id:
            item = self.timeline.clip_items.get(self.current_clip_id)
            if item:
                item.setSelected(True)

    def select_clip(self, clip_id: str):
        clip = self._find_clip(clip_id)
        if not clip:
            return
        self.current_clip_id = clip_id
        self._load_inspector(clip)
        self.timeline.set_playhead(self.playhead)

        if clip.get("kind") == "video" and Path(clip.get("path", "")).is_file():
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(clip["path"]))
            self.player.setPosition(int(float(clip["source_start"]) * 1000))
            duration = float(clip["source_end"]) - float(clip["source_start"])
            self.preview_time.setText(f"{format_time(clip['source_start'])} / {format_time(clip['source_end'])}")
        elif clip.get("kind") == "title":
            self.preview_time.setText("Титр · текстовый слой")
        else:
            self.preview_time.setText("Аудиоклип · без видеопредпросмотра")

    def _load_inspector(self, clip):
        self._loading_inspector = True
        kind = clip.get("kind", "video")
        name = clip.get("text") if kind == "title" else Path(clip.get("path", "Offline media")).name
        self.inspector_name.setText(name or "Без названия")
        self.timeline_start.setValue(float(clip.get("timeline_start", 0)))
        self.source_start.setValue(float(clip.get("source_start", 0)))
        self.source_end.setValue(float(clip.get("source_end", 1)))
        self.volume.setValue(float(clip.get("volume", 1)))
        self.audio_fade_in.setValue(float(clip.get("audio_fade_in", clip.get("fade_in", 0))))
        self.audio_fade_out.setValue(float(clip.get("audio_fade_out", clip.get("fade_out", 0))))
        self.include_audio.setChecked(bool(clip.get("include_audio", False)))
        self.fade_in.setValue(float(clip.get("fade_in", 0)))
        self.fade_out.setValue(float(clip.get("fade_out", 0)))
        self.brightness.setValue(float(clip.get("brightness", 0)))
        self.contrast.setValue(float(clip.get("contrast", 1)))
        self.saturation.setValue(float(clip.get("saturation", 1)))
        self.include_audio.setEnabled(kind == "video")
        self.brightness.setEnabled(kind == "video")
        self.contrast.setEnabled(kind == "video")
        self.saturation.setEnabled(kind == "video")
        self._loading_inspector = False

    def apply_clip_properties(self):
        if self._loading_inspector:
            return
        clip = self._find_clip(self.current_clip_id)
        if not clip:
            return
        start = self.source_start.value()
        end = self.source_end.value()
        maximum = float(self.media_library.get(clip.get("path", ""), {}).get("duration", end))
        if clip.get("kind") != "title" and maximum > 0 and end > maximum + 0.01:
            QMessageBox.warning(self, "Обрезка", "Конец фрагмента выходит за пределы исходного файла.")
            return
        if end - start < 0.05:
            QMessageBox.warning(self, "Обрезка", "Длительность фрагмента должна быть не менее 0,05 секунды.")
            return

        clip["timeline_start"] = max(0.0, self.timeline_start.value())
        clip["source_start"] = start
        clip["source_end"] = end
        clip["volume"] = self.volume.value()
        clip["audio_fade_in"] = self.audio_fade_in.value()
        clip["audio_fade_out"] = self.audio_fade_out.value()
        clip["include_audio"] = self.include_audio.isChecked()
        clip["fade_in"] = self.fade_in.value()
        clip["fade_out"] = self.fade_out.value()
        clip["brightness"] = self.brightness.value()
        clip["contrast"] = self.contrast.value()
        clip["saturation"] = self.saturation.value()

        self._mark_dirty()
        self._refresh_timeline()
        self.statusBar().showMessage("Параметры клипа применены.")

    def trim_clip_from_timeline(self, clip_id: str, source_start: float, source_end: float, timeline_start: float):
        clip = self._find_clip(clip_id)
        if not clip:
            return
        if source_end - source_start < 0.05:
            return
        clip["source_start"] = max(0.0, float(source_start))
        clip["source_end"] = float(source_end)
        clip["timeline_start"] = max(0.0, float(timeline_start))
        self.current_clip_id = clip_id
        self._mark_dirty()
        self._refresh_timeline()
        self.select_clip(clip_id)
        self.statusBar().showMessage("Клип обрезан перетаскиванием края.")

    def move_clip(self, clip_id: str, track_id: str, timeline_start: float):
        clip = self._find_clip(clip_id)
        track = self._track_by_id(track_id)
        if not clip or not track:
            return
        expected = "audio" if clip["kind"] == "audio" else ("title" if clip["kind"] == "title" else "video")
        if track["type"] != expected:
            return
        clip["track_id"] = track_id
        clip["timeline_start"] = max(0.0, float(timeline_start))
        self.current_clip_id = clip_id
        self._mark_dirty()
        self._refresh_timeline()
        self._load_inspector(clip)
        self.statusBar().showMessage(f"Клип перемещён на {track['name']} · {clip['timeline_start']:.2f} сек.")

    def set_playhead(self, seconds: float):
        self.playhead = max(0.0, float(seconds))
        self.playhead_label.setText(format_time(self.playhead))
        self.timeline.set_playhead(self.playhead)

    def play_selected(self):
        clip = self._find_clip(self.current_clip_id)
        if not clip or clip.get("kind") != "video":
            QMessageBox.information(self, "Предпросмотр", "Выберите видеоклип на таймлайне.")
            return
        if not Path(clip["path"]).is_file():
            QMessageBox.warning(self, "Предпросмотр", "Исходный файл больше не найден.")
            return
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(clip["path"]))
        self.player.setPosition(int(float(clip["source_start"]) * 1000))
        self.player.play()

    def _toggle_preview(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.play_selected()

    def _preview_position_changed(self, position):
        clip = self._find_clip(self.current_clip_id)
        if not clip or clip.get("kind") != "video":
            return
        seconds = position / 1000.0
        end = float(clip["source_end"])
        if seconds >= end and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            return
        self.set_playhead(float(clip["timeline_start"]) + max(0.0, seconds - float(clip["source_start"])))
        self.preview_time.setText(f"{format_time(seconds)} / {format_time(end)}")

    def _player_error(self, error, message):
        LOGGER.warning("Preview player error %s: %s", error, message)
        if message:
            self.statusBar().showMessage(f"Ошибка предпросмотра: {message}")

    def split_selected_clip(self):
        clip = self._find_clip(self.current_clip_id)
        if not clip:
            QMessageBox.information(self, "Разделить", "Сначала выберите клип.")
            return
        offset = self.playhead - float(clip["timeline_start"])
        duration = float(clip["source_end"]) - float(clip["source_start"])
        if offset <= 0.05 or offset >= duration - 0.05:
            QMessageBox.information(self, "Разделить", "Поставьте курсор внутрь выбранного клипа.")
            return

        left = copy.deepcopy(clip)
        right = copy.deepcopy(clip)
        left["id"] = new_id()
        right["id"] = new_id()
        source_cut = float(clip["source_start"]) + offset
        left["source_end"] = source_cut
        right["source_start"] = source_cut
        right["timeline_start"] = self.playhead
        index = self.clips.index(clip)
        self.clips[index:index + 1] = [left, right]
        self.current_clip_id = right["id"]
        self._mark_dirty()
        self._refresh_timeline()
        self.select_clip(right["id"])
        self.statusBar().showMessage(f"Клип разделён в точке {self.playhead:.2f} сек.")

    def delete_selected_clip(self):
        clip = self._find_clip(self.current_clip_id)
        if not clip:
            return
        old_index = self.clips.index(clip)
        self.clips.pop(old_index)
        self.player.stop()
        self.current_clip_id = self.clips[min(old_index, len(self.clips) - 1)]["id"] if self.clips else None
        self._mark_dirty()
        self._refresh_timeline()
        if self.current_clip_id:
            self.select_clip(self.current_clip_id)
        else:
            self.inspector_name.setText("Клип не выбран")
        self.statusBar().showMessage("Клип удалён.")

    def _project_payload(self):
        return {
            "app": APP_NAME,
            "project_version": PROJECT_VERSION,
            "tracks": self.tracks,
            "clips": self.clips,
            "media_library": list(self.media_library.keys()),
            "playhead": self.playhead,
        }

    def _atomic_write_project(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        backup = path.with_name(path.name + ".bak")
        content = json.dumps(self._project_payload(), ensure_ascii=False, indent=2)
        if path.exists():
            try:
                backup.write_bytes(path.read_bytes())
            except OSError:
                LOGGER.exception("Could not create project backup")
        temp.write_text(content, encoding="utf-8")
        os.replace(temp, path)

    def save_project(self):
        path = self.project_path
        if not path:
            chosen, _ = QFileDialog.getSaveFileName(
                self, "Сохранить проект", "Новый проект.cutstudio", "CutStudio Project (*.cutstudio)"
            )
            if not chosen:
                return
            path = chosen if chosen.lower().endswith(".cutstudio") else chosen + ".cutstudio"
        try:
            self._atomic_write_project(Path(path))
            self.project_path = path
            self.dirty = False
            self._remove_autosave()
            self.statusBar().showMessage(f"Проект сохранён: {path}")
        except Exception as error:
            LOGGER.exception("Project save failed")
            QMessageBox.critical(self, "Ошибка сохранения проекта", str(error))

    def _normalize_loaded_project(self, data: dict):
        version = int(data.get("project_version", 1))
        if version > PROJECT_VERSION:
            raise ValueError(f"Проект создан более новой версией CutStudio (v{version}).")
        if version == 1:
            migrated_tracks = make_default_tracks()
            migrated_clips = []
            cursor = 0.0
            for old in data.get("clips", []):
                path = str(Path(old["path"]).resolve())
                media = inspect_media(path)
                start = max(0.0, float(old.get("start", 0)))
                end = min(float(media.duration), float(old.get("end", media.duration)))
                if end - start < 0.05:
                    continue
                migrated_clips.append({
                    "id": new_id(), "kind": "video", "path": path,
                    "source_start": start, "source_end": end,
                    "media_duration": media.duration,
                    "timeline_start": cursor, "track_id": "v1",
                    "has_audio": media.has_audio, "include_audio": media.has_audio,
                    "volume": 1.0, "fade_in": 0.0, "fade_out": 0.0,
                    "audio_fade_in": 0.0, "audio_fade_out": 0.0,
                    "brightness": 0.0, "contrast": 1.0, "saturation": 1.0,
                })
                cursor += end - start
            return migrated_tracks, migrated_clips, data.get("playhead", 0)

        tracks = data.get("tracks") or make_default_tracks()
        valid_types = {"video", "audio", "title"}
        tracks = [
            {
                "id": str(t.get("id") or new_id()),
                "name": str(t.get("name") or "Track"),
                "type": t.get("type") if t.get("type") in valid_types else "video",
                "muted": bool(t.get("muted", False)),
                "visible": bool(t.get("visible", True)),
            }
            for t in tracks
        ]
        if not tracks:
            tracks = make_default_tracks()
        track_ids = {t["id"] for t in tracks}
        clips = []
        for raw in data.get("clips", []):
            clip = dict(raw)
            kind = clip.get("kind", "video")
            if kind not in {"video", "audio", "title"}:
                continue
            clip["id"] = str(clip.get("id") or new_id())
            clip["kind"] = kind
            clip["source_start"] = max(0.0, float(clip.get("source_start", 0)))
            clip["source_end"] = max(clip["source_start"] + 0.05, float(clip.get("source_end", 1)))
            clip["timeline_start"] = max(0.0, float(clip.get("timeline_start", 0)))
            if clip.get("track_id") not in track_ids:
                expected = "audio" if kind == "audio" else ("title" if kind == "title" else "video")
                candidate = next((t for t in tracks if t["type"] == expected), None)
                if not candidate:
                    candidate = {"id": new_id(), "name": expected.upper() + "1", "type": expected, "muted": False, "visible": True}
                    tracks.append(candidate)
                    track_ids.add(candidate["id"])
                clip["track_id"] = candidate["id"]
            if kind != "title":
                clip["path"] = str(Path(clip.get("path", "")).resolve())
            clips.append(clip)
        return tracks, clips, data.get("playhead", 0)

    def _load_project_file(self, path: Path, recovery: bool = False):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("app") != APP_NAME:
            raise ValueError("Это не проект CutStudio.")
        tracks, clips, playhead = self._normalize_loaded_project(data)

        media_library = {}
        missing = []
        for clip in clips:
            if clip.get("kind") == "title":
                continue
            media_path = clip["path"]
            if not Path(media_path).is_file():
                missing.append(media_path)
                clip["media_duration"] = max(float(clip.get("media_duration", clip["source_end"])), float(clip["source_end"]))
                continue
            if media_path not in media_library:
                info = inspect_media(media_path)
                media_library[media_path] = {
                    "path": media_path, "duration": info.duration,
                    "has_audio": info.has_audio, "has_video": info.has_video,
                }
            info = media_library[media_path]
            clip["media_duration"] = info["duration"]
            clip["has_audio"] = info["has_audio"]
            clip["source_end"] = min(float(clip["source_end"]), info["duration"])
            if clip["source_end"] - float(clip["source_start"]) < 0.05:
                raise ValueError(f"Диапазон клипа некорректен: {media_path}")

        self.player.stop()
        self.tracks = tracks
        self.clips = clips
        self.media_library = media_library
        self.media_list.clear()
        for media in media_library.values():
            kind = "ВИДЕО" if media["has_video"] else "АУДИО"
            item = QListWidgetItem(f"{Path(media['path']).name}\n{kind}  ·  {format_time(media['duration'])}")
            item.setData(Qt.ItemDataRole.UserRole, media["path"])
            self.media_list.addItem(item)
        self.playhead = max(0.0, float(playhead or 0))
        self.current_clip_id = clips[0]["id"] if clips else None
        self.project_path = str(path) if not recovery else self.project_path
        self.dirty = False
        self._refresh_timeline()
        if self.current_clip_id:
            self.select_clip(self.current_clip_id)
        self._reset_history()
        if missing:
            unique_missing = list(dict.fromkeys(missing))
            QMessageBox.warning(
                self, "Не найдены исходные медиафайлы",
                "Часть медиафайлов недоступна. Эти клипы останутся в проекте, но перед экспортом нужно восстановить пути:\n\n"
                + "\n".join(unique_missing[:8]),
            )
        LOGGER.info("Project opened: %s", path)

    def open_project(self):
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Открыть проект", "", "CutStudio Project (*.cutstudio);;JSON (*.json)"
        )
        if not chosen:
            return
        try:
            self._load_project_file(Path(chosen))
            self.statusBar().showMessage(f"Проект открыт: {chosen}")
        except Exception as error:
            LOGGER.exception("Project load failed: %s", chosen)
            QMessageBox.critical(self, "Не удалось открыть проект", str(error))

    def new_project(self):
        if self.dirty:
            answer = QMessageBox.question(
                self, "Новый проект",
                "Есть несохранённые изменения. Сохранить перед созданием нового проекта?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer == QMessageBox.StandardButton.Save:
                self.save_project()
                if self.dirty:
                    return
        self.player.stop()
        self.tracks = make_default_tracks()
        self.clips = []
        self.media_library.clear()
        self.media_list.clear()
        self.project_path = None
        self.current_clip_id = None
        self.playhead = 0.0
        self.dirty = False
        self._remove_autosave()
        self._refresh_timeline()
        self._reset_history()
        self.inspector_name.setText("Клип не выбран")
        self.statusBar().showMessage("Создан новый проект.")

    def _autosave_path(self) -> Path:
        return app_data_dir() / "autosave.cutstudio"

    def _remove_autosave(self):
        try:
            path = self._autosave_path()
            if path.exists():
                path.unlink()
        except OSError:
            LOGGER.exception("Could not remove stale autosave")

    def _autosave(self):
        if not self.dirty or not self.clips:
            self._remove_autosave()
            return
        try:
            self._atomic_write_project(self._autosave_path())
            LOGGER.info("Autosave completed")
        except Exception:
            LOGGER.exception("Autosave failed")

    def _offer_recovery(self):
        path = self._autosave_path()
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not data.get("clips"):
                return
        except Exception:
            LOGGER.exception("Autosave file is invalid")
            return
        answer = QMessageBox.question(
            self, "Восстановление проекта",
            "Найдено автосохранение предыдущей сессии. Восстановить проект?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            try:
                self._load_project_file(path, recovery=True)
                self.project_path = None
                self.dirty = True
                self.statusBar().showMessage("Проект восстановлен из автосохранения. Сохраните его под новым именем.")
            except Exception as error:
                LOGGER.exception("Recovery failed")
                QMessageBox.warning(self, "Ошибка восстановления", str(error))
        else:
            self._remove_autosave()

    def export_project(self):
        if self.worker and self.worker.isRunning():
            return
        if not self.clips:
            QMessageBox.information(self, "Экспорт", "Добавьте клипы или титры на таймлайн.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт видео", "CutStudio_Edit.mp4", "MP4 Video (*.mp4)"
        )
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        profile = self.profile_box.currentData()
        width, height = profile
        fps = int(self.fps_box.currentText().split()[0])

        self.player.pause()
        self.btn_export.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.statusBar().showMessage("Подготовка многодорожечного экспорта…")
        self.worker = ExportWorker(
            self.clips, self.tracks, path, width, height, fps
        )
        self.worker.progress_changed.connect(self._export_progress)
        self.worker.completed.connect(self._export_completed)
        self.worker.failed.connect(self._export_failed)
        self.worker.start()

    def _export_progress(self, value, message):
        self.progress.setValue(value)
        self.statusBar().showMessage(message)

    def _export_completed(self, path):
        self.btn_export.setEnabled(True)
        self.progress.hide()
        QMessageBox.information(
            self, "Экспорт завершён",
            f"Видео успешно сохранено:\n{path}\n\nФормат: MP4 · H.264 / AAC",
        )
        self.statusBar().showMessage("Экспорт завершён.")

    def _export_failed(self, message):
        self.btn_export.setEnabled(True)
        self.progress.hide()
        QMessageBox.critical(self, "Ошибка экспорта", message)
        self.statusBar().showMessage("Экспорт не выполнен. Подробности записаны в журнал.")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "Экспорт выполняется", "Нельзя закрывать CutStudio во время экспорта.")
            event.ignore()
            return
        if self.dirty:
            answer = QMessageBox.question(
                self, "Выход",
                "Сохранить изменения перед выходом?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.StandardButton.Save:
                self.save_project()
                if self.dirty:
                    event.ignore()
                    return
            elif answer == QMessageBox.StandardButton.Discard:
                self._remove_autosave()
        else:
            self._remove_autosave()
        self.player.stop()
        event.accept()


def main():
    smoke_test = "--smoke-test" in sys.argv[1:]
    qt_args = [sys.argv[0]] if smoke_test else sys.argv
    app = QApplication(qt_args)
    app.setApplicationName(APP_NAME)
    install_exception_handler(app)
    window = CutStudioWindow()
    window.show()

    if smoke_test:
        app.processEvents()
        window.close()
        app.processEvents()
        return 0

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
