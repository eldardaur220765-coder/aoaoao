from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QUrl
from PySide6.QtGui import QColor, QBrush, QPen, QFont, QPainter, QPainterPath, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene, QGraphicsItem, QGraphicsRectItem, QStyleOptionGraphicsItem


HEADER_H = 30
TRACK_H = 68
GUTTER_W = 112
CLIP_H = 42


class TimelineClipItem(QGraphicsRectItem):
    def __init__(self, view, clip: dict, track_index: int):
        self.view = view
        self.clip_id = clip["id"]
        self.clip_kind = clip.get("kind", "video")
        self.name = clip.get("text") if self.clip_kind == "title" else Path(clip.get("path", "Clip")).name
        self.color = {
            "video": QColor("#435c91"),
            "audio": QColor("#287c70"),
            "title": QColor("#8060a7"),
        }.get(self.clip_kind, QColor("#52627d"))
        duration = max(0.1, float(clip["source_end"]) - float(clip["source_start"]))
        self.track_index = track_index
        self.duration = duration
        self.source_start = float(clip["source_start"])
        self.source_end = float(clip["source_end"])
        self.media_duration = float(clip.get("media_duration", self.source_end))
        self.timeline_start = max(0.0, float(clip["timeline_start"]))
        self.previous_track_index = track_index
        self._resize_edge = None
        self._resizing = False
        self._resize_press_x = 0.0
        self._resize_original_start = self.source_start
        self._resize_original_end = self.source_end
        self._resize_original_timeline_start = self.timeline_start
        self._resize_original_pos = QPointF()
        self._trim_changed = False
        super().__init__(QRectF(0, 0, max(48, duration * view.pixels_per_second), CLIP_H))
        self.setBrush(QBrush(self.color))
        self.setPen(QPen(self.color.lighter(145), 1.2))
        self.setRadius(6) if hasattr(self, "setRadius") else None
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setZValue(5)
        self.setAcceptHoverEvents(True)
        self.setToolTip(f"{self.name}\n{duration:.2f} сек.")
        self.setPos(GUTTER_W + self.timeline_start * view.pixels_per_second,
                    HEADER_H + track_index * TRACK_H + (TRACK_H - CLIP_H) / 2)

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget=None):
        rect = self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        base = self.color.lighter(110) if self.isSelected() else self.color
        painter.setPen(QPen(QColor("#dce6ff") if self.isSelected() else base.lighter(145), 2 if self.isSelected() else 1))
        painter.setBrush(QBrush(base))
        painter.drawRoundedRect(rect, 6, 6)
        painter.setPen(QPen(QColor(255, 255, 255, 170), 2))
        painter.drawLine(4, 9, 4, int(rect.height() - 9))
        painter.drawLine(int(rect.width() - 4), 9, int(rect.width() - 4), int(rect.height() - 9))

        # Subtle clip-content marks make the timeline easier to scan.
        painter.setPen(QPen(QColor(255, 255, 255, 32), 1))
        x = 8.0
        while x < rect.width() - 6:
            painter.drawLine(int(x), 5, int(x), int(rect.height() - 5))
            x += 24.0

        painter.setPen(QColor("#ffffff"))
        font = QFont("Segoe UI", 8)
        font.setBold(True)
        painter.setFont(font)
        text = self.name.replace("\n", " ")
        available = max(10, int(rect.width() - 14))
        painter.drawText(QRectF(7, 4, available, rect.height() - 8),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, available))

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and self.scene():
            point = QPointF(value)
            min_x = GUTTER_W
            point.setX(max(min_x, point.x()))

            scene_y = max(HEADER_H, point.y() + CLIP_H / 2)
            candidate = int((scene_y - HEADER_H) // TRACK_H)
            candidate = max(0, min(len(self.view.tracks) - 1, candidate))
            candidate = self.view.compatible_track_index(self.clip_kind, candidate)
            point.setY(HEADER_H + candidate * TRACK_H + (TRACK_H - CLIP_H) / 2)
            if not self._resizing:
                point.setX(self.view.snap_scene_x(point.x(), self.clip_id))
            return point
        return super().itemChange(change, value)

    def hoverMoveEvent(self, event):
        x = event.pos().x()
        if x <= 9 or x >= self.rect().width() - 9:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.unsetCursor()
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event):
        self.previous_track_index = self.track_index
        self.view.clipSelected.emit(self.clip_id)
        self._resize_edge = None
        x = event.pos().x()
        if x <= 9:
            self._resize_edge = "left"
        elif x >= self.rect().width() - 9:
            self._resize_edge = "right"

        if self._resize_edge:
            self._resizing = True
            self._trim_changed = False
            self._resize_press_x = event.scenePos().x()
            self._resize_original_start = self.source_start
            self._resize_original_end = self.source_end
            self._resize_original_timeline_start = self.timeline_start
            self._resize_original_pos = QPointF(self.pos())
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        else:
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self._resizing:
            super().mouseMoveEvent(event)
            return

        delta = (event.scenePos().x() - self._resize_press_x) / self.view.pixels_per_second
        if self._resize_edge == "left":
            new_start = max(0.0, min(self._resize_original_end - 0.05, self._resize_original_start + delta))
            applied = new_start - self._resize_original_start
            if abs(applied) > 0.0001:
                self.source_start = new_start
                self.timeline_start = max(0.0, self._resize_original_timeline_start + applied)
                self.setPos(
                    self._resize_original_pos.x() + applied * self.view.pixels_per_second,
                    self._resize_original_pos.y(),
                )
                self.setRect(0, 0, max(48, (self.source_end - self.source_start) * self.view.pixels_per_second), CLIP_H)
                self._trim_changed = True
        elif self._resize_edge == "right":
            new_end = max(self._resize_original_start + 0.05,
                          min(self.media_duration, self._resize_original_end + delta))
            if abs(new_end - self._resize_original_end) > 0.0001:
                self.source_end = new_end
                self.setRect(0, 0, max(48, (self.source_end - self.source_start) * self.view.pixels_per_second), CLIP_H)
                self._trim_changed = True
        event.accept()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self._resizing:
            self._resizing = False
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
            if self._trim_changed:
                self.view.clipTrimmed.emit(
                    self.clip_id, self.source_start, self.source_end,
                    max(0.0, (self.pos().x() - GUTTER_W) / self.view.pixels_per_second),
                )
            self._resize_edge = None
            self._trim_changed = False
        else:
            self.view._clip_released(self)


