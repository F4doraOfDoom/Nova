"""In-memory, numeric performance reports. The benchmark never executes a model response."""

from __future__ import annotations

import asyncio
from collections import OrderedDict

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QGridLayout,
    QHeaderView,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .glass import Combo, Tick
from .policy import parse
from .timings import (
    BUDGET_MS,
    ENDPOINTS,
    EXTRA,
    GOAL_MS,
    PROFILES,
    STAGES,
    STRETCH_MS,
    Timeline,
    amount,
    fits,
    statistics_for,
)

GREEN = "#75f1bc"
RED = "#ff9aab"
INK = "#e8eef6"
MUTED = "#b7c5d9"
NEUTRAL = "#202832"


class Board(QWidget):
    posted = Signal(object)

    def __init__(self, window, layout, label, button, row):
        super().__init__()
        self.window = window
        self.runs = OrderedDict()
        self.connection = 1
        self.pending = None
        self.rendered = None
        self.posted.connect(self.receive, Qt.ConnectionType.QueuedConnection)
        layout.addWidget(self)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(9)
        self.title = label("Response time", "section")
        self.sample_button = button(
            "Replay audio",
            self.sample,
            "",
            "Run a timed recording locally. No microphone or Windows input.",
        )
        self.model_button = button(
            "Test model",
            self.model,
            "",
            "Measure server reply or speech through the model to a verified repaint.",
        )
        self.action_button = button(
            "Test scroll",
            self.action,
            "primary",
            "Test speech through a local model and verify a repaint in a disposable window.",
        )
        self.mic_button = button(
            "Test my voice",
            self.microphone,
            "primary",
            "Speak a scroll command directly or through local E5 to the sample window",
        )
        self.action_button.setObjectName("")
        self.actions = QGridLayout()
        self.actions.setSpacing(8)
        self.compact = None
        box.addLayout(self.actions)
        self.selector = Combo()
        self.selector.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.selector.setAccessibleName("Measurement history and stage budgets")
        self.selector.addItem("Latest measurement", 0)
        for code in (
            "hands",
            "hands_fast",
            "ptt",
            "hands_ask",
            "hands_label",
            "hands_local",
            "typed",
            "typed_label",
            "typed_local",
            "typed_ask",
            "sample",
            "standard_scroll",
            "scroll_test",
            "live_test",
            "e5_scroll",
            "mic_e5_scroll",
            "model_scroll",
            "mic_model_scroll",
            "warm_model",
            "server",
        ):
            self.selector.addItem("Budget · " + PROFILES[code][0], code)
        self.templates = self.selector.count()
        self.selector.currentIndexChanged.connect(self.show_run)
        self.copy_button = button("Copy report", self.copy, "quiet", "Copy only timings and fixed labels")
        self.clear_button = button("Clear", self.clear, "quiet")
        box.addLayout(row((self.selector, 1), self.copy_button, self.clear_button))
        self.headline = label("", "label", True)
        self.headline.setAccessibleName("Total response time")
        box.addWidget(self.headline)
        self.caption = label("", "small", True)
        box.addWidget(self.caption)
        self.table = QTableWidget(0, 4)
        self.table.setTabKeyNavigation(False)
        self.table.setHorizontalHeaderLabels(["Stage", "Budget", "Actual", "Result"])
        self.table.setAccessibleName("Milliseconds allocated and measured per stage")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.setMinimumHeight(230)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(88)
        for i in range(4):
            self.table.horizontalHeaderItem(i).setTextAlignment(
                (Qt.AlignmentFlag.AlignRight if i else Qt.AlignmentFlag.AlignLeft)
                | Qt.AlignmentFlag.AlignVCenter
            )
        for col, width in [(1, 100), (2, 119), (3, 123)]:
            self.table.setColumnWidth(col, width)
        self.table.setStyleSheet("""
            QTableWidget {border: 1px solid #3b4859; border-radius: 6px; background: #111720; font-size: 13px;}
            QTableWidget::item {padding: 0px 5px;}
            QHeaderView::section {background: #2b3542; color: #e3edff; font-size: 13px; font-weight: 600; padding: 6px; border:0px;}
        """)
        box.addWidget(self.table, 1)
        self.stats = label("", "label", True)
        box.addWidget(self.stats)
        self.notes = label("", "small", True)
        box.addWidget(self.notes)
        self.message = label(
            "Speak or type a command in Desktop to measure normal use. Test my voice measures your microphone.",
            "small",
            True,
        )
        box.addWidget(self.message)
        self.refresh = QTimer(self)
        self.refresh.setInterval(120)
        self.refresh.timeout.connect(self.show_run)
        self.arrange(False)
        self.show_run()

    def arrange(self, compact):
        if self.compact == compact:
            return
        self.compact = compact
        buttons = (self.sample_button, self.model_button, self.action_button, self.mic_button)
        self.title.setVisible(not compact)
        while self.actions.count():
            self.actions.takeAt(0)
        if not compact:
            self.actions.addWidget(self.title, 0, 0)
        self.actions.setColumnStretch(0, 1)
        self.actions.setColumnStretch(1, int(compact))
        for i, b in enumerate(buttons):
            self.actions.addWidget(b, *(divmod(i, 2) if compact else (0, i + 1)))
        self.table.horizontalHeader().setMinimumSectionSize(65 if compact else 88)
        for col, size in enumerate((69, 86, 94) if compact else (100, 119, 123), 1):
            self.table.setColumnWidth(col, size)

    def sync(self, idle, configured):
        self.model_button.setEnabled(idle and configured)
        self.model_button.setToolTip(
            "Measure your server alone or in a complete scroll test"
            if configured
            else "Test and save your server in Connection first."
        )
        self.sample_button.setEnabled(idle)
        self.action_button.setEnabled(idle)
        self.mic_button.setEnabled(idle)

    def connection_changed(self):
        self.connection += 1
        self.message.setText(
            f"Connection {self.connection} is current. Previous measurements remain in history."
        )

    def feed(self, result):
        # Tag before queuing. A save can precede delivery of an older result.
        self.posted.emit(result.for_connection(self.connection))

    def receive(self, result):
        is_new = result.number not in self.runs
        self.runs[result.number] = result
        if is_new:
            self.selector.insertItem(self.templates, self.item_title(result), result.number)
        elif not result.active:
            i = self.selector.findData(result.number)
            if i >= self.templates:
                self.selector.setItemText(i, self.item_title(result))
        while len(self.runs) > 100:
            removed, _ = self.runs.popitem(last=False)
            if removed == self.window.speed_number:
                self.window.speed_button.hide()
            self.selector.removeItem(self.selector.count() - 1)
        if self.isVisible():
            self.show_run()

    def item_title(self, r):
        return f"#{r.number}  {r.title}  ·  " + (
            "Estimated"
            if r.ok and r.estimated
            else amount(r.full, GOAL_MS, total=True)
            if r.ok
            else ENDPOINTS[r.outcome]
        )

    def showEvent(self, event):
        super().showEvent(event)
        self.show_run()

    def hideEvent(self, event):
        self.refresh.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.pending:
            meter = self.pending
            self.pending = None
            # Children may paint later in this same event. Finish on the next UI turn.
            QTimer.singleShot(0, lambda: meter.finish("replay"))

    def painted(self, meter):
        self.pending = meter
        self.message.setText(
            "Audio replay complete. “Scroll down” recognized locally. No Windows input was sent."
        )
        self.update()

        def expire():
            if self.pending is meter:
                self.pending = None
                meter.finish("stopped")

        QTimer.singleShot(2000, expire)

    def current(self):
        key = self.selector.currentData()
        if isinstance(key, str):
            return None, key
        r = self.runs.get(key) if key else next(reversed(self.runs.values()), None)
        return (r.now(), r.profile) if r else (None, "hands")

    def show_run(self, *_):
        r, profile = self.current()
        if r and r.active and self.isVisible():
            if not self.refresh.isActive():
                self.refresh.start()
        else:
            self.refresh.stop()
        self.copy_button.setEnabled(bool(r and not r.active))
        self.clear_button.setEnabled(bool(self.runs) and not any(s.active for s in self.runs.values()))
        budget = PROFILES[profile][1]
        rows = list(r.rows()) if r else [(code, n, None) for code, n in budget.items()]
        detail = []
        if r:
            detail = [(EXTRA[k], amount(v)) for k, v in r.extra]
        self.stats.setText(statistics_for(self.runs.values(), r) if r and not r.active else "")
        self.stats.setVisible(bool(self.stats.text()))
        if r:
            server_stages = {"dns", "link", "first", "rest"}
            network = sum(v for k, v in r.stages if k in server_stages)
            if network:
                detail.insert(0, ("Local", amount(max(0, r.total - network))))
                detail.insert(1, ("Model + network", amount(network)))
        if r and r.origin:
            detail.insert(0, (f"To prompt #{r.origin}", amount(r.previous, GOAL_MS, total=True)))
            detail.insert(1, ("Wait for confirmation", amount(r.wait)))
            detail.insert(2, ("After confirmation", amount(r.total, GOAL_MS, total=True)))
            if r.profile.startswith("hands"):
                detail.insert(3, ("Withdrawal safeguard", "760 ms quiet · exceeds target"))
        self.notes.setText("   ·   ".join(f"{name} {value}" for name, value in detail))
        self.notes.setVisible(bool(detail))
        if r and r.active:
            title = f"{STAGES[r.active][0]}   ·   {amount(r.total)} elapsed"
            color = INK if r.warmup or r.full < GOAL_MS else RED
        elif r and r.ok and r.warmup:
            title = f"Warm-up   ·   {amount(r.full)}   ·   Unscored"
            color = INK
        elif r and r.estimated and r.ok:
            title = f"About {amount(r.full)}   ·   Mic delay estimated   ·   Unscored"
            color = INK
        elif r and r.ok:
            passed = fits(r.full, GOAL_MS, total=True)
            value = amount(r.full, GOAL_MS, total=True)
            if r.observed:
                label = (
                    f"Under {GOAL_MS} ms"
                    if passed
                    else f"Over target by {amount(r.full - GOAL_MS)}"
                    if r.full > GOAL_MS
                    else "At limit"
                )
                title = f"{value}   ·   {label}"
                if r.outcome == "proposal":
                    title = f"{value} to approval prompt   ·   {label}"
            else:
                name = {
                    "proposal": "Prompt only",
                    "sent": "Dispatch only",
                    "client": "Client response",
                    "response": "Model test",
                    "preview": "Preview only",
                    "dictated": "Transcript",
                    "answer": "Answer only",
                    "replay": "Audio replay",
                }.get(r.outcome, "Feedback")
                title = f"{value}   ·   {name}   ·   Screen change unverified"
            if r.origin:
                title = "Full total   ·   " + title
            color = INK if not r.scorable else GREEN if passed else RED
        elif r:
            title = ENDPOINTS[r.outcome] + "   ·   " + amount(r.total)
            color = MUTED if r.outcome == "stopped" else RED
        else:
            title = f"Goal < {GOAL_MS} ms   ·   " + ("Stage budgets" if self.runs else "No results yet")
            color = INK
        if r and r.scorable:
            title += f"   ·   Goal < {GOAL_MS} ms"
        self.headline.setTextFormat(Qt.TextFormat.PlainText)
        self.headline.setText(title)
        self.headline.setStyleSheet(
            f"background:{'#40242a' if color == RED else '#133d3d' if color == GREEN else '#263647'};color:{color};font-size:17px;font-weight:600;padding:8px 12px;border-radius:5px;"
        )
        if r:
            detail = ENDPOINTS[r.outcome]
            if r.outcome == "painted" and r.sample:
                detail = "Fixed test phrase · No mic or display refresh"
            elif r.outcome in ("client", "sent", "launch"):
                detail += ". Target repaint time is unknown."
            elif r.outcome == "proposal":
                detail = "Approval prompt painted. No input sent." if r.observed else "Prompt paint unverified."
            elif r.outcome == "feedback" and not r.observed:
                detail = "Feedback paint unverified."
            elif r.outcome == "response" and r.profile != "warm_e5":
                detail += ". Server only."
            elif r.outcome == "replay":
                detail += ". Microphone and Windows input excluded."
            if r.origin:
                detail += " Full total includes confirmation."
            target = f"Goal < {GOAL_MS} ms ({BUDGET_MS} + {GOAL_MS - BUDGET_MS} reserve)"
            if r.warmup:
                target = "Warm-up excluded from scoring"
            self.caption.setText(f"#{r.number}   {r.title}   ·   {detail}   ·   {target}")
        else:
            self.caption.setText(
                PROFILES[profile][0]
                + f"   ·   {BUDGET_MS} ms allocated + {GOAL_MS - BUDGET_MS} ms reserve. Stretch goal < {STRETCH_MS} ms."
            )
        extra = 3 if r and r.origin else 0
        self.table.setRowCount(len(rows) + 1 + extra)
        if extra:
            prompt = self.runs.get(r.origin)
            self.line(
                0,
                "To prompt",
                BUDGET_MS,
                r.previous,
                False,
                "Request end to painted approval prompt.",
                total=True,
                provisional=not (prompt and prompt.outcome == "proposal" and prompt.observed),
                estimated=r.estimated,
            )
            self.line(
                1,
                "Approval wait",
                None,
                r.wait,
                False,
                "Prompt paint to the end of confirmation, including the human decision.",
            )
            self.line(
                2,
                "After confirmation",
                BUDGET_MS,
                r.total,
                bool(r.active),
                "Confirmation end to the recorded endpoint. Includes every stage below.",
                total=True,
                failed=not r.ok and not r.active,
                provisional=r.ok and not r.observed,
                estimated=r.estimated,
            )
        for pos, (code, limit, value) in enumerate(rows):
            active = bool(r and code == r.active)
            self.line(
                pos + extra,
                STAGES[code][0],
                limit,
                value,
                active,
                STAGES[code][1],
                estimated=bool(r and (r.warmup or (r.estimated and code in ("buffer", "end")))),
            )
        self.line(
            len(rows) + extra,
            "Full total" if extra else "Total",
            BUDGET_MS,
            r.full if r else None,
            bool(r and r.active),
            f"Only acknowledged feedback or verified target changes under {GOAL_MS} ms qualify.",
            total=True,
            failed=bool(r and not r.ok and not r.active),
            provisional=bool(r and r.ok and not r.observed),
            estimated=bool(r and (r.estimated or r.warmup)),
        )

    def line(
        self,
        pos,
        name,
        limit,
        value,
        active,
        tip,
        *,
        total=False,
        failed=False,
        provisional=False,
        estimated=False,
    ):
        bound = GOAL_MS if total else limit
        passed = None if value is None or bound is None else fits(value, bound, total=total)
        if failed:
            passed = False
            status = "Incomplete"
        elif estimated:
            status = "Unscored"
            passed = None
        elif active:
            status = "Running"
            if passed:
                passed = None
        elif value is None:
            status = "—"
        elif passed is None:
            status = "Included"
        elif provisional:
            status = "Timing only"
            passed = None
        elif total:
            status = f"Under {GOAL_MS}" if passed else "Over target"
        else:
            status = (
                "On budget" if passed else ("+<0.1 ms" if value - limit < 0.1 else f"+{value - limit:,.1f} ms")
            )
        color = GREEN if passed else RED if passed is False else MUTED
        for col, text in enumerate(
            (name, f"{limit} ms" if limit is not None else "—", amount(value, bound, total=total), status)
        ):
            cell = self.table.item(pos, col)
            if cell is None:
                cell = QTableWidgetItem()
                self.table.setItem(pos, col, cell)
            cell.setText(text)
            cell.setTextAlignment(
                (Qt.AlignmentFlag.AlignLeft if col == 0 else Qt.AlignmentFlag.AlignRight)
                | Qt.AlignmentFlag.AlignVCenter
            )
            cell.setToolTip(f"{name}   ·   {text}\n{tip}" if col else f"{name}\n{tip}")
            cell.setForeground(QBrush(QColor(color if col >= 2 else INK)))
            cell.setBackground(
                QBrush(
                    QColor(
                        ("#123732" if passed else "#40242a")
                        if col >= 2 and passed is not None
                        else NEUTRAL
                        if total or pos % 2
                        else "#18202a"
                    )
                )
            )
            font = self.table.font()
            if col in (1, 2):
                font.setFamily(QApplication.instance().property("monoFamily"))
                font.setPixelSize(12)
            font.setBold(total or col >= 2)
            cell.setFont(font)

    def copy(self):
        r, _ = self.current()
        if not r or r.active:
            return
        self.show_run()
        endpoint = ENDPOINTS[r.outcome]
        if r.outcome in ("proposal", "feedback") and not r.observed:
            endpoint = "Paint unverified"
        lines = [
            r.title + " | " + endpoint,
            self.headline.text(),
            self.caption.text(),
            "Stage\tBudget\tActual\tResult",
        ]
        for row in range(self.table.rowCount()):
            lines.append("\t".join(self.table.item(row, c).text() for c in range(4)))
        lines.append(self.notes.text())
        lines.append(self.stats.text())
        QApplication.clipboard().setText("\n".join(lines))
        self.message.setText(
            "Copied timings only. No prompt, transcript, app name, address or credential included."
        )

    def latest(self):
        self.selector.setCurrentIndex(0)
        self.show_run()

    def clear(self):
        if any(row.active for row in self.runs.values()):
            return
        self.runs.clear()
        self.window.reset_speed()
        while self.selector.count() > self.templates:
            self.selector.removeItem(self.templates)
        self.latest()
        self.message.setText("Cleared this session’s results.")

    def microphone(self):
        from .action_test import live

        w = self.window
        d = w.desktop
        language = d.language.currentData()
        word = d.wake.currentData()
        en, he = d.words
        panel = w.meetings.mic
        if not panel.available:
            self.message.setText("Choose and test a microphone on Desktop first.")
            return
        microphone = panel.selected
        options = QWidget()
        fields = QVBoxLayout(options)
        fields.setContentsMargins(0, 0, 0, 0)
        engine = Combo()
        engine.setAccessibleName("Local voice route")
        engine.addItem("Local model · E5", "e5")
        engine.addItem("Direct · Recognized command", "direct")
        fields.addWidget(engine)
        repeat = Tick("Run 20 times and show the 95th percentile")
        fields.addWidget(repeat)
        if not w.approve_request(
            "Test the microphone and scroll",
            "Measure speech to scroll",
            f"Microphone   {microphone.label}\n\nNova will listen for up to 15 seconds per scroll using "
            + d.language.currentText()
            + ". "
            f"Wait for Listening, then say “{en}, scroll down” or “{he}, גלול למטה”.\n\n"
            "This uses Fast scroll in the test window. Choose direct control or the local E5 model. Both stay on this PC. "
            "The timer ends when Windows confirms a repaint. For repeated tests, pause between commands and wait for the next prompt. Press Stop to finish early.",
            "Start test",
            options,
        ):
            return
        if not panel.available or panel.selected != microphone:
            self.message.setText("The microphone changed. Check it on Desktop and try again.")
            return
        count = 20 if repeat.isChecked() else 1
        route = engine.currentData()
        self.latest()
        w.begin(
            "scroll_test",
            "Voice test   ·   Wait for Listening",
            lambda status, stop: live(
                stop, self.feed, status, language, word, count=count, microphone=microphone, engine=route
            ),
        )

    def action(self):
        from .action_test import battery

        selection = Combo()
        selection.setAccessibleName("Local benchmark")
        for name, code in (
            ("Standard · Direct · 20 runs", "standard"),
            ("Fast scroll · Direct · 20 runs", "direct"),
            ("Fast scroll · E5 · Automatic language · 20 runs", "e5"),
            ("Fast scroll · E5 · Hebrew speech only · 20 runs", "hebrew"),
            ("Fast scroll · E5 · English speech only · 20 runs", "english"),
        ):
            selection.addItem(name, code)
        if not self.window.approve_request(
            "Test scroll",
            "Compare local speech paths",
            "Standard hands-free waits 380 ms for corrections. Optional Fast scroll can finish after 72 ms. Compare the Direct tests against the 500 ms goal. Both replay 20 English and Hebrew commands with both recognizers. E5 adds local inference.\n\nThe timer includes any local inference and ends when the test window repaints. No microphone, server or other apps are used.",
            "Start test",
            selection,
        ):
            return
        mode = selection.currentData()

        def run(status, stop):
            series = battery(
                stop,
                self.feed,
                status,
                engine="direct" if mode in ("standard", "direct") else "e5",
                fast_scroll=mode != "standard",
                language={"english": "en", "hebrew": "he"}.get(mode, ""),
            )
            return series.label + "   ·   " + series.summary

        self.latest()
        self.window.begin("scroll_test", "Measuring local speech to scroll paint…", run)

    def sample(self):
        from .listener import replay

        self.latest()
        self.message.setText("Loading the bundled speech recognizer…")
        self.window.begin(
            "replay", "Running local replay…", lambda status, stop: replay(stop, self.feed, status)
        )

    def model(self):
        from .intent import server_test

        w = self.window
        cfg, key = w.cfg, w.key
        if not cfg.url:
            return
        selection = Combo()
        selection.setAccessibleName("What to measure with the model")
        selection.addItem("Check 4 model replies · English + Hebrew", "model")
        selection.addItem("Bundled speech → model → repaint · 20 runs", "audio")
        panel = w.meetings.mic
        microphone = panel.selected if panel.available else None
        if microphone:
            selection.addItem("My microphone → model → repaint · once", "mic")
            selection.addItem("My microphone → model → repaint · 20 runs", "mic20")
        d = w.desktop
        language, word = d.language.currentData(), d.wake.currentData()
        en, he = d.words
        if not w.approve_request(
            "Test model",
            "Choose a model test",
            f"Server   {parse(cfg).url}\nModel   {cfg.model}\n\n"
            "The reply check sends up to four fixed text requests covering scrolling, show desktop and a refusal. Each is timed separately. Scroll tests use Fast scroll and send a warm-up, then one fixed text command per scroll. "
            "Only Nova’s test window can scroll. No user transcript, audio or screenshots are sent.\n\n"
            + (
                f"Microphone   {microphone.label}\nMicrophone options listen for up to 15 seconds per scroll using {d.language.currentText()}. Wait for Listening and say “{en}, scroll down” or “{he}, גלול למטה”."
                if microphone
                else "For voice tests, choose a microphone on Desktop first."
            ),
            "Start test",
            selection,
        ):
            return
        mode = selection.currentData()
        if mode in {"mic", "mic20"} and (not microphone or not panel.available or panel.selected != microphone):
            self.message.setText("The microphone changed. Check it on Desktop and try again.")
            return
        self.latest()
        if mode != "model":
            from .action_test import battery, live

            def test(status, stop):
                if mode == "audio":
                    r = battery(stop, self.feed, status, server=(cfg, key))
                    return r.label + "   ·   " + r.summary
                return live(
                    stop,
                    self.feed,
                    status,
                    language,
                    word,
                    count=1 if mode == "mic" else 20,
                    server=(cfg, key),
                    microphone=microphone,
                )

            w.begin("scroll_test", "Testing speech through the model…", test)
            return
        self.message.setText("Checking up to four fixed replies. No Windows input will be sent.")

        def probe(status, stop):
            meter = Timeline("server", "route", self.feed)
            return asyncio.run(server_test(cfg, key, meter, stop))

        w.begin("server", "Testing the selected model…", probe)
