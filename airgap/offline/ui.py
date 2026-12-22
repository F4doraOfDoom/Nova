"""One foreground request at a time. Desktop control is never started by voice alone."""

from __future__ import annotations

import asyncio
import os
import queue
import threading
from concurrent.futures import Future
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import RUNTIME, VERSION, UserError, settings, windows
from .gateway import Gateway, check_connection
from .policy import LANGUAGES, Settings, parse
from .session import Task, run
from .style import STYLE


def label(text, name="small", wrap=False):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    item.setWordWrap(wrap)
    return item


def button(title, action, kind="", hint=""):
    b = QPushButton(title)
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


def inform(box, text, error=False):
    box.setText(text)
    box.setObjectName("error" if error else "note")
    box.style().unpolish(box)
    box.style().polish(box)
    box.updateGeometry()


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Freefall On-Prem")
        self.setWindowIcon(QIcon(str(RUNTIME / "Freefall.png")))
        self.key = ""
        try:
            self.cfg = settings.load()
            intro = ""
        except UserError as exc:
            self.cfg = Settings()
            intro = str(exc)
        self.job = None
        self.events = queue.SimpleQueue()
        self.pending_close = False
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.process_events)

        outer = QScrollArea()
        outer.setWidgetResizable(True)
        outer.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget()
        container.setMinimumWidth(642)
        outer.setWidget(container)
        panel = QWidget()
        panel.setObjectName("panel")
        container.setObjectName("canvas")
        shell = QVBoxLayout(panel)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        shell.addWidget(outer, 1)
        self.setCentralWidget(panel)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(23, 15, 23, 4)
        layout.setSpacing(11)
        mark = QLabel()
        mark.setPixmap(
            QPixmap(str(RUNTIME / "Freefall.png")).scaledToWidth(42, Qt.TransformationMode.SmoothTransformation)
        )
        layout.addLayout(
            row(
                mark,
                label("Freefall", "brand"),
                label("ON-PREM", "edition"),
                None,
                label(f"Windows x64   ·   v{VERSION}", "version"),
            )
        )
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        layout.addWidget(self.tabs, 1)
        self.setup_task()
        self.setup_connection()
        self.setup_check()
        self.footer = label("Ready", "status", True)
        self.cancel_button = button("Stop", self.cancel, "stop")
        self.cancel_button.setVisible(False)
        bottom = row((self.footer, 1), self.cancel_button)
        bottom.setContentsMargins(24, 6, 24, 10)
        shell.addLayout(bottom)
        self.populate()
        if intro:
            inform(self.info, intro, True)
        self.refresh()
        self.sync()
        self.resize(766, 720)
        self.setMinimumSize(538, 430)
        area = QApplication.primaryScreen().availableGeometry()
        self.resize(min(self.width(), area.width() - 30), min(self.height(), area.height() - 64))

    def page(self, title):
        p = QWidget()
        p.setObjectName("page")
        self.tabs.addTab(p, title)
        layout = QVBoxLayout(p)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(11)
        return layout

    def setup_task(self):
        layout = self.page("Task")
        self.info = label("", "note", True)
        self.edit_connection = button("Connection", lambda: self.tabs.setCurrentIndex(1), "quiet")
        layout.addLayout(row((self.info, 1), self.edit_connection))
        self.target = QComboBox()
        self.target.setEditable(True)
        self.target.setAccessibleName("Target application")
        self.target.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.target.lineEdit().setPlaceholderText("Select a running app or type its .exe name")
        self.target.lineEdit().setMaxLength(160)
        self.target.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.refresh_button = button("Refresh", self.refresh)
        layout.addLayout(row(label("Target app", "label"), (self.target, 1), self.refresh_button))
        self.editor = ShortEdit()
        self.editor.setTabChangesFocus(True)
        self.editor.setMinimumHeight(83)
        self.editor.setMaximumHeight(155)
        self.editor.setPlaceholderText("Try “scroll down” or “type Hello” in a blank document.")
        self.editor.setAccessibleName("Request")
        self.talk = button("Dictate", self.dictate, "", "Record up to 25 seconds with your default microphone")
        self.language = QComboBox()
        self.language.setAccessibleName("Speech language")
        for value, name in LANGUAGES.items():
            self.language.addItem(name, value)
        self.language.setToolTip("Language for on-device Whisper recognition")
        self.language.currentIndexChanged.connect(self.update_language)
        layout.addLayout(row(label("Your request", "label"), None, label("Voice"), self.language, self.talk))
        layout.addWidget(self.editor, 1)
        self.preview = button(
            "Preview",
            lambda: self.start_request("dry-run"),
            "primary",
            "Inspect a plan without sending input to the app",
        )
        self.act = button(
            "Run in app",
            lambda: self.start_request("background"),
            "",
            "Allow changes in the selected app after confirmation",
        )
        self.clear_button = button("Clear", self.clear_task, "quiet")
        layout.addLayout(row(self.preview, self.act, None, self.clear_button))
        layout.addWidget(
            label(
                "Preview leaves the app unchanged. Run in app can change it. Press Esc twice to stop.",
                "small",
                True,
            )
        )
        layout.addWidget(label("Activity", "label"))
        self.results = logbox()
        self.results.setPlaceholderText(
            "Review the plan and any replies here. Audio and activity stay out of saved settings."
        )
        layout.addWidget(self.results, 2)
        self.task_controls = [
            self.target,
            self.refresh_button,
            self.editor,
            self.preview,
            self.act,
            self.talk,
            self.language,
            self.clear_button,
            self.edit_connection,
        ]

    def setup_connection(self):
        layout = self.page("Connection")
        layout.addWidget(label("Internal model server", "headline"))
        layout.addWidget(
            label(
                "Enter a private address. Hostnames use your PC’s DNS. Tests use generated samples only.",
                "small",
                True,
            )
        )
        self.url = field("https://inference.internal/v1")
        self.model = field("Exact ID registered on your server")
        self.auth = field("Optional bearer key for this session only")
        self.auth.setEchoMode(QLineEdit.EchoMode.Password)
        self.url.textEdited.connect(lambda _: self.auth.clear())
        self.ca = field("Windows trust store or a local CA file")
        self.browse = button("Browse", self.certificate)
        form = QGridLayout()
        form.setVerticalSpacing(9)
        form.setHorizontalSpacing(13)
        form.setColumnStretch(1, 1)
        for n, (title, widget) in enumerate(
            [
                ("API URL", self.url),
                ("Model ID", self.model),
                ("Bearer key", self.auth),
                ("CA certificate", self.ca),
            ]
        ):
            widget.setAccessibleName(title)
            form.addWidget(label(title, "label"), n, 0)
            form.addWidget(widget, n, 1, 1, 1 if n == 3 else 2)
        form.addWidget(self.browse, 3, 2)
        layout.addLayout(form)
        self.images = QCheckBox("Use app images if the model passes the image check")
        self.streaming = QCheckBox("Stream responses from the server")
        self.thinking = QCheckBox("Request disabled thinking (only if your gateway supports this option)")
        self.allow_http = QCheckBox("Allow unencrypted HTTP on the private network, including data and key")
        self.options = [self.images, self.streaming, self.thinking, self.allow_http]
        for option in self.options:
            layout.addWidget(option)
        self.connection_note = label(
            "Use a /v1 base URL or the full /v1/chat/completions path. If images are unsupported, Freefall selects controls only.",
            "note",
            True,
        )
        layout.addWidget(self.connection_note)
        layout.addStretch(1)
        self.test_button = button("Test and save", self.test_connection, "primary")
        self.undo_button = button("Revert", self.revert)
        self.reset_button = button("Forget connection", self.forget, "quiet")
        layout.addLayout(row(self.test_button, self.undo_button, None, self.reset_button))
        self.connection_controls = [
            self.url,
            self.model,
            self.auth,
            self.ca,
            self.browse,
            self.test_button,
            self.undo_button,
            self.reset_button,
        ] + self.options

    def setup_check(self):
        layout = self.page("Offline check")
        layout.addWidget(label("Test this copy of Freefall", "headline"))
        layout.addWidget(
            label(
                "Run this after extracting the ZIP, even on a disconnected PC. The check verifies the files, transcribes two bundled recordings, and runs a simulated desktop task against a temporary server on this PC.",
                "small",
                True,
            )
        )
        layout.addWidget(
            label("Your screen, microphone, saved server and key are never used in this check.", "note", True)
        )
        self.check_button = button("Run offline check", self.verify, "primary")
        layout.addLayout(row(self.check_button, None))
        self.checks = logbox()
        self.checks.setPlaceholderText("Results will appear here. You can select and copy them for IT.")
        layout.addWidget(self.checks, 1)
        self.live_button = button("Test a real window", self.live_check)
        self.live_mode = QComboBox()
        self.live_mode.setAccessibleName("Component to test")
        for title, mode in (("Local typing", "direct"), ("App controls", "controls"), ("App images", "images")):
            self.live_mode.addItem(title, mode)
        layout.addWidget(label("Optional Windows test", "label"))
        layout.addLayout(row(self.live_mode, self.live_button, None))

    def refresh(self):
        selected = self.target.currentText()
        self.target.clear()
        try:
            self.target.addItems(windows.visible_apps())
        except Exception:
            self.results.appendPlainText("Enter the executable name manually, for example notepad.exe.")
        self.target.setCurrentIndex(-1)
        self.target.setEditText(selected)

    def update_language(self):
        if self.language.currentIndex() < 0:
            return
        self.cfg = replace(self.cfg, language=self.language.currentData())
        try:
            settings.save(self.cfg)
        except UserError as exc:
            self.results.appendPlainText(str(exc))

    def clear_task(self):
        self.results.clear()
        self.editor.clear()
        self.footer.setText("Ready")
        self.editor.setFocus()

    def populate(self):
        cfg = self.cfg
        self.url.setText(cfg.url)
        self.model.setText(cfg.model)
        self.auth.setText(self.key)
        self.images.setChecked(cfg.images)
        self.streaming.setChecked(cfg.streaming)
        self.thinking.setChecked(cfg.disable_thinking)
        self.allow_http.setChecked(cfg.allow_http)
        self.ca.setText(cfg.ca_file)
        self.language.blockSignals(True)
        self.language.setCurrentIndex(self.language.findData(cfg.language))
        self.language.blockSignals(False)
        if cfg.url:
            ep = parse(cfg)
            mode = "App images and controls" if cfg.images else "App controls only"
            inform(self.info, ep.authority + "   ·   " + mode + "\n" + cfg.model)
        else:
            inform(self.info, "Built-in commands only. Set up your internal server for model-assisted tasks.")

    def sync(self):
        for i in range(3):
            self.tabs.setTabEnabled(i, self.job is None or i == self.tabs.currentIndex())
        for widget in (
            self.task_controls
            + self.connection_controls
            + [self.check_button, self.live_button, self.live_mode]
        ):
            widget.setEnabled(self.job is None)
        if self.job == "voice":
            self.talk.setEnabled(True)
        self.talk.setText("Finish" if self.job == "voice" else "Dictate")
        self.cancel_button.setVisible(self.job is not None)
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
            self.ca.setText(name)

    def revert(self):
        self.populate()
        inform(self.connection_note, "Restored the current settings.")

    def forget(self):
        try:
            settings.reset()
            self.key = ""
            self.cfg = Settings()
            self.populate()
            inform(
                self.connection_note,
                "Saved connection and language removed. Built-in commands remain available.",
            )
        except UserError as exc:
            inform(self.connection_note, str(exc), True)

    def test_connection(self):
        try:
            cfg = Settings(
                url=self.url.text().strip(),
                model=self.model.text().strip(),
                images=self.images.isChecked(),
                streaming=self.streaming.isChecked(),
                allow_http=self.allow_http.isChecked(),
                ca_file=self.ca.text().strip(),
                language=self.cfg.language,
                disable_thinking=self.thinking.isChecked(),
            )
            settings.validate(cfg)
            parse(cfg)
            key = self.auth.text().strip()
            Gateway(cfg, key)
        except UserError as exc:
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

    def confirm(self, task, cfg):
        mode = "Run in app" if task.mode == "background" else "Preview"
        shares = (
            "your request, readable app controls and app images"
            if cfg.images
            else "your request and readable app controls"
        )
        recipient = (
            ("The internal server " + parse(cfg).url + " may receive " + shares + ".\nModel ID   " + cfg.model)
            if cfg.url
            else "Built-in command. No model, control text or screenshots will be used."
        )
        scope = "Freefall uses the visible windows of the topmost matching app instance."
        warning = (
            (
                "This can change the app. Check the target and close sensitive documents. Keep the window visible. "
                "Press Esc twice to stop. Stopping cannot undo completed steps."
            )
            if task.mode == "background"
            else "Preview shows the proposed steps without sending input to the app."
        )
        box = QMessageBox(self)
        box.setWindowTitle("Review request")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"{mode}   ·   {task.app}")
        box.setInformativeText(f"{scope}\n\n{recipient}\n\n{warning}")
        yes = box.addButton(mode, QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() == yes

    def start_request(self, mode):
        task = Task(self.editor.toPlainText().strip(), self.target.currentText().strip(), mode, accepted=True)
        try:
            if not task.app:
                raise UserError("Select a running target app, or enter its executable name.")
            cfg = task.route(self.cfg)
        except UserError as exc:
            self.results.setPlainText(str(exc))
            self.footer.setText("Check the request")
            return
        if not self.confirm(task, cfg):
            return
        self.results.clear()
        key = self.key if cfg.url else ""
        self.begin(
            "task",
            "Starting the local desktop client…",
            lambda status, stop: asyncio.run(run(cfg, key, task, status, stop, review=self.review)),
        )

    async def review(self, app, summary, reason):
        decision = Future()
        self.events.put(("review", (app, summary, reason, decision)))
        try:
            return await asyncio.wrap_future(decision) is True
        finally:
            decision.cancel()

    def review_dialog(self, app, summary, reason, decision):
        # A native button click is required for this one action. Treat all supplied text as plain text.
        if decision.done() or self.stop.is_set():
            decision.cancel()
            return
        box = QMessageBox(self)
        box.setWindowTitle("Freefall safety check")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText("Review one step in " + app)
        box.setInformativeText(
            f"Proposed step\n{summary}\n\nReason for review\n{reason}\n\nDecline if this is unexpected. This prompt expires in 55 seconds."
        )
        approve = box.addButton("Approve this step", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Decline", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)

        def finish(_):
            if not decision.done():
                try:
                    decision.set_result(box.clickedButton() == approve and not self.stop.is_set())
                except RuntimeError:
                    pass
            box.deleteLater()

        timer = QTimer(box)
        timer.timeout.connect(lambda: box.reject() if decision.done() or self.stop.is_set() else None)
        timer.start(125)
        box.finished.connect(finish)
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.review_box = box
        box.open()

    def dictate(self):
        if self.job == "voice":
            self.finish.set()
            self.talk.setEnabled(False)
            self.footer.setText("Finishing the recording…")
            return
        from .voice import record

        self.finish = threading.Event()
        language = self.language.currentData()
        self.begin(
            "voice",
            "Opening the default microphone…",
            lambda status, stop: record(self.finish, stop, status, language),
        )

    def verify(self):
        from .checks import offline_check

        self.checks.clear()
        self.begin("check", "Running the offline check…", offline_check)

    def live_check(self):
        from .checks import desktop_check

        if (
            QMessageBox.question(
                self,
                "Test a real window",
                f"Selected test   ·   {self.live_mode.currentText()}\n\nFreefall will use its temporary test app, type a sample line into it, then close it. "
                "No model connection is used. Leave the test window visible until it closes. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.checks.clear()
            mode = self.live_mode.currentData()
            self.begin(
                "check", "Checking Windows input…", lambda status, stop: desktop_check(status, stop, mode)
            )

    def begin(self, name, title, work):
        if self.job is not None:
            return
        self.job = name
        self.stop = threading.Event()
        self.footer.setText(title)
        self.sync()

        def worker():
            try:
                value = work(lambda s: self.events.put(("status", str(s))), self.stop)
                self.events.put(("done", value))
            except UserError as exc:
                self.events.put(("error", str(exc)))
            except Exception as exc:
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

    def cancel(self):
        if self.job:
            self.stop.set()
            self.footer.setText("Stopping…")
            self.cancel_button.setEnabled(False)

    def process_events(self):
        while not self.events.empty():
            event, value = self.events.get()
            name = self.job
            if event == "review":
                self.review_dialog(*value)
                continue
            if event == "status":
                if name == "voice":
                    if not self.stop.is_set():
                        self.footer.setText(value)
                elif name == "check":
                    self.checks.appendPlainText(value)
                else:
                    self.footer.setText("Working in the selected app…")
                    self.results.appendPlainText(value)
                continue
            self.timer.stop()
            self.job = None
            self.sync()
            if self.stop.is_set() or getattr(value, "cancelled", False):
                self.footer.setText("Stopped")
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
        if name == "connection":
            inform(self.connection_note, error + " Current saved settings are unchanged.", True)
        elif name == "check":
            self.checks.appendPlainText("FAIL   " + error)
        else:
            self.results.appendPlainText(error)

    def complete(self, name, value):
        if name == "connection":
            cfg, key, message = value
            settings.save(cfg)
            self.cfg, self.key = cfg, key
            self.populate()
            inform(self.connection_note, message + " Settings saved. Return to Task.")
            self.footer.setText("Connection tested and saved")
        elif name == "check":
            self.checks.appendPlainText(value)
            self.footer.setText(
                "Desktop check passed" if value.startswith("Desktop") else "Offline check passed"
            )
        elif name == "voice":
            if value:
                self.editor.setPlainText((self.editor.toPlainText() + " " + value).strip())
                self.footer.setText("Review the transcript before continuing.")
                self.editor.setFocus()
            else:
                self.footer.setText("No audio recorded")
        elif name == "task":
            if value.summary and value.summary not in value.answers:
                self.results.appendPlainText(value.summary)
            if not self.results.toPlainText():
                self.results.appendPlainText("Task finished. Check the selected application.")
            calls = f"{value.calls} model request" + ("" if value.calls == 1 else "s")
            self.footer.setText("Finished   ·   " + calls)

    def closeEvent(self, event):
        if self.job is not None:
            self.pending_close = True
            self.cancel()
            event.ignore()
            return
        super().closeEvent(event)


def application():
    app = QApplication.instance() or QApplication(["Freefall"])
    app.setApplicationName("Freefall On-Prem")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    return app


def launch():
    app = application()
    window = Window()
    window.show()
    return app.exec()
