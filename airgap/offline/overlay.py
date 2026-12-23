"""Click-through grid and a small, non-activating microphone control bar."""

from __future__ import annotations

import re
from ctypes import wintypes

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import UserError

FLAGS = (
    Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.Tool
    | Qt.WindowType.WindowDoesNotAcceptFocus
)
HELP = [
    "Start recording a new meeting   ·   תתחיל להקליט פגישה",
    "Open meetings   ·   פתח פגישות     |    Show benchmarks   ·   הצג ביצועים",
    "Click New Chat   ·   תלחצי על שיחה חדשה    |   Click Save   ·   תלחצי על שמור",
    "Open Chrome   ·   פתח כרום      |    Switch to Excel   ·   עבור לאקסל",
    "Next field   ·   שדה הבא        |        Previous field   ·   שדה קודם",
    "Show screens   ·   הצג מסכים    |    Move bar   ·   הזז סרגל",
    "Switch to Chrome   ·   עבור לכרום    |    Switch to Word   ·   עבור לוורד",
    "Scroll down   ·   גלול למטה      |        Scroll up   ·   גלול למעלה",
    "Switch windows   ·   החלף חלון   |        Start menu   ·   תפריט התחלה",
    "Show windows   ·   הצג חלונות    |    Next tab   ·   לשונית הבאה",
    "Dictate hello   ·   כתוב שלום      |        Press enter   ·   הקש אנטר",
    "New tab   ·   לשונית חדשה    |   Address bar   ·   שורת הכתובת",
    "Click button Save   ·   לחץ על כפתור שמירה",
    "Cancel   ·   בטל           |           Stop   ·   עצור",
]


def position(screen, bar):
    area = screen.availableGeometry()
    y = area.bottom() - bar.height() - 10 if bar.bottom else area.top() + 10
    bar.move(area.x() + (area.width() - bar.width()) // 2, y)


class Display(QWidget):
    def __init__(self):
        super().__init__(None, FLAGS | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("Nova desktop grid")
        self.grid = None
        self.cross = None
        self.painted_cross = None
        self.items = []
        self.after = None

    def draw(self, screen, area, grid=None, cross=None, items=(), painted=None):
        self.area, self.grid, self.cross, self.items = area, grid, cross, items
        self.painted_cross = None
        self.after = painted
        if not (grid or cross or items):
            self.hide()
            return
        if self.screen() != screen:
            self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self.show()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(self.rect(), Qt.GlobalColor.transparent)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            a = self.area
            sx, sy = self.width() / a.width, self.height() / a.height

            def pos(x, y):
                return QPointF((x - a.x) * sx, (y - a.y) * sy)

            if self.grid:
                g = self.grid
                rect = QRectF(pos(g.x, g.y), pos(g.x + g.width, g.y + g.height))
                p.fillRect(rect, QColor(5, 74, 87, 28))
                for color, width in (("#123340", 3.5), ("#5df5d5", 1.6)):
                    p.setPen(QPen(QColor(color), width))
                    p.drawRect(rect.adjusted(1, 1, -1, -1))
                    for i in (1, 2):
                        x = rect.left() + rect.width() * i / 3
                        y = rect.top() + rect.height() * i / 3
                        p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                        p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                if min(rect.width(), rect.height()) >= 48:
                    size = min(34.0, rect.width() / 4.2, rect.height() / 4.2)
                    font = QFont(self.font())
                    font.setPixelSize(max(9, int(size * 0.61)))
                    font.setBold(True)
                    p.setFont(font)
                    for i in "123456789":
                        center = pos(*g.part(i).center())
                        badge = QRectF(0, 0, size, size)
                        badge.moveCenter(center)
                        p.setPen(QPen(QColor("#70ffe1"), 1.2))
                        p.setBrush(QColor(10, 47, 56, 218))
                        p.drawRoundedRect(badge, 6, 6)
                        p.setPen(QColor("white"))
                        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, i)
            if self.items:
                height = min(31.0, (self.height() - 160) / len(self.items))
                font = QFont(self.font())
                font.setPixelSize(max(11, min(16, int(height * 0.64))))
                p.setFont(font)
                width = min(self.width() - 40, 650)
                sheet = QRectF(
                    (self.width() - width) / 2,
                    (self.height() - len(self.items) * height) / 2 - 12,
                    width,
                    len(self.items) * height + 24,
                )
                p.setPen(QPen(QColor("#76e6d5"), 1))
                p.setBrush(QColor(11, 39, 51, 247))
                p.drawRoundedRect(sheet, 14, 14)
                for n, line in enumerate(self.items):
                    p.setPen(QColor("#ffffff"))
                    cell = QRectF(sheet.left() + 20, sheet.top() + 12 + n * height, width - 40, height)
                    p.drawText(
                        cell,
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, int(cell.width())),
                    )
            if self.cross:
                center = pos(*self.cross)
                p.setBrush(Qt.BrushStyle.NoBrush)
                for color, width in (("#351709", 6), ("#ffd36e", 3)):
                    p.setPen(QPen(QColor(color), width))
                    p.drawEllipse(center, 15, 15)
                    p.drawLine(center - QPointF(23, 0), center + QPointF(23, 0))
                    p.drawLine(center - QPointF(0, 23), center + QPointF(0, 23))
        finally:
            p.end()
        self.painted_cross = self.cross
        if self.after:
            after, self.after = self.after, None
            after()


