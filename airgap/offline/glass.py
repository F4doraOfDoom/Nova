"""Nova's local glass material. A cached, downsampled copy of our own wallpaper provides diffusion.
The sky uses a local image, layered starlight and a pointer reflection. No desktop capture.
"""

from __future__ import annotations

import math
import sys
import time

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QLabel,
    QPushButton,
    QStackedWidget,
    QWidget,
)

from . import RUNTIME


def allows_motion():
    if sys.platform != "win32":
        return True
    import ctypes as ct

    enabled = ct.c_int()
    return bool(ct.windll.user32.SystemParametersInfoW(0x1042, 0, ct.byref(enabled), 0) and enabled.value)


class Sky(QWidget):
    """A restrained translucent graphite workspace with a separate brand rail."""

    def __init__(self):
        super().__init__()
        self.image = QPixmap(str(RUNTIME / "galaxy.jpg"))
        self.clear = True
        self.rail = 206
        self.cache = QPixmap()
        self.busy = False
        self.phase = self.px = self.py = 0.0
        self.checked = self.last = 0.0
        self.drift = QTimer(self)
        self.drift.setInterval(42)
        self.drift.timeout.connect(self.advance)
        self.motion = True

    def animate(self, busy=None):
        if busy is not None:
            self.busy = busy
        active = (
            self.clear
            and self.motion
            and self.isVisible()
            and self.rail > 100
            and self.height() >= 465
            and not self.window().isMinimized()
            and not self.busy
            and not remote()
            and allows_motion()
        )
        if active and not self.drift.isActive():
            self.last = self.checked = time.perf_counter()
            self.drift.start()
        elif not active:
            self.drift.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.animate()

    def hideEvent(self, event):
        self.drift.stop()
        super().hideEvent(event)

    def field(self):
        # Paint only a band of the interface on each tick, not the editor or title bar.
        return QRect(
            0,
            self.height() - min(365, max(110, self.height() - 233)),
            min(self.width(), self.rail + 310),
            min(365, max(110, self.height() - 233)),
        )

    def advance(self):
        now = time.perf_counter()
        if now - self.checked > 1.2:
            self.checked = now
            self.animate()
            if not self.drift.isActive():
                return
        dt = min(0.08, max(0, now - self.last))
        self.last = now
        self.phase = (self.phase + dt) % (200 * math.pi)
        point = self.mapFromGlobal(QCursor.pos())
        x = y = 0
        if self.rect().contains(point):
            x = 2 * point.x() / max(1, self.width()) - 1
            y = 2 * point.y() / max(1, self.height()) - 1
        mix = 1 - math.exp(-dt * 5.5)
        self.px += (x - self.px) * mix
        self.py += (y - self.py) * mix
        self.update(self.field())

    def galaxy(self, p):
        bounds = self.field()
        if self.rail <= 100 or self.image.isNull() or bounds.height() < 90:
            return
        w, h = bounds.width(), bounds.height()
        if self.cache.width() != w + 54 or self.cache.height() != h + 42:
            self.cache = QPixmap(w + 54, h + 42)
            self.cache.fill(Qt.GlobalColor.transparent)
            art = QPainter(self.cache)
            art.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            # Place the bright arm in the rail, keeping the centre calm.
            side = max(240, min(397, h * 1.18))
            ratio = self.image.width() / self.image.height()
            self.star = QPointF(self.rail * 0.58 + 27, h * 0.48 + 21)
            art.drawPixmap(
                QRectF(self.star.x() - side * ratio * 0.735, self.star.y() - side * 0.124, side * ratio, side),
                self.image,
                QRectF(self.image.rect()),
            )
            art.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            shade = QLinearGradient(0, 0, w, 0)
            for t, a in ((0, 120), (0.28, 117), (0.52, 30), (0.78, 15), (1, 0)):
                shade.setColorAt(t, QColor(0, 0, 0, a))
            art.fillRect(self.cache.rect(), shade)
            fade = QLinearGradient(0, 20, 0, h + 22)
            for t, a in ((0, 0), (0.24, 86), (0.58, 236), (0.87, 78), (1, 0)):
                fade.setColorAt(t, QColor(0, 0, 0, a))
            art.fillRect(self.cache.rect(), fade)
            art.end()
        p.save()
        p.setClipRect(bounds, Qt.ClipOperation.IntersectClip)
        p.translate(bounds.x(), bounds.y())
        t, x, y = (self.phase, self.px, self.py) if self.clear else (0, 0, 0)
        dx = 16 * math.sin(t * 0.18) + 9 * x
        dy = 11 * math.sin(t * 0.24) + 6 * y
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(QPointF(dx - 27, dy - 21), self.cache)
        if self.clear:
            for cx, cy, radius, color in (
                (self.rail * 0.64 + dx * 2.9, h * 0.58 + dy * 2.2, min(h * 0.41, 136), QColor(84, 82, 255, 34)),
                (
                    self.rail * 0.62 - dx * 1.7,
                    h * 0.52 - dy * 1.8,
                    min(h * 0.43, 106),
                    QColor(69, 166, 255, 22),
                ),
            ):
                point = QPointF(cx, cy)
                shine = QRadialGradient(point, radius)
                shine.setColorAt(0, color)
                shine.setColorAt(1, QColor(color.red(), color.green(), color.blue(), 0))
                p.fillRect(QRectF(cx - radius, cy - radius, 2 * radius, 2 * radius), shine)
            gleam = self.star + QPointF(dx - 27, dy - 21)
            rim = QRadialGradient(gleam, 21 + 3 * math.sin(t * 0.82))
            rim.setColorAt(0, QColor(247, 235, 255, 138))
            rim.setColorAt(0.13, QColor(174, 156, 255, 70))
            rim.setColorAt(1, QColor(146, 140, 255, 0))
            p.fillRect(QRectF(gleam.x() - 25, gleam.y() - 25, 50, 50), rim)
            # A sparse second plane makes the glass feel deeper than the nebula.
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(34):
                depth = 0.35 + (i % 5) * 0.22
                xpos = (i * 0.618034 % 1) * self.rail + dx * depth
                ypos = (0.27 + 0.48 * ((i * 0.414214) % 1)) * h + dy * depth
                alpha = int(53 + 27 * math.sin(i * 3.8 + t * (0.2 + i % 4 * 0.08)))
                p.setBrush(QColor(197, 220, 255, alpha))
                size = 0.28 + depth * 0.48
                p.drawEllipse(QPointF(xpos, ypos), size, size)
        p.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        outline = QPainterPath()
        outline.addRoundedRect(rect, 10, 10)
        p.setClipPath(outline)
        p.fillRect(self.rect(), QColor(22, 26, 33, 234 if self.clear else 255))
        p.fillRect(0, 0, self.rail, self.height(), QColor(13, 18, 25, 212 if self.clear else 255))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        self.galaxy(p)
        p.setPen(QColor(202, 218, 240, 29))
        p.drawLine(self.rail, 0, self.rail, self.height())
        p.drawLine(self.rail, 62, self.width(), 62)
        p.setClipping(False)
        p.setPen(QPen(QColor(189, 205, 224, 69), 1))
        p.drawPath(outline)
        p.end()