class TimelineView(QGraphicsView):
    clipSelected = Signal(str)
    clipMoved = Signal(str, str, float)
    clipTrimmed = Signal(str, float, float, float)
    playheadChanged = Signal(float)
    mediaDropped = Signal(str, str, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tracks: list[dict] = []
        self.clips: list[dict] = []
        self.pixels_per_second = 84.0
        self.total_duration = 60.0
        self.clip_items: dict[str, TimelineClipItem] = {}
        self.playhead_line = None

        self.timeline_scene = QGraphicsScene(self)
        self.setScene(self.timeline_scene)
        self.setAcceptDrops(True)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setBackgroundBrush(QColor("#111722"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setMinimumHeight(285)
        self.setStyleSheet("QGraphicsView { border: 1px solid #2a3445; border-radius: 8px; }")

    def compatible_track_index(self, clip_kind: str, preferred: int) -> int:
        wanted = "audio" if clip_kind == "audio" else ("title" if clip_kind == "title" else "video")
        if 0 <= preferred < len(self.tracks) and self.tracks[preferred].get("type") == wanted:
            return preferred
        candidates = [i for i, track in enumerate(self.tracks) if track.get("type") == wanted]
        return candidates[0] if candidates else max(0, min(preferred, len(self.tracks) - 1))

    def track_id_for_kind(self, clip_kind: str) -> str:
        wanted = "audio" if clip_kind == "audio" else ("title" if clip_kind == "title" else "video")
        for track in self.tracks:
            if track.get("type") == wanted:
                return track["id"]
        raise ValueError(f"Нет дорожки типа {wanted}")

    def set_project(self, tracks: list[dict], clips: list[dict], selected_id: str | None = None):
        self.tracks = tracks
        self.clips = clips
        end = max(
            (float(c.get("timeline_start", 0)) + float(c.get("source_end", 0)) - float(c.get("source_start", 0)) for c in clips),
            default=0.0,
        )
        self.total_duration = max(30.0, end + 10.0)
        self._rebuild(selected_id)

    def _rebuild(self, selected_id: str | None = None):
        self.timeline_scene.clear()
        self.clip_items.clear()
        width = GUTTER_W + self.total_duration * self.pixels_per_second + 120
        height = HEADER_H + max(1, len(self.tracks)) * TRACK_H + 4
        self.timeline_scene.setSceneRect(0, 0, width, height)

        self.timeline_scene.addRect(0, 0, width, HEADER_H, QPen(Qt.PenStyle.NoPen), QBrush(QColor("#1c2533")))
        for second in range(0, int(self.total_duration) + 1):
            x = GUTTER_W + second * self.pixels_per_second
            if second % 5 == 0:
                line_pen = QPen(QColor("#364154"), 1)
                self.timeline_scene.addLine(x, HEADER_H, x, height, line_pen)
                label = self.timeline_scene.addText(self._ruler_label(second), QFont("Segoe UI", 8))
                label.setDefaultTextColor(QColor("#aab5c8"))
                label.setPos(x + 4, 5)
            elif second % 1 == 0:
                self.timeline_scene.addLine(x, HEADER_H, x, height, QPen(QColor("#222d3c"), 1))

        for index, track in enumerate(self.tracks):
            y = HEADER_H + index * TRACK_H
            track_color = QColor("#171f2b") if index % 2 == 0 else QColor("#141c27")
            self.timeline_scene.addRect(0, y, width, TRACK_H, QPen(QColor("#283446"), 1), QBrush(track_color))
            self.timeline_scene.addRect(0, y, GUTTER_W - 2, TRACK_H, QPen(Qt.PenStyle.NoPen), QBrush(QColor("#202a39")))
            track_name = track.get("name", track["id"])
            if track.get("type") == "audio" and track.get("muted", False):
                track_name += " · MUTED"
            elif track.get("type") != "audio" and not track.get("visible", True):
                track_name += " · HIDDEN"
            name = self.timeline_scene.addText(track_name, QFont("Segoe UI", 8, QFont.Weight.Bold))
            name.setDefaultTextColor(QColor("#d7dfed"))
            name.setPos(12, y + 22)
            kind = self.timeline_scene.addText(track.get("type", "").upper())
            kind.setDefaultTextColor(QColor("#8290a6"))
            kind.setFont(QFont("Segoe UI", 7))
            kind.setPos(12, y + 39)

        track_indexes = {track["id"]: i for i, track in enumerate(self.tracks)}
        for clip in self.clips:
            track_index = track_indexes.get(clip.get("track_id"), self.compatible_track_index(clip.get("kind", "video"), 0))
            item = TimelineClipItem(self, clip, track_index)
            self.timeline_scene.addItem(item)
            self.clip_items[clip["id"]] = item
            if clip["id"] == selected_id:
                item.setSelected(True)

        self.playhead_line = self.timeline_scene.addLine(
            GUTTER_W, HEADER_H - 2, GUTTER_W, height,
            QPen(QColor("#ff5e76"), 2),
        )
        self.playhead_line.setZValue(20)
        self.set_playhead(0.0)

    @staticmethod
    def _ruler_label(seconds: int) -> str:
        minutes, secs = divmod(seconds, 60)
        return f"{minutes:02d}:{secs:02d}"

    def snap_scene_x(self, x: float, clip_id: str) -> float:
        seconds = max(0.0, (x - GUTTER_W) / self.pixels_per_second)
        candidates = [0.0]
        for clip in self.clips:
            if clip["id"] == clip_id:
                continue
            start = float(clip.get("timeline_start", 0))
            end = start + float(clip["source_end"]) - float(clip["source_start"])
            candidates.extend((start, end))
        snap_seconds = seconds
        for candidate in candidates:
            if abs(seconds - candidate) <= 0.12:
                snap_seconds = candidate
                break
        return GUTTER_W + snap_seconds * self.pixels_per_second

    def _clip_released(self, item: TimelineClipItem):
        point = item.pos()
        track_index = max(0, min(len(self.tracks) - 1, int((point.y() - HEADER_H) // TRACK_H)))
        track_index = self.compatible_track_index(item.clip_kind, track_index)
        track = self.tracks[track_index]
        seconds = max(0.0, (point.x() - GUTTER_W) / self.pixels_per_second)
        item.track_index = track_index
        item.setPos(GUTTER_W + seconds * self.pixels_per_second,
                    HEADER_H + track_index * TRACK_H + (TRACK_H - CLIP_H) / 2)
        self.clipMoved.emit(item.clip_id, track["id"], seconds)

    def set_playhead(self, seconds: float, notify: bool = False):
        seconds = max(0.0, float(seconds))
        if self.playhead_line is not None:
            x = GUTTER_W + seconds * self.pixels_per_second
            self.playhead_line.setLine(x, HEADER_H - 2, x, self.timeline_scene.sceneRect().height())
            if notify:
                self.playheadChanged.emit(seconds)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            self.pixels_per_second = max(30.0, min(240.0, self.pixels_per_second + (8 if delta > 0 else -8)))
            selected = next((item.clip_id for item in self.clip_items.values() if item.isSelected()), None)
            self._rebuild(selected)
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            scene_point = self.mapToScene(event.position().toPoint())
            hit_clip = any(isinstance(item, TimelineClipItem) for item in self.timeline_scene.items(scene_point))
            if scene_point.x() >= GUTTER_W and not hit_clip:
                seconds = (scene_point.x() - GUTTER_W) / self.pixels_per_second
                self.set_playhead(seconds, notify=True)
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent):
        urls = event.mimeData().urls()
        scene_point = self.mapToScene(event.position().toPoint())
        index = max(0, min(len(self.tracks) - 1, int((scene_point.y() - HEADER_H) // TRACK_H)))
        track_id = self.tracks[index]["id"] if self.tracks else ""
        timeline_start = max(0.0, (scene_point.x() - GUTTER_W) / self.pixels_per_second)
        for url in urls:
            if url.isLocalFile():
                self.mediaDropped.emit(url.toLocalFile(), track_id, timeline_start)
        event.acceptProposedAction()