def modes(owner, changed):
    owner.mode_buttons = {}
    owner.group = QButtonGroup(owner)
    for name, text in (("hands", "Hands-free"), ("ptt", "Push to talk · F8")):
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setAutoDefault(False)
        if isinstance(owner, Bar):
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setObjectName("voiceMode")
        btn.clicked.connect(lambda checked, m=name: changed(m))
        owner.group.addButton(btn)
        owner.mode_buttons[name] = btn
    owner.mode_buttons["ptt"].setChecked(True)
    return list(owner.mode_buttons.values())


class Banner(QLabel):
    after = None

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.after:
            fn, self.after = self.after, None
            fn()


class Bar(QWidget):
    def __init__(self, controller):
        super().__init__(None, FLAGS)
        self.setWindowTitle("Nova voice controls")
        self.setObjectName("bar")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.bottom = False
        self.controller = controller
        self.setStyleSheet("""
        QWidget#bar {background:transparent;}
        QLabel {font-size:13px; color:#f2f6fa; font-weight:550;}
        QLabel#mic {color:#a7d3ff;}
        QPushButton {border-radius:5px; padding:5px 9px; min-height:18px; font-size:12px; background:#273240;color:#eef4fb; border:1px solid #506074;}
        QPushButton:hover {background:#3c4c5f;}
        QPushButton#voiceMode:checked {background:#204883; color:#ffffff; border:1px solid #70a7f4;}
        QPushButton#approve:enabled {background:#1c59b9; border:1px solid #92b8ff; color:white;}
        QPushButton#stop {background:#802633; border:1px solid #cc6173; color:white;}
        """)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(11, 8, 11, 8)
        self.box.setSpacing(5)
        line = QHBoxLayout()
        line.setSpacing(6)
        self.mic = QLabel("Mic ready")
        self.mic.setObjectName("mic")
        line.addWidget(self.mic, 1)
        for b in modes(self, controller.switch):
            line.addWidget(b)
        self.approve = QPushButton("Run")
        self.approve.setObjectName("approve")
        self.approve.setAccessibleName("Approve the displayed action")
        self.approve.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # A click that started on an older prompt can never approve its replacement.
        self.pressed_for = None
        self.approve.pressed.connect(self.arm)
        self.approve.clicked.connect(self.confirm)
        self.approve.hide()
        line.addWidget(self.approve)
        self.reject = QPushButton("Cancel")
        self.reject.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reject.setToolTip("Cancel this action and keep listening")
        self.reject.clicked.connect(controller.cancel_pending)
        self.reject.hide()
        line.addWidget(self.reject)
        for title, fn in (("Move", controller.dock), ("Panel", controller.panel), ("Stop", controller.stop)):
            btn = QPushButton(title)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(fn)
            if title == "Panel":
                self.panel = btn
            if title == "Stop":
                self.end_button = btn
                btn.setAccessibleName("Turn off desktop control and cancel pending actions")
                btn.setObjectName("stop")
                btn.setToolTip("Stop immediately   ·   Ctrl + Alt + F10")
            line.addWidget(btn)
        self.box.addLayout(line)
        self.status = Banner()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.box.addWidget(self.status)
        self.hold_key = False
        self.stop_key = False

    def paintEvent(self, event):
        from PySide6.QtGui import QLinearGradient

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.7, 0.7, -0.7, -0.7)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0, QColor(29, 37, 49, 252))
        gradient.setColorAt(0.65, QColor(21, 27, 35, 250))
        gradient.setColorAt(1, QColor(26, 35, 49, 250))
        p.setBrush(gradient)
        p.setPen(QPen(QColor("#73859c"), 1.2))
        p.drawRoundedRect(rect, 8, 8)
        p.end()

    def arm(self):
        self.pressed_for = self.controller.pending

    def confirm(self):
        proposal, self.pressed_for = self.pressed_for, None
        if proposal is not None and proposal is self.controller.pending:
            self.controller.confirm_typed()

    def keys(self, ptt):
        win = self.controller.win
        ref = int(self.winId())
        if not self.stop_key:
            if not win.register(ref, 701, 0x4000 | 3, 121):
                raise UserError("Ctrl+Alt+F10 is already in use. Free it before starting Desktop voice.")
            self.stop_key = True
        if ptt and not self.hold_key:
            if not win.register(ref, 702, 0x4000, 119):
                raise UserError("F8 is already in use. Release it or use Hands-free.")
            self.hold_key = True
        if self.hold_key and not ptt:
            win.unregister(ref, 702)
            self.hold_key = False

    def release(self):
        ref = int(self.winId())
        if self.stop_key:
            self.controller.win.unregister(ref, 701)
        if self.hold_key:
            self.controller.win.unregister(ref, 702)
        self.hold_key = self.stop_key = False

    def nativeEvent(self, kind, message):
        msg = wintypes.MSG.from_address(int(message))
        controller = getattr(self, "controller", None)
        guard = getattr(controller, "display_guard", None)
        if guard and controller.bar is self:
            guard.changed(msg.message)
        if msg.message == 0x312 and msg.wParam in (701, 702):
            if msg.wParam == 701:
                self.controller.stop()
            return True, 0
        return super().nativeEvent(kind, message)

    def keep_clear(self, screen, area, point):
        # Windows reports physical desktop coordinates. Qt sizes the bar in logical pixels.
        g = screen.geometry()
        target = QPoint(
            g.x() + round((point[0] - area.x) * g.width() / area.width),
            g.y() + round((point[1] - area.y) * g.height() / area.height),
        )
        if self.geometry().adjusted(-12, -12, 12, 12).contains(target):
            self.bottom = not self.bottom
            position(screen, self)

    def show_message(self, screen, text, painted=None):
        self.status.after = painted
        # Soft break opportunities are for display only. Do not change the command.
        self.status.setText(
            re.sub(r"(\S{21})(?=[^\s\u200b])", r"\1" + chr(0x200B), text.replace(chr(0x200B), ""))
        )
        self.setFixedWidth(min(710, screen.availableGeometry().width() - 16))
        self.box.activate()
        self.resize(
            self.width(),
            self.box.heightForWidth(self.width()) if self.box.hasHeightForWidth() else self.sizeHint().height(),
        )
        position(screen, self)
        p = self.controller.pending
        if p and p.plan.point:
            self.keep_clear(screen, self.controller.area, p.plan.point)
        self.show()
        self.raise_()
        self.status.update()