class Button(QPushButton):
    """Activate the focused control with Enter. Holding Enter cannot approve a new dialog."""

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if (
                self.hasFocus()
                and not event.isAutoRepeat()
                and not (event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier)
            ):
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class Pages(QStackedWidget):
    """Vertical navigation with keyboard switching and a narrow icon rail."""

    def __init__(self, rail, title, brand, version, model):
        super().__init__()
        self.rail, self.title = rail, title
        self.brand, self.version, self.model = brand, version, model
        self.buttons = []
        self.groups = []
        self.compact = False
        self.currentChanged.connect(self.changed)
        for key, delta in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
            QShortcut(QKeySequence(key), self, activated=lambda d=delta: self.cycle(d))

    def addTab(self, page, icon, title):
        idx = len(self.buttons)
        if idx in (0, 2):
            group = QLabel("WORKSPACE" if not idx else "SYSTEM")
            group.setObjectName("navHeading")
            if idx:
                self.rail.addSpacing(14)
            self.rail.addWidget(group)
            self.groups.append(group)
        button = Button(icon, "  " + title)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setToolTip(title)
        button.setAccessibleName(title)
        button.setObjectName("navigation")
        button.setIconSize(QSize(18, 18))
        button.clicked.connect(lambda checked, i=idx: self.open(i))
        self.rail.addWidget(button)
        self.buttons.append(button)
        self.addWidget(page)
        self.changed(self.currentIndex())

    def open(self, i):
        self.setCurrentIndex(i)
        self.changed(i)

    def cycle(self, delta):
        for offset in range(1, self.count() + 1):
            i = (self.currentIndex() + offset * delta) % self.count()
            if self.isTabEnabled(i):
                self.open(i)
                return

    def changed(self, i):
        if i < 0:
            return
        self.title.setText(self.buttons[i].accessibleName())
        for k, b in enumerate(self.buttons):
            b.setChecked(k == i)

    def setTabEnabled(self, index, enabled):
        self.buttons[index].setEnabled(enabled)

    def isTabEnabled(self, index):
        return self.buttons[index].isEnabled()

    def resize_rail(self, compact, *, short=False):
        if self.compact == compact and getattr(self, "short", None) == short:
            return
        self.compact, self.short = compact, short
        self.model.setVisible(not compact)
        for row in [*self.groups, self.brand, self.version]:
            row.setVisible(not (compact or short))
        for b in self.buttons:
            b.setText("" if compact else "  " + b.accessibleName())
            b.setObjectName("navIcon" if compact else "navigation")
            b.style().unpolish(b)
            b.style().polish(b)


