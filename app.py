from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QThread, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QSplitter, QListWidget, QListWidgetItem, QPushButton, QLabel,
    QFileDialog, QMessageBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QGroupBox, QDoubleSpinBox, QSlider, QProgressBar,
    QAbstractItemView, QFrame,
)

from cutstudio.media import inspect_media, format_time
from cutstudio.render import export_video


APP_NAME = "CutStudio"


class ExportWorker(QThread):
    progress_changed = Signal(int, str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, clips, output_path, music_path, music_volume):
        super().__init__()
        self.clips = [dict(clip) for clip in clips]
        self.output_path = output_path
        self.music_path = music_path
        self.music_volume = music_volume

    def run(self):
        try:
            export_video(
                self.clips,
                self.output_path,
                self.music_path,
                self.music_volume,
                lambda value, message: self.progress_changed.emit(value, message),
            )
            self.completed.emit(self.output_path)
        except Exception as error:
            self.failed.emit(str(error))


class CutStudioWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CutStudio — видеоредактор")
        self.resize(1440, 900)
        self.setMinimumSize(1050, 680)

        self.media_library: dict[str, dict] = {}
        self.clips: list[dict] = []
        self.music_path: str | None = None
        self.project_path: str | None = None
        self.current_clip_index = -1
        self._loading_trim = False
        self.worker: ExportWorker | None = None

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.video_widget = QVideoWidget()
        self.player.setVideoOutput(self.video_widget)
        self.player.positionChanged.connect(self._check_trim_boundary)
        self.player.errorOccurred.connect(self._player_error)

        self._build_ui()
        self._apply_theme()
        self.statusBar().showMessage("Готово. Импортируйте видео, чтобы начать монтаж.")

    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        brand = QLabel("CUTSTUDIO")
        brand.setObjectName("brand")
        subtitle = QLabel("Видеомонтаж")
        subtitle.setObjectName("muted")
        top.addWidget(brand)
        top.addWidget(subtitle)
        top.addStretch(1)

        self.btn_new = QPushButton("Новый проект")
        self.btn_open = QPushButton("Открыть проект")
        self.btn_save = QPushButton("Сохранить проект")
        self.btn_export = QPushButton("Экспорт MP4")
        self.btn_export.setObjectName("primary")
        top.addWidget(self.btn_new)
        top.addWidget(self.btn_open)
        top.addWidget(self.btn_save)
        top.addWidget(self.btn_export)
        layout.addLayout(top)

        workspace = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self._section_label("МЕДИАБИБЛИОТЕКА"))
        self.media_list = QListWidget()
        self.media_list.itemDoubleClicked.connect(self._add_media_item)
        left_layout.addWidget(self.media_list, 1)
        self.btn_import = QPushButton("＋ Импорт видео")
        self.btn_add_clip = QPushButton("Добавить в монтаж")
        left_layout.addWidget(self.btn_import)
        left_layout.addWidget(self.btn_add_clip)
        left.setMinimumWidth(230)
        workspace.addWidget(left)

        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(8, 0, 8, 0)
        preview_layout.addWidget(self._section_label("ПРЕДПРОСМОТР"))
        video_frame = QFrame()
        video_frame.setObjectName("videoFrame")
        video_layout = QVBoxLayout(video_frame)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.addWidget(self.video_widget)
        preview_layout.addWidget(video_frame, 1)
        controls = QHBoxLayout()
        self.btn_play = QPushButton("▶ Воспроизвести")
        self.btn_stop = QPushButton("■ Стоп")
        self.preview_time = QLabel("00:00 / 00:00")
        self.preview_time.setObjectName("muted")
        controls.addWidget(self.btn_play)
        controls.addWidget(self.btn_stop)
        controls.addStretch(1)
        controls.addWidget(self.preview_time)
        preview_layout.addLayout(controls)
        self.player.positionChanged.connect(self._update_preview_time)
        self.player.durationChanged.connect(self._update_preview_duration)
        workspace.addWidget(preview_panel)

        inspector = QWidget()
        inspector_layout = QVBoxLayout(inspector)
        inspector_layout.setContentsMargins(0, 0, 0, 0)
        inspector_layout.addWidget(self._section_label("СВОЙСТВА КЛИПА"))

        trim_group = QGroupBox("Обрезка")
        trim_layout = QVBoxLayout(trim_group)
        trim_layout.addWidget(QLabel("Начало фрагмента (сек.)"))
        self.trim_start = QDoubleSpinBox()
        self.trim_start.setRange(0, 999999)
        self.trim_start.setDecimals(2)
        self.trim_start.setSingleStep(0.5)
        trim_layout.addWidget(self.trim_start)
        trim_layout.addWidget(QLabel("Конец фрагмента (сек.)"))
        self.trim_end = QDoubleSpinBox()
        self.trim_end.setRange(0.05, 999999)
        self.trim_end.setDecimals(2)
        self.trim_end.setSingleStep(0.5)
        trim_layout.addWidget(self.trim_end)
        self.btn_apply_trim = QPushButton("Применить обрезку")
        trim_layout.addWidget(self.btn_apply_trim)
        inspector_layout.addWidget(trim_group)

        music_group = QGroupBox("Музыкальная дорожка")
        music_layout = QVBoxLayout(music_group)
        self.music_label = QLabel("Музыка не добавлена")
        self.music_label.setWordWrap(True)
        self.music_label.setObjectName("muted")
        self.btn_music = QPushButton("＋ Добавить аудио")
        music_layout.addWidget(self.music_label)
        music_layout.addWidget(self.btn_music)
        music_layout.addWidget(QLabel("Громкость музыки"))
        self.music_volume = QSlider(Qt.Orientation.Horizontal)
        self.music_volume.setRange(0, 100)
        self.music_volume.setValue(22)
        music_layout.addWidget(self.music_volume)
        inspector_layout.addWidget(music_group)
        inspector_layout.addStretch(1)
        inspector.setMinimumWidth(220)
        inspector.setMaximumWidth(290)
        workspace.addWidget(inspector)

        workspace.setStretchFactor(0, 1)
        workspace.setStretchFactor(1, 3)
        workspace.setStretchFactor(2, 1)
        layout.addWidget(workspace, 3)

        timeline_header = QHBoxLayout()
        timeline_header.addWidget(self._section_label("МОНТАЖНАЯ ПОСЛЕДОВАТЕЛЬНОСТЬ"))
        timeline_header.addStretch(1)
        self.btn_up = QPushButton("↑ Выше")
        self.btn_down = QPushButton("↓ Ниже")
        self.btn_remove = QPushButton("Удалить клип")
        timeline_header.addWidget(self.btn_up)
        timeline_header.addWidget(self.btn_down)
        timeline_header.addWidget(self.btn_remove)
        layout.addLayout(timeline_header)

        self.timeline = QTableWidget(0, 4)
        self.timeline.setHorizontalHeaderLabels(["Клип", "Начало", "Конец", "Длительность"])
        self.timeline.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 4):
            self.timeline.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.timeline.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.timeline.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.timeline.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.timeline.verticalHeader().setVisible(False)
        self.timeline.setMinimumHeight(155)
        self.timeline.itemSelectionChanged.connect(self._timeline_selection_changed)
        layout.addWidget(self.timeline, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.setCentralWidget(root)

        self.btn_import.clicked.connect(self.import_videos)
        self.btn_add_clip.clicked.connect(self.add_selected_media)
        self.btn_play.clicked.connect(self.play_selected)
        self.btn_stop.clicked.connect(self.player.pause)
        self.btn_apply_trim.clicked.connect(self.apply_trim)
        self.btn_music.clicked.connect(self.choose_music)
        self.btn_up.clicked.connect(lambda: self.move_clip(-1))
        self.btn_down.clicked.connect(lambda: self.move_clip(1))
        self.btn_remove.clicked.connect(self.remove_clip)
        self.btn_export.clicked.connect(self.export_project)
        self.btn_save.clicked.connect(self.save_project)
        self.btn_open.clicked.connect(self.open_project)
        self.btn_new.clicked.connect(self.new_project)

    def _section_label(self, text):
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def _apply_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #101319; color: #e8ebf2; font-family: Segoe UI, Arial; font-size: 10pt; }
            QLabel#brand { color: #f4f6fb; font-size: 19pt; font-weight: 800; letter-spacing: 2px; }
            QLabel#section { color: #8e9aaf; font-size: 9pt; font-weight: 700; padding: 5px 0; }
            QLabel#muted { color: #8792a5; }
            QPushButton { background: #222936; border: 1px solid #303a4b; border-radius: 7px; padding: 8px 11px; color: #e8ebf2; }
            QPushButton:hover { background: #2e394a; }
            QPushButton#primary { background: #6d5dfc; border-color: #6d5dfc; color: white; font-weight: 700; padding: 9px 16px; }
            QPushButton#primary:hover { background: #7d70ff; }
            QListWidget, QTableWidget { background: #171d27; border: 1px solid #2a3342; border-radius: 8px; gridline-color: #273142; }
            QListWidget::item { padding: 8px; border-bottom: 1px solid #252e3c; }
            QListWidget::item:selected, QTableWidget::item:selected { background: #413c78; }
            QHeaderView::section { background: #202735; color: #aeb8ca; border: 0; padding: 8px; }
            QGroupBox { border: 1px solid #2a3342; border-radius: 8px; margin-top: 12px; padding: 12px 9px 9px; font-weight: 600; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #aeb8ca; }
            QDoubleSpinBox { background: #171d27; border: 1px solid #303a4b; border-radius: 6px; padding: 6px; }
            QSlider::groove:horizontal { height: 5px; background: #30394a; border-radius: 2px; }
            QSlider::handle:horizontal { background: #8b80ff; width: 14px; margin: -5px 0; border-radius: 7px; }
            QProgressBar { background: #202735; border: 0; border-radius: 4px; height: 8px; text-align: center; }
            QProgressBar::chunk { background: #7567ff; border-radius: 4px; }
            QStatusBar { color: #8792a5; }
            QFrame#videoFrame { background: #080a0e; border: 1px solid #293142; border-radius: 8px; }
        """)

    def import_videos(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Импорт видео", "",
            "Видео (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv);;Все файлы (*.*)",
        )
        self._add_paths_to_library(paths)

    def _add_paths_to_library(self, paths):
        added = 0
        for path in paths:
            if path in self.media_library:
                continue
            try:
                info = inspect_media(path)
                self.media_library[info.path] = {
                    "path": info.path,
                    "duration": info.duration,
                    "has_audio": info.has_audio,
                }
                item = QListWidgetItem(f"{Path(path).name}\n{format_time(info.duration)}")
                item.setData(Qt.ItemDataRole.UserRole, info.path)
                self.media_list.addItem(item)
                added += 1
            except Exception as error:
                QMessageBox.warning(self, "Не удалось импортировать файл", f"{Path(path).name}\n\n{error}")
        self.statusBar().showMessage(f"Импортировано файлов: {added}" if added else "Новые файлы не добавлены.")

    def _add_media_item(self, item=None):
        item = item or self.media_list.currentItem()
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        media = self.media_library.get(path)
        if not media:
            return
        self.clips.append({
            "path": path,
            "start": 0.0,
            "end": float(media["duration"]),
            "has_audio": bool(media["has_audio"]),
        })
        self._refresh_timeline()
        self.timeline.selectRow(len(self.clips) - 1)
        self.statusBar().showMessage(f"Добавлен клип: {Path(path).name}")

    def add_selected_media(self):
        self._add_media_item()

    def _refresh_timeline(self):
        self.timeline.setRowCount(len(self.clips))
        for row, clip in enumerate(self.clips):
            duration = max(0.0, float(clip["end"]) - float(clip["start"]))
            values = [
                Path(clip["path"]).name,
                f"{clip['start']:.2f} с",
                f"{clip['end']:.2f} с",
                format_time(duration),
            ]
            for column, value in enumerate(values):
                self.timeline.setItem(row, column, QTableWidgetItem(value))
        if self.clips:
            total = sum(float(c["end"]) - float(c["start"]) for c in self.clips)
            self.statusBar().showMessage(f"Клипов: {len(self.clips)}  •  Длительность монтажа: {format_time(total)}")

    def _selected_index(self):
        rows = self.timeline.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _timeline_selection_changed(self):
        index = self._selected_index()
        self.current_clip_index = index
        if index < 0 or index >= len(self.clips):
            return
        clip = self.clips[index]
        self._loading_trim = True
        self.trim_start.setValue(float(clip["start"]))
        self.trim_end.setValue(float(clip["end"]))
        self._loading_trim = False
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(clip["path"]))
        self.player.setPosition(int(float(clip["start"]) * 1000))
        self.preview_time.setText(f"{format_time(clip['start'])} / {format_time(clip['end'])}")

    def apply_trim(self):
        index = self._selected_index()
        if index < 0:
            QMessageBox.information(self, "Обрезка", "Сначала выберите клип на монтажной последовательности.")
            return
        start = self.trim_start.value()
        end = self.trim_end.value()
        media = self.media_library.get(self.clips[index]["path"])
        maximum = float(media["duration"]) if media else float(self.clips[index]["end"])
        if start < 0 or end > maximum or end - start < 0.05:
            QMessageBox.warning(self, "Некорректная обрезка", "Проверьте начало и конец фрагмента.")
            return
        self.clips[index]["start"] = start
        self.clips[index]["end"] = end
        self._refresh_timeline()
        self.timeline.selectRow(index)
        self.player.setPosition(int(start * 1000))

    def move_clip(self, offset):
        index = self._selected_index()
        target = index + offset
        if index < 0 or target < 0 or target >= len(self.clips):
            return
        self.clips[index], self.clips[target] = self.clips[target], self.clips[index]
        self._refresh_timeline()
        self.timeline.selectRow(target)

    def remove_clip(self):
        index = self._selected_index()
        if index < 0:
            return
        self.clips.pop(index)
        self.player.stop()
        self.current_clip_index = -1
        self._refresh_timeline()
        if self.clips:
            self.timeline.selectRow(min(index, len(self.clips) - 1))

    def play_selected(self):
        index = self._selected_index()
        if index < 0:
            QMessageBox.information(self, "Предпросмотр", "Выберите клип на монтажной последовательности.")
            return
        if self.player.source().isEmpty() or self.current_clip_index != index:
            self._timeline_selection_changed()
        clip = self.clips[index]
        self.player.setPosition(int(float(clip["start"]) * 1000))
        self.player.play()

    def _check_trim_boundary(self, position):
        index = self._selected_index()
        if index >= 0 and index < len(self.clips):
            end_ms = int(float(self.clips[index]["end"]) * 1000)
            if position >= end_ms and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()

    def _update_preview_time(self, position):
        duration = self.player.duration()
        self.preview_time.setText(f"{format_time(position / 1000)} / {format_time(duration / 1000)}")

    def _update_preview_duration(self, duration):
        self.preview_time.setText(f"00:00 / {format_time(duration / 1000)}")

    def _player_error(self, error, message):
        if message:
            self.statusBar().showMessage(f"Предпросмотр: {message}")

    def choose_music(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Добавить музыкальную дорожку", "",
            "Аудио (*.mp3 *.wav *.aac *.m4a *.flac *.ogg);;Все файлы (*.*)",
        )
        if path:
            self.music_path = str(Path(path).resolve())
            self.music_label.setText(Path(path).name)
            self.statusBar().showMessage("Музыкальная дорожка добавлена. Она будет смешана с аудио клипов при экспорте.")

    def _project_data(self):
        return {
            "app": APP_NAME,
            "project_version": 1,
            "clips": self.clips,
            "music_path": self.music_path,
            "music_volume": self.music_volume.value(),
        }

    def save_project(self):
        path = self.project_path
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Сохранить проект", "Мой проект.cutstudio", "CutStudio (*.cutstudio)")
        if not path:
            return
        try:
            Path(path).write_text(json.dumps(self._project_data(), ensure_ascii=False, indent=2), encoding="utf-8")
            self.project_path = path
            self.statusBar().showMessage(f"Проект сохранён: {path}")
        except Exception as error:
            QMessageBox.critical(self, "Ошибка сохранения", str(error))

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть проект", "", "CutStudio (*.cutstudio *.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data.get("app") != APP_NAME:
                raise ValueError("Это не проект CutStudio.")
            loaded_clips = data.get("clips", [])
            for clip in loaded_clips:
                media = inspect_media(clip["path"])
                clip["has_audio"] = media.has_audio
                clip["start"] = max(0.0, float(clip["start"]))
                clip["end"] = min(float(media.duration), float(clip["end"]))
                if clip["end"] - clip["start"] < 0.05:
                    raise ValueError(f"Некорректный диапазон клипа: {clip['path']}")
                self.media_library[media.path] = {
                    "path": media.path, "duration": media.duration, "has_audio": media.has_audio,
                }
            self.media_list.clear()
            for media in self.media_library.values():
                item = QListWidgetItem(f"{Path(media['path']).name}\n{format_time(media['duration'])}")
                item.setData(Qt.ItemDataRole.UserRole, media["path"])
                self.media_list.addItem(item)
            self.clips = loaded_clips
            self.music_path = data.get("music_path") if data.get("music_path") and Path(data["music_path"]).is_file() else None
            self.music_label.setText(Path(self.music_path).name if self.music_path else "Музыка не добавлена")
            self.music_volume.setValue(int(data.get("music_volume", 22)))
            self.project_path = path
            self.player.stop()
            self._refresh_timeline()
            if self.clips:
                self.timeline.selectRow(0)
            self.statusBar().showMessage(f"Проект открыт: {path}")
        except Exception as error:
            QMessageBox.critical(self, "Не удалось открыть проект", str(error))

    def new_project(self):
        if self.clips and QMessageBox.question(
            self, "Новый проект", "Очистить текущий проект? Несохранённые изменения будут потеряны."
        ) != QMessageBox.StandardButton.Yes:
            return
        self.player.stop()
        self.clips.clear()
        self.music_path = None
        self.project_path = None
        self.music_label.setText("Музыка не добавлена")
        self._refresh_timeline()
        self.statusBar().showMessage("Создан новый проект.")

    def export_project(self):
        if self.worker and self.worker.isRunning():
            return
        if not self.clips:
            QMessageBox.information(self, "Экспорт", "Добавьте хотя бы один клип в монтажную последовательность.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт видео", "CutStudio_export.mp4", "Видео MP4 (*.mp4)")
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        self.btn_export.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.statusBar().showMessage("Подготовка экспорта…")
        self.worker = ExportWorker(
            self.clips, path, self.music_path, self.music_volume.value() / 100.0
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
        QMessageBox.information(self, "Экспорт завершён", f"Видео сохранено:\n{path}")
        self.statusBar().showMessage("Экспорт завершён.")

    def _export_failed(self, message):
        self.btn_export.setEnabled(True)
        self.progress.hide()
        QMessageBox.critical(self, "Ошибка экспорта", message)
        self.statusBar().showMessage("Экспорт не выполнен.")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "Экспорт выполняется", "Дождитесь завершения экспорта перед закрытием CutStudio.")
            event.ignore()
            return
        self.player.stop()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = CutStudioWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
