"""One foreground request at a time. Desktop control is never started by voice alone."""

from __future__ import annotations

import asyncio
import os
import queue
import re
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import RUNTIME, VERSION, UserError, settings
from .benchmark import GREEN, RED, Board
from .desktop_voice import Desktop
from .gateway import Gateway, check_connection
from .glass import Button, Combo, Pages, Sky, Tick, Title, WindowButton, acrylic, install_type, remote, symbol
from .meetings import Meetings
from .policy import Settings, parse
from .style import STYLE


def label(text, name="small", wrap=False):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    item.setWordWrap(wrap)
    return item


def button(title, action, kind="", hint=""):
    b = Button(title)
    b.setObjectName(kind)
    b.setAutoDefault(False)
    b.clicked.connect(action)
    if hint:
        b.setToolTip(hint)
    return b


def row(*parts):
    line = QHBoxLayout()
    line.setSpacing(10)
    for obj in parts:
        if obj is None:
            line.addStretch(1)
        elif isinstance(obj, tuple):
            line.addWidget(*obj)
        else:
            line.addWidget(obj)
    return line


class ShortEdit(QPlainTextEdit):
    def sizeHint(self):
        s = super().sizeHint()
        s.setHeight(88)
        return s


def logbox():
    area = ShortEdit()
    area.setReadOnly(True)
    area.setTabChangesFocus(True)
    area.setObjectName("log")
    area.setMinimumHeight(86)
    area.setMaximumBlockCount(100)
    area.setAccessibleName("Activity")
    return area


def field(placeholder):
    box = QLineEdit()
    box.setMaxLength(4096)
    box.setPlaceholderText(placeholder)
    box.setClearButtonEnabled(True)
    return box


def reveal(widget):
    # After Qt reflows a changed label, scroll the nearest page to the message.
    outer = widget.parentWidget()
    while outer and not isinstance(outer, QScrollArea):
        outer = outer.parentWidget()
    if outer:
        outer.ensureWidgetVisible(widget, 6, 8)
        QTimer.singleShot(0, widget, lambda: outer.ensureWidgetVisible(widget, 6, 8))


def inform(box, text, error=False, *, scroll=True):
    box.setAccessibleDescription(text)
    # Give long hostnames and model identifiers safe line breaks. Keep the
    # original unbroken value available in Connection and Review request.
    box.setText(re.sub(r"(\S{24})(?=\S)", r"\1" + chr(0x200B), text))
    box.setObjectName("error" if error else "note")
    box.style().unpolish(box)
    box.style().polish(box)
    box.updateGeometry()
    if error and scroll:
        reveal(box)


class PageScroll(QScrollArea):
    """Keep tab focus visible even when entering a page from the sidebar."""

    def __init__(self):
        super().__init__()
        QApplication.instance().focusChanged.connect(self.reveal_focus)

    def reveal_focus(self, old, now):
        if now and self.widget() and self.widget().isAncestorOf(now):
            self.ensureWidgetVisible(now, 6, 8)


class Review(QDialog):
    """Plain text with full wrapping, a scrolling viewport and default refusal."""

    def __init__(self, parent, title, heading, text, action, refusal):
        super().__init__(parent)
        self.setWindowTitle(title)
        area = parent.screen().availableGeometry()
        self.resize(min(585, area.width() - 40), min(425, area.height() - 80))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addWidget(label(heading, "headline"))
        self.details = QPlainTextEdit()
        self.details.setObjectName("log")
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setAccessibleName(title)
        self.details.setPlainText(text)
        layout.addWidget(self.details, 1)
        self.cancel = button(refusal, self.reject)
        self.cancel.setDefault(True)
        self.approve = button(action, self.accept, "primary")
        layout.addLayout(row(None, self.cancel, self.approve))
        self.cancel.setFocus()