def symbol(name):
    """Small line symbols for the navigation, drawn at 2x without a font dependency."""
    pix = QPixmap(40, 40)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.scale(2, 2)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(
        QPen(QColor("#ced6df"), 1.56, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    )

    def line(*coords):
        for a, b in zip(coords, coords[1:], strict=False):
            p.drawLine(QPointF(*a), QPointF(*b))

    if name == "Desktop":
        for x, h in [(2, 2), (6, 5), (10, 8), (14, 4), (18, 2)]:
            line((x, 10 - h), (x, 10 + h))
    elif name == "Meetings":
        p.drawEllipse(QRectF(6.5, 3, 7, 7))
        line((3, 17), (3, 15), (6, 13), (14, 13), (17, 15), (17, 17))
        line((2, 6), (2, 9))
        line((18, 6), (18, 9))
    elif name == "Connection":
        for y in (3, 11):
            p.drawRoundedRect(QRectF(2, y, 16, 6), 2, 2)
            p.drawPoint(5, y + 3)
            line((12, y + 3), (15, y + 3))
    elif name == "Benchmarking":
        line((2, 16), (2, 4))
        line((2, 16), (18, 16))
        line((5, 12), (9, 8), (12, 10), (17, 4))
    else:
        path = QPainterPath()
        path.moveTo(10, 2)
        path.lineTo(17, 4.5)
        path.cubicTo(17, 11, 16, 15, 10, 18)
        path.cubicTo(4, 15, 3, 11, 3, 4.5)
        path.closeSubpath()
        p.drawPath(path)
        line((6.5, 9.5), (9, 12), (13.5, 7.5))
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


def install_type(app):
    """Prefer installed Claude Code faces. Offline fallbacks cover new PCs."""
    for font in ("InstrumentSans", "Newsreader", "JetBrainsMono", "Heebo"):
        # Some Windows font backends cannot open non-ASCII font paths.
        try:
            QFontDatabase.addApplicationFontFromData((RUNTIME / (font + ".ttf")).read_bytes())
        except OSError:
            # Keep Offline check accessible even on a partial extraction.
            pass
    installed = set(QFontDatabase.families())

    def first(*options):
        return next((f for f in options if f in installed), options[-1])

    sans = first("Anthropic Sans", "Anthropic Sans Text", "Instrument Sans", "Segoe UI")
    serif = first("Anthropic Serif", "Anthropic Serif Text", "Newsreader", "Georgia")
    mono = first("Anthropic Mono", "JetBrains Mono", "Consolas")
    face = QFont()
    face.setFamilies([sans, "Heebo", "Segoe UI", "Arial"])
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    face.setPixelSize(14)
    app.setFont(face)
    app.setProperty("monoFamily", mono)
    return serif, mono


class Combo(QComboBox):
    def __init__(self, *args):
        super().__init__(*args)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        # Scrolling a long page must not change the microphone, voice, or server.
        if self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = self.width() - 15
        y = self.height() * 0.5
        p.setPen(QPen(QColor("#c9d9fb"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x - 4, y - 2), QPointF(x, y + 2))
        p.drawLine(QPointF(x, y + 2), QPointF(x + 4, y - 2))
        p.end()


class Tick(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = 8.5 if self.layoutDirection() == Qt.LayoutDirection.LeftToRight else self.width() - 8.5
        y = self.height() / 2
        p.setPen(QPen(QColor("#122047"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x - 4, y), QPointF(x - 1, y + 3))
        p.drawLine(QPointF(x - 1, y + 3), QPointF(x + 4, y - 3))
        p.end()


class WindowButton(QPushButton):
    def __init__(self, action, activate):
        super().__init__()
        self.action = action
        self.setObjectName("closeWindow" if action == "Close" else "windowButton")
        self.setAccessibleName(action)
        self.setToolTip(action)
        self.setFixedSize(32, 32)
        self.setAutoDefault(False)
        self.clicked.connect(activate)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#f4f7ff"), 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.action == "Minimize":
            p.drawLine(11, 16, 21, 16)
        elif self.action == "Close":
            p.drawLine(11, 11, 21, 21)
            p.drawLine(11, 21, 21, 11)
        elif self.window().isMaximized():
            p.drawRect(10, 13, 8, 8)
            p.drawLine(14, 10, 21, 10)
            p.drawLine(21, 10, 21, 17)
        else:
            p.drawRoundedRect(QRectF(11, 11, 10, 10), 1.5, 1.5)
        p.end()


class Title(QWidget):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().maximize_restore()


def remote():
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))


def acrylic(window, enabled):
    if sys.platform != "win32" or sys.getwindowsversion().build < 22621:
        return
    import ctypes as ct
    from ctypes import wintypes as w

    try:
        # DWMWA_SYSTEMBACKDROP_TYPE. Qt alpha still works when DWM declines the request.
        api = ct.WinDLL("dwmapi").DwmSetWindowAttribute
        api.argtypes = [w.HWND, w.DWORD, ct.c_void_p, w.DWORD]
        mode = ct.c_int(3 if enabled else 1)
        api(int(window.winId()), 38, ct.byref(mode), ct.sizeof(mode))
    except (AttributeError, OSError):
        pass
