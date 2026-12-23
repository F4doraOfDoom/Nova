"""Approve drawing bounds in the app frame that the user has already agreed to share."""

from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLayout, QPushButton, QRubberBand, QVBoxLayout

from . import UserError


class Selection(QLabel):
    def __init__(self, pixmap, limit, changed):
        super().__init__()
        self.source = pixmap.size()
        target = self.source.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio)
        size = target.boundedTo(self.source)
        self.setPixmap(
            pixmap.scaled(
                size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        )
        self.setFixedSize(size)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self.changed = changed
        self.origin = None
        self.selection = None

    def update_rect(self, end):
        if self.origin is None:
            return
        box = QRect(self.origin, end).normalized().intersected(self.rect())
        self.band.setGeometry(box)
        sx, sy = self.source.width() / self.width(), self.source.height() / self.height()
        left, top = math.ceil(box.left() * sx), math.ceil(box.top() * sy)
        right, bottom = math.floor((box.right() + 1) * sx), math.floor((box.bottom() + 1) * sy)
        self.selection = (
            (left, top, right, bottom)
            if right - left >= 10 and bottom - top >= 10 and box.width() >= 4 and box.height() >= 4
            else None
        )
        self.changed(self.selection)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = QPoint(event.position().toPoint())
            self.update_rect(self.origin)
            self.band.show()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            self.update_rect(event.position().toPoint())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.origin is not None:
            self.update_rect(event.position().toPoint())
            self.origin = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class CanvasDialog(QDialog):
    def __init__(self, parent, jpeg):
        super().__init__(parent)
        pixels = QPixmap()
        if not pixels.loadFromData(jpeg, "JPEG"):
            raise UserError("The Paint image was unavailable. No stroke was sent.")
        self.setWindowTitle("Nova  ·  Drawing area")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        heading = QLabel("Mark the canvas")
        heading.setObjectName("headline")
        layout.addWidget(heading)
        hint = QLabel(
            "Drag a rectangle inside the document. Exclude toolbars, selection handles and the status bar. "
            "If a selection is active, cancel and choose a brush in Paint first."
        )
        hint.setWordWrap(True)
        hint.setObjectName("small")
        size = self.screen().availableGeometry().size()
        limit = QSize(max(160, min(size.width() - 96, 1160)), max(80, min(size.height() - 276, 760)))
        hint.setFixedWidth(min(limit.width(), max(420, pixels.width())))
        hint.setFixedHeight(hint.heightForWidth(hint.width()) + 4)
        layout.addWidget(hint)
        self.area = Selection(pixels, limit, self.update_state)
        layout.addWidget(self.area, 0, Qt.AlignmentFlag.AlignCenter)
        bottom = QHBoxLayout()
        self.dimensions = QLabel("No area selected")
        self.dimensions.setObjectName("small")
        bottom.addWidget(self.dimensions, 1)
        cancel = QPushButton("Cancel")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        self.approve = QPushButton("Use area")
        self.approve.setObjectName("primary")
        self.approve.setEnabled(False)
        self.approve.setAutoDefault(False)
        self.approve.clicked.connect(self.accept)
        bottom.addWidget(cancel)
        bottom.addWidget(self.approve)
        layout.addLayout(bottom)

    def update_state(self, rect):
        self.approve.setEnabled(bool(rect))
        self.dimensions.setText(f"{rect[2] - rect[0]} × {rect[3] - rect[1]} px" if rect else "No area selected")


def ask(parent, jpeg, decision):
    stop = parent.stop
    if decision.done() or stop.is_set():
        decision.cancel()
        return
    try:
        box = CanvasDialog(parent, jpeg)
    except UserError as e:
        decision.set_exception(e)
        return

    def finish(code):
        if not decision.done():
            try:
                ok = code == QDialog.DialogCode.Accepted and not stop.is_set()
                decision.set_result(box.area.selection if ok else None)
            except RuntimeError:
                pass
        box.deleteLater()

    timer = QTimer(box)
    timer.timeout.connect(lambda: box.reject() if decision.done() or stop.is_set() else None)
    timer.start(125)
    box.finished.connect(finish)
    parent.canvas_box = box
    box.open()