class Window(QMainWindow):
    def __init__(self, credential=None):
        super().__init__()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Nova — The air-gapped Skyfall")
        self.setWindowIcon(QIcon(str(RUNTIME / "Nova.png")))
        self.key = ""
        self.key_removed = False
        try:
            self.cfg = settings.load()
            intro = ""
        except UserError as exc:
            self.cfg = Settings()
            intro = str(exc)
        self.can_save_preferences = not intro
        if not intro:
            try:
                self.key = settings.bearer(self.cfg, credential)
            except UserError as exc:
                intro = str(exc)
        self.job = None
        self.stop_handle = None
        self.events = queue.SimpleQueue()
        self.pending_close = False
        self.close_deadline = None
        self.timer = QTimer(self)
        self.timer.setInterval(12)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.process_events)

        panel = self.sky = Sky()
        panel.setObjectName("panel")
        self.setCentralWidget(panel)
        shell = QHBoxLayout(panel)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.rail = QWidget()
        self.rail.setFixedWidth(panel.rail)
        sidebar = QVBoxLayout(self.rail)
        sidebar.setContentsMargins(11, 12, 11, 14)
        sidebar.setSpacing(4)
        shell.addWidget(self.rail)
        mark = QLabel()
        px = QPixmap(str(RUNTIME / "Nova.png"))
        if not px.isNull():
            px = px.scaledToWidth(76, Qt.TransformationMode.SmoothTransformation)
            px.setDevicePixelRatio(2)
            mark.setPixmap(px)
        mark.setFixedSize(38, 38)
        mark.setToolTip("Nova · The air-gapped Skyfall")
        heading = row(mark)
        heading.setContentsMargins(0, 0, 0, 0)
        self.brand = label("Nova", "brand")
        heading.addWidget(self.brand)
        heading.setAlignment(Qt.AlignmentFlag.AlignLeft)
        heading.addStretch(1)
        brand_bar = Title()
        brand_bar.setContentsMargins(3, 0, 0, 0)
        brand_bar.setLayout(heading)
        sidebar.addWidget(brand_bar)
        sidebar.addSpacing(17)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        shell.addLayout(body, 1)
        self.page_heading = label("Desktop", "headline")
        top = row((self.page_heading, 1))
        top.setSpacing(3)
        top.setContentsMargins(26, 0, 12, 0)
        self.glass_button = button(
            "Glass", self.glass_mode, "glassMode", "Switch between a transparent and an opaque background"
        )
        self.glass_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.glass_button.setCheckable(True)
        self.glass_button.setChecked(not remote())
        panel.clear = self.glass_button.isChecked()
        top.addSpacing(12)
        for name, fn in (
            ("Minimize", self.showMinimized),
            ("Maximize", self.maximize_restore),
            ("Close", self.close),
        ):
            top.addWidget(WindowButton(name, fn))
        title = Title()
        title.setLayout(top)
        title.setFixedHeight(63)
        body.addWidget(title)
        self.version = label(f"Windows x64   ·   v{VERSION}", "version")
        self.edition = label("On this PC", "edition")
        self.edition.setToolTip("Nova · The air-gapped Skyfall")
        self.tabs = Pages(sidebar, self.page_heading, self.edition, self.version, self.brand)
        body.addWidget(self.tabs, 1)
        self.desktop_index = self.tabs.count()
        self.desktop = Desktop(self, self.page("Desktop"), label, button, row)
        self.meeting_index = self.tabs.count()
        self.meetings = Meetings(self, self.page("Meetings"), label, button, row)
        self.desktop.mic.bind(self.meetings.mic)
        self.connection_index = self.tabs.count()
        self.setup_connection()
        self.bench_index = self.tabs.count()
        self.bench = Board(self, self.page("Benchmarking"), label, button, row)
        self.check_index = self.tabs.count()
        self.setup_check()
        sidebar.addStretch(1)
        sidebar.addWidget(self.edition)
        sidebar.addWidget(self.version)
        self.source_index = 0
        self.footer = label("Stop at any time with Ctrl+Alt+F10", "status", True)
        self.cancel_button = button("Stop", self.cancel, "stop")
        self.cancel_button.setVisible(False)
        bottom = row((self.footer, 1), self.cancel_button, self.glass_button, QSizeGrip(self))
        bottom.setContentsMargins(26, 7, 12, 9)
        bar = QWidget()
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar.setObjectName("footer")
        bar.setLayout(bottom)
        body.addWidget(bar)
        self.populate()
        if intro:
            self.footer.setText(intro)
            inform(self.connection_note, intro, True)
        if self.key:
            inform(
                self.connection_note,
                "Session key loaded for the saved URL. Nova does not save the key.",
            )
        self.desktop.switch("hands")
        self.sync()
        self.desktop.start_button.setFocus()
        self.resize(1016, 740)
        area = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(545, area.width()), min(430, area.height()))
        self.resize(min(self.width(), area.width() - 30), min(self.height(), area.height() - 64))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "tabs"):
            return
        compact = self.width() < 710
        self.sky.rail = 66 if compact else (164 if self.width() < 890 else 206)
        self.rail.setFixedWidth(self.sky.rail)
        self.connection_note.setMaximumWidth(max(275, self.width() - self.sky.rail - 70))
        self.version.setText(
            f"Windows x64   ·   v{VERSION}" if self.sky.rail >= 190 else f"x64   ·   v{VERSION}"
        )
        self.tabs.resize_rail(compact, short=self.height() < 465)
        if hasattr(self, "bench"):
            self.bench.arrange(self.width() - self.sky.rail < 650)
        self.sky.animate()
        self.sky.update()

    def maximize_restore(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def glass_mode(self):
        self.sky.clear = self.glass_button.isChecked()
        self.glass_button.setText("Transparency on" if self.sky.clear else "Transparency off")
        self.sky.animate()
        self.sky.update()
        self.tabs.currentWidget().update()
        acrylic(self, self.sky.clear)

    def showEvent(self, event):
        super().showEvent(event)
        self.glass_mode()

    def page(self, title):
        p = QWidget()
        p.setObjectName("page")
        self.tabs.addTab(p, symbol(title), title)
        panel = QVBoxLayout(p)
        panel.setContentsMargins(24, 20, 21, 19)
        panel.setSpacing(10)
        outer = PageScroll()
        outer.setObjectName("outer")
        outer.setWidgetResizable(True)
        outer.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.viewport().setObjectName("viewport")
        outer.viewport().setAutoFillBackground(False)
        outer.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        content = QWidget()
        content.setObjectName("canvas")
        outer.setWidget(content)
        content.setAutoFillBackground(False)
        panel.addWidget(outer, 1)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 1, 5, 1)
        layout.setSpacing(11)
        # Keep primary controls reachable even on small, scaled or remote displays.
        layout.pin = panel.addLayout
        return layout

    def setup_connection(self):
        layout = self.page("Connection")
        layout.addWidget(label("Your organization’s AI server", "section"))
        layout.addWidget(
            label(
                "For meeting summaries and optional voice requests, enter the details from IT. You can control the desktop and record a meeting without connecting.",
                "small",
                True,
            )
        )
        self.url = field("https://inference.internal/v1")
        self.model = field("Exact ID registered on your server")
        self.url.setObjectName("code")
        self.model.setObjectName("code")
        self.auth = field("Leave blank unless IT gave you a key")
        self.auth.setEchoMode(QLineEdit.EchoMode.Password)
        self.url.textEdited.connect(self.endpoint_changed)
        self.auth.textEdited.connect(self.edited)
        self.model.textEdited.connect(self.edited)
        self.ca = field("Windows trust store or a local CA file")
        self.ca.textEdited.connect(self.endpoint_changed)
        self.browse = button("Browse", self.certificate)
        form = QGridLayout()
        form.setVerticalSpacing(9)
        form.setHorizontalSpacing(13)
        form.setColumnStretch(1, 1)
        for n, (title, widget) in enumerate(
            [
                ("Server address", self.url),
                ("Model ID", self.model),
                ("Access key", self.auth),
                ("CA certificate", self.ca),
            ]
        ):
            if n == 3:
                layout.addLayout(form)
                self.more_settings = button("Show advanced settings", lambda: None, "quiet")
                self.more_settings.setCheckable(True)
                layout.addLayout(row(self.more_settings, None))
                advanced = QWidget()
                form = QGridLayout(advanced)
                form.setContentsMargins(0, 0, 0, 0)
                form.setColumnStretch(1, 1)
                form.setSpacing(10)
                advanced.hide()
                self.more_settings.toggled.connect(advanced.setVisible)
                self.more_settings.toggled.connect(
                    lambda show: self.more_settings.setText(
                        "Hide advanced settings" if show else "Show advanced settings"
                    )
                )
                layout.addWidget(advanced)
            widget.setAccessibleName(title)
            form.addWidget(label(title, "label"), n, 0)
            form.addWidget(widget, n, 1, 1, 1 if n == 3 else 2)
        form.addWidget(self.browse, 3, 2)
        self.exact = Tick("Use URL as entered (custom path)")
        self.exact.clicked.connect(self.endpoint_changed)
        self.images = Tick("Test image support with a computer-generated sample")
        self.streaming = Tick("Stream replies")
        self.thinking = Combo()
        self.thinking.setAccessibleName("Thinking mode")
        self.thinking.addItem("Server default", "default")
        self.thinking.addItem("vLLM · disable thinking", "vllm")
        self.thinking.addItem("Reasoning effort · none", "none")
        self.thinking.addItem("DeepSeek API · disable thinking", "deepseek")
        self.thinking.setToolTip(
            "vLLM sends chat_template_kwargs.enable_thinking=false. DeepSeek API sends thinking.type=disabled. Verify gateway support."
        )
        self.cap = Combo()
        self.cap.setAccessibleName("Maximum output tokens")
        self.cap.setToolTip(
            "Upper limit for the entire reply, including reasoning. A high limit does not force a long reply."
        )
        for ceiling in [512, 1024, 2048, 4096, 8192, 16384, 32768]:
            self.cap.addItem(str(ceiling), ceiling)
        form.addWidget(label("Thinking", "label"), 4, 0)
        form.addWidget(self.thinking, 4, 1, 1, 2)
        form.addWidget(label("Max tokens", "label"), 5, 0)
        form.addWidget(self.cap, 5, 1, 1, 2)
        self.allow_http = Tick("Allow HTTP. Data and key travel unencrypted.")
        self.structured = Tick("Constrain replies with vLLM")
        self.structured.setToolTip(
            "Requires vLLM structured_outputs. Limit replies to command syntax or one action number. Try this if your server returns prose."
        )
        self.options = [self.exact, self.images, self.streaming, self.allow_http, self.structured]
        for widget in self.options[1:]:
            widget.clicked.connect(self.edited)
        for widget in (self.cap, self.thinking):
            widget.activated.connect(self.edited)
        form.addLayout(row(self.exact, None, self.streaming), 6, 0, 1, 3)
        form.addWidget(self.images, 7, 0, 1, 3)
        form.addWidget(self.structured, 8, 0, 1, 3)
        form.addWidget(self.allow_http, 9, 0, 1, 3)
        self.url.textEdited.connect(self.reveal_http)
        self.connection_note = label(
            "The test sends a sample, never your screen or a transcript. Your access key is cleared when you close Nova.",
            "note",
            True,
        )
        self.connection_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.connection_note)
        layout.addStretch(1)
        self.test_button = button("Test and save", self.test_connection, "primary")
        self.undo_button = button("Revert", self.revert)
        self.reset_button = button("Forget connection", self.forget, "quiet")
        layout.pin(row(self.reset_button, None, self.undo_button, self.test_button))
        self.connection_controls = [
            self.url,
            self.model,
            self.auth,
            self.ca,
            self.browse,
            self.thinking,
            self.cap,
            self.more_settings,
            self.test_button,
            self.undo_button,
            self.reset_button,
        ] + self.options

    def reveal_http(self, text):
        from urllib.parse import urlsplit

        from .policy import loopback

        try:
            url = urlsplit(text.strip())
            if url.scheme == "http" and url.hostname and not loopback(url.hostname):
                self.more_settings.setChecked(True)
        except ValueError:
            pass

    def edited(self, *_):
        if self.auth.text():
            self.key_removed = False
        if self.key_removed:
            self.footer.setText("Destination changed · key removed from form")
            return
        self.footer.setText("Unsaved connection changes")
        inform(
            self.connection_note, "Test and save to use these changes. Nova still uses the saved connection."
        )

    def endpoint_changed(self, *_):
        if self.auth.text():
            self.auth.clear()
            self.key_removed = True
            inform(
                self.connection_note,
                "Destination or CA changed. The key was removed from this form. Re-enter it for the new endpoint or choose Revert.",
                True,
                scroll=False,
            )
        self.edited()

    def setup_check(self):
        layout = self.page("Offline check")
        layout.addWidget(label("Package and speed", "section"))
        layout.addWidget(
            label(
                "Nova checks its files, understands sample requests and scrolls a test window 20 times. Leave that window open. Your microphone stays off.",
                "small",
                True,
            )
        )
        self.check_model = Tick("Include my server in 20 more scrolls")
        self.check_model.setToolTip("One warm-up and 20 text requests. No app data, audio or screenshots.")
        self.check_hint = label(
            "The speed test includes the AI model on this PC. Set up Connection to compare it with your server.",
            "small",
            True,
        )
        layout.addWidget(self.check_model)
        layout.addWidget(self.check_hint)
        self.check_button = button("Run offline check", self.verify, "primary")
        self.speed_button = button("View slowest run", self.open_speed, "quiet")
        self.speed_button.hide()
        self.copy_times = button(
            "Copy timings",
            self.copy_check_timings,
            "quiet",
            "Copy one row per trial for a spreadsheet. No keys, prompts or addresses.",
        )
        self.copy_times.hide()
        self.check_report = None
        layout.addLayout(row(self.check_button, self.speed_button, self.copy_times, None))
        self.speed_number = None
        self.speed_local = label("", "label", True)
        self.speed_local.hide()
        layout.addWidget(self.speed_local)
        self.speed_status = label("", "label", True)
        self.speed_status.setAccessibleName("Local scroll benchmark")
        self.speed_status.hide()
        layout.addWidget(self.speed_status)
        self.checks = logbox()
        self.checks.setPlaceholderText("Results will appear here. You can select and copy them for IT.")
        layout.addWidget(self.checks, 1)
        self.live_button = button("Test in Nova’s sample window", self.live_check)
        self.live_mode = Combo()
        self.live_mode.setAccessibleName("Component to test")
        for title, mode in (("Local typing", "direct"), ("App controls", "controls"), ("App images", "images")):
            self.live_mode.addItem(title, mode)
        layout.addWidget(label("Test typing and screen reading", "label"))
        layout.addWidget(
            label(
                "Nova uses its own temporary window for this extra check.",
                "small",
                True,
            )
        )
        layout.addLayout(row(self.live_mode, self.live_button, None))

    def populate(self):
        self.key_removed = False
        cfg = self.cfg
        self.check_model.setChecked(bool(cfg.url))
        self.check_hint.setVisible(not cfg.url)
        self.check_model.setVisible(bool(cfg.url))
        self.desktop.replies.load()
        self.desktop.wake.blockSignals(True)
        self.desktop.wake.setCurrentIndex(self.desktop.wake.findData(cfg.wake))
        self.desktop.wake.blockSignals(False)
        self.desktop.instructions_text()
        self.url.setText(cfg.url)
        self.model.setText(cfg.model)
        self.auth.setText(self.key)
        self.images.setChecked(cfg.images)
        self.structured.setChecked(cfg.structured)
        self.streaming.setChecked(cfg.streaming)
        self.exact.setChecked(cfg.exact_path)
        self.thinking.setCurrentIndex(self.thinking.findData(cfg.thinking_mode))
        if self.cap.findData(cfg.max_tokens) < 0:
            self.cap.addItem(str(cfg.max_tokens), cfg.max_tokens)
        self.cap.setCurrentIndex(self.cap.findData(cfg.max_tokens))
        self.allow_http.setChecked(cfg.allow_http)
        self.ca.setText(cfg.ca_file)

    def sync(self):
        self.sky.animate(self.job is not None)
        for i in range(self.tabs.count()):
            self.tabs.setTabEnabled(i, self.job is None or i in (self.source_index, self.bench_index))
        self.bench.sync(self.job is None, bool(self.cfg.url))
        self.desktop.sync()
        self.meetings.sync()
        self.check_model.setEnabled(bool(self.cfg.url) and self.job is None)
        for widget in self.connection_controls + [self.check_button, self.live_button, self.live_mode]:
            widget.setEnabled(self.job is None)
        self.cancel_button.setVisible(self.job is not None)
        self.cancel_button.setText("Stop voice" if self.job == "desktop" else "Stop")
        self.cancel_button.setEnabled(True)

    def certificate(self):
        name, _ = QFileDialog.getOpenFileName(
            self,
            "Choose an internal CA",
            os.environ.get("LOCALAPPDATA", ""),
            "Certificates (*.pem *.crt *.cer)",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if name:
            if name != self.ca.text():
                self.endpoint_changed()
            self.ca.setText(name)

    def revert(self):
        self.populate()
        inform(self.connection_note, "Restored the current settings.")
        self.footer.setText("Current connection restored")

    def connection_changed(self):
        self.bench.connection_changed()
        if self.check_report and (self.check_report.with_model or self.check_report.server_failed):
            self.reset_speed()
            self.checks.setPlainText(
                "Connection changed. Run the check again to compare local and server speed."
            )

    def forget(self):
        # Clear session credentials and the input's undo stack before any disk I/O.
        had_key = bool(self.key)
        self.key = ""
        self.auth.setText("")
        keep = Settings(
            language=self.cfg.language, wake=self.cfg.wake, replies=self.cfg.replies, speaker=self.cfg.speaker
        )
        try:
            if keep == Settings() or not self.can_save_preferences:
                settings.reset()
            else:
                settings.save(keep)
            self.can_save_preferences = True
            self.footer.setText("Connection removed")
            self.connection_changed()
            self.cfg = keep
            self.populate()
            self.sync()
            inform(self.connection_note, "Connection removed. Your voice preferences are unchanged.")
        except UserError as exc:
            if had_key:
                self.connection_changed()
            self.footer.setText("Session key cleared. Connection is still saved.")
            inform(self.connection_note, str(exc) + " The session key was cleared.", True)

    def test_connection(self):
        try:
            cfg = Settings(
                url=self.url.text().strip(),
                model=self.model.text().strip(),
                images=self.images.isChecked(),
                structured=self.structured.isChecked(),
                streaming=self.streaming.isChecked(),
                allow_http=self.allow_http.isChecked(),
                ca_file=self.ca.text().strip(),
                language=self.cfg.language,
                disable_thinking=self.thinking.currentData() != "default",
                vllm=self.thinking.currentData() == "vllm",
                effort_none=self.thinking.currentData() == "none",
                max_tokens=self.cap.currentData(),
                exact_path=self.exact.isChecked(),
                wake=self.cfg.wake,
                replies=self.cfg.replies,
                speaker=self.cfg.speaker,
            )
            settings.validate(cfg)
            parse(cfg)
            key = self.auth.text().strip()
            Gateway(cfg, key)
        except UserError as exc:
            self.footer.setText("Check connection settings")
            inform(self.connection_note, str(exc), True)
            return
        inform(self.connection_note, "Testing the internal endpoint. No desktop data is being sent.")

        def connect(status, stop):
            async def probe():
                job = asyncio.create_task(check_connection(cfg, key))
                while not job.done():
                    if stop.is_set():
                        job.cancel()
                        await asyncio.gather(job, return_exceptions=True)
                        raise UserError("Cancelled.")
                    await asyncio.wait({job}, timeout=0.1)
                return job.result()

            checked, message = asyncio.run(probe())
            return checked, key, message

        self.begin("connection", "Checking Chat Completions…", connect)

    def approve_request(self, title, heading, text, action, option=None):
        box = Review(self, title, heading, text, action, "Cancel")
        if option is not None:
            box.layout().insertWidget(2, option)
        approved = box.exec() == QDialog.DialogCode.Accepted
        if option is not None:
            option.setParent(None)
        box.deleteLater()
        return approved

    def copy_check_timings(self):
        if self.check_report is not None:
            QApplication.clipboard().setText(self.check_report.timings())
            self.footer.setText(
                "Copied local timings only. Server test failed."
                if self.check_report.server_failed
                else "Copied all trial timings. Paste into a spreadsheet."
            )

    def open_speed(self):
        index = self.bench.selector.findData(self.speed_number)
        if index < self.bench.templates:
            self.speed_button.hide()
            self.footer.setText("That run has left the history. Run the offline check again.")
            return
        self.bench.selector.setCurrentIndex(index)
        self.tabs.open(self.bench_index)
        self.bench.selector.setFocus()

    def reset_speed(self):
        self.check_report = None
        self.copy_times.hide()
        self.speed_number = None
        self.speed_local.hide()
        self.speed_status.hide()
        self.speed_button.hide()

    def verify(self):
        from .checks import offline_check

        server = None
        if self.cfg.url and self.check_model.isChecked():
            cfg = self.cfg
            if not self.approve_request(
                "Offline check with inference",
                "Measure the full response",
                "Nova will test local screen reading and time 20 local scrolls with E5. "
                "It will then send one warm-up and 20 fixed text requests through the saved model. "
                "Each timed scroll waits for a valid response and a repaint in Nova’s test window.\n\n"
                f"Server   {parse(cfg).url}\nModel   {cfg.model}\n\n"
                "No microphone, private app content or screenshots. For a local check, cancel and uncheck “Include my server in 20 more scrolls”.",
                "Run both checks",
            ):
                self.footer.setText("Check cancelled. Uncheck Include my server to run only local tests.")
                return
            if self.cfg != cfg:
                self.footer.setText("Connection changed. Review and start the check again.")
                return
            server = cfg, self.key
        self.checks.clear()
        self.reset_speed()
        self.bench.latest()
        self.begin(
            "check",
            "Running the offline check…",
            lambda status, stop: offline_check(status, stop, self.bench.feed, server=server),
        )

    def live_check(self):
        from .checks import desktop_check

        if (
            QMessageBox.question(
                self,
                "Test a real window",
                f"Selected test   ·   {self.live_mode.currentText()}\n\nNova will use its temporary test app, type a sample line into it, then close it. "
                "No model connection is used. Leave the test window visible until it closes. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.checks.clear()
            self.reset_speed()
            mode = self.live_mode.currentData()
            self.begin(
                "check", "Checking Windows input…", lambda status, stop: desktop_check(status, stop, mode)
            )

    def begin(self, name, title, work):
        if self.job is not None:
            return
        self.job = name
        self.source_index = self.tabs.currentIndex()
        self.stop = threading.Event()
        self.footer.setText(title)
        self.sync()
        if QApplication.platformName() == "windows":
            from .voice_win import register

            handle = int(self.winId())
            if register(handle, 703, 0x4000 | 3, 121):
                self.stop_handle = handle
                self.cancel_button.setText("Stop   ·   Ctrl+Alt+F10")
            else:
                self.cancel_button.setText("Stop   ·   Shortcut busy")

        def worker():
            try:
                value = work(lambda s: self.events.put(("status", str(s))), self.stop)
                self.events.put(("done", value))
            except UserError as exc:
                self.events.put(("error", str(exc)))
            except asyncio.CancelledError:
                self.events.put(("error", "Cancelled."))
            except BaseException as exc:
                self.events.put(
                    (
                        "error",
                        "Could not complete the operation ("
                        + type(exc).__name__
                        + "). Run Offline check and verify the connection settings.",
                    )
                )

        self.timer.start()
        threading.Thread(target=worker, daemon=True).start()

    def nativeEvent(self, kind, message):
        if getattr(self, "stop_handle", None):
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x312 and msg.wParam == 703:
                self.cancel()
                return True, 0
        return super().nativeEvent(kind, message)

    def cancel(self):
        if self.job == "preview_voice":
            self.desktop.replies.cancel()
            return
        if self.job == "meeting_record" and self.meetings.badge is not None:
            self.meetings.finish()
            return
        if self.job == "desktop":
            self.desktop.stop()
            return
        if self.job:
            self.stop.set()
            self.footer.setText("Stopping…")
            self.cancel_button.setEnabled(False)

    def process_events(self):
        while not self.events.empty():
            event, value = self.events.get()
            name = self.job
            if event == "meeting":
                source, topic, data = value
                if source is self.meetings.controls and source is not None and not self.stop.is_set():
                    self.meetings.event(topic, data)
                continue
            if event == "status":
                if name in ("meeting_record", "meeting_import", "meeting_notes"):
                    if not self.stop.is_set():
                        self.footer.setText(value)
                elif name in ("server", "replay", "scroll_test"):
                    self.bench.message.setText(value)
                    if name == "scroll_test" and not self.stop.is_set():
                        self.footer.setText(value)
                elif name == "check":
                    self.checks.appendPlainText(value)
                else:
                    self.footer.setText(value)
                continue
            self.timer.stop()
            if self.stop_handle is not None:
                from .voice_win import unregister

                unregister(self.stop_handle, 703)
                self.stop_handle = None
            self.job = None
            self.sync()
            if name == "mic_test":
                self.meetings.mic.complete(value, event == "error", self.stop.is_set())
            elif name in ("meeting_record", "meeting_import", "meeting_notes"):
                self.meetings.complete(name, value, error=event == "error", stopped=self.stop.is_set())
            elif self.stop.is_set() or getattr(value, "cancelled", False):
                self.footer.setText("Stopped")
                if name == "connection":
                    inform(self.connection_note, "Connection test stopped. Saved settings are unchanged.")
                    reveal(self.connection_note)
                elif name in ("replay", "server", "scroll_test"):
                    self.bench.message.setText("Test stopped.")
                elif name == "check":
                    self.checks.appendPlainText("Stopped. The check did not finish.")
            elif event == "error":
                self.failure(name, value)
            else:
                try:
                    self.complete(name, value)
                except UserError as exc:
                    self.failure(name, str(exc))
            if self.pending_close:
                self.close()

    def failure(self, name, error):
        self.footer.setText("Check failed" if name in ("check", "connection") else "Could not finish")
        if name in ("replay", "server", "scroll_test"):
            self.bench.message.setText(error)
            reveal(self.bench.message)
        elif name == "connection":
            inform(self.connection_note, error + " Current saved settings are unchanged.", True)
        elif name == "check":
            self.checks.appendPlainText("FAIL   " + error)
        else:
            self.footer.setText(error)

    def complete(self, name, value):
        if name == "connection":
            cfg, key, message = value
            settings.save(cfg)
            self.can_save_preferences = True
            if cfg != self.cfg or key != self.key:
                self.connection_changed()
            self.cfg, self.key = cfg, key
            self.populate()
            self.sync()
            inform(self.connection_note, message + " Connection saved.")
            self.footer.setText("Connection tested and saved")
            reveal(self.connection_note)
        elif name == "replay":
            self.bench.painted(value)
            self.footer.setText("Local replay finished")
        elif name == "scroll_test":
            self.bench.message.setText(value)
            self.footer.setText("Scroll benchmark finished")
            reveal(self.bench.message)
        elif name == "server":
            self.bench.message.setText(value)
            self.footer.setText("Server test finished")
        elif name == "check":
            from .checks import OfflineReport

            self.checks.appendPlainText(str(value))
            if isinstance(value, OfflineReport):
                self.check_report = value
                self.copy_times.show()
                speed = value.with_model or value.speed
                self.speed_number = speed.slowest.number

                def result(box, series):
                    box.setText(series.label + "   ·   " + series.summary)
                    box.setStyleSheet(
                        f"background:{'#133d3d' if series.passed else '#40242a'};color:{GREEN if series.passed else RED};font-weight:600;padding:7px 10px;border-radius:5px;"
                    )
                    box.show()

                if value.server_failed:
                    result(self.speed_local, value.speed)
                    self.speed_status.setText(
                        "Server test failed. No server score. Check Connection and retry."
                    )
                    self.speed_status.setStyleSheet(
                        f"background:#40242a;color:{RED};font-weight:600;padding:7px 10px;border-radius:5px;"
                    )
                    self.speed_status.show()
                    self.speed_button.show()
                    self.footer.setText("Local checks passed   ·   Server test failed")
                    self.bench.message.setText("Server test failed. Only the local series completed.")
                    reveal(self.speed_status)
                    return
                if value.with_model:
                    result(self.speed_local, value.speed)
                result(self.speed_status, speed)
                self.speed_button.show()
                state = "target met" if speed.passed else "target missed"
                self.footer.setText(
                    "Package passed   ·   "
                    + speed.label
                    + " "
                    + state
                    + ("" if value.with_model else "   ·   Server not measured")
                )
                self.bench.message.setText(speed.label + "   ·   " + speed.summary)
                reveal(self.speed_status)
            else:
                self.footer.setText(
                    "Desktop check passed" if value.startswith("Desktop") else "Offline check passed"
                )

    def close_hint(self):
        if self.pending_close and self.job and self.close_deadline and time.monotonic() >= self.close_deadline:
            self.footer.setText("Still stopping. Close again for options.")

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore()
            if self.pending_close and self.close_deadline and time.monotonic() >= self.close_deadline:
                # A driver can block inside a native call. Consent before abandoning any draft.
                self.pending_close = False
                self.close_deadline = None
                job = self.job
                box = Review(
                    self,
                    "Nova is still stopping",
                    "Wait for Nova to finish?",
                    "A device or operation is taking longer than expected. Waiting gives Nova time to save your work. "
                    "If you close now, unsaved notes and the end of a recording may be lost. "
                    "Actions already sent cannot be undone.",
                    "Close now",
                    "Keep waiting",
                )
                approved = box.exec() == QDialog.DialogCode.Accepted
                box.deleteLater()
                if approved and self.job == job:
                    # Deliberately end this process only. Interpreter teardown may
                    # deadlock on a native device thread. No automatic timeouts exit.
                    os._exit(0)
                    return
                if not self.job:
                    if approved:
                        QTimer.singleShot(0, self, self.close)
                    return
            if not self.pending_close:
                self.pending_close = True
                self.close_deadline = time.monotonic() + 5
                QTimer.singleShot(5100, self, self.close_hint)
                self.cancel()
            return
        self.pending_close = False
        self.close_deadline = None
        if not self.meetings.confirm_clear():
            event.ignore()
            return
        super().closeEvent(event)


def application():
    app = QApplication.instance() or QApplication(["Nova"])
    app.setApplicationName("Nova")
    app.setStyle("Fusion")
    serif, mono = install_type(app)
    app.setStyleSheet(STYLE.replace("@serif", serif).replace("@mono", mono))
    return app


def launch(credential=None):
    app = application()
    window = Window(credential)
    window.meetings.mic.attach()
    window.meetings.mic.refresh_list(startup=True)
    window.tabs.setCurrentIndex(window.desktop_index)
    window.show()
    window.desktop.start_button.setFocus()
    return app.exec()
