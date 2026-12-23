"""Generate the synthetic UI controls and known hit rectangles for the vision comparison.
Optional offscreen regeneration. Existing screen fixtures are never overwritten.
"""

import json
import os

from paths import output


def main():
    import start

    start.prepare()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QPoint, QSize
    from PySide6.QtWidgets import (
        QDialog,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QPushButton,
        QStyle,
        QVBoxLayout,
    )

    from offline.ui import application

    app = application()
    if app.platformName() != "offscreen":
        raise RuntimeError("Use the Qt offscreen platform")
    out = output("Screens")
    out.mkdir(exist_ok=True)
    items = []
    for i, (dark, scale) in enumerate([(False, 1), (True, 1.5), (False, 1.8)]):

        def size(n, scale=scale):
            return round(scale * n)

        w = QDialog()
        w.resize(size(890), size(520))
        bg, fg, fill, line = (
            ("#1d2533", "#f5f8ff", "#293548", "#435066")
            if dark
            else ("#f2f6fa", "#202737", "#ffffff", "#d3d9e0")
        )
        w.setStyleSheet(f"""QWidget {{font: {size(16)}px 'Instrument Sans'; background:{bg}; color:{fg};}}
     QPushButton, QLineEdit,QListWidget{{background:{fill};border:1px solid {line};border-radius:{size(5)}px; padding:{size(7)}px;}}
     QPushButton[main="true"]{{background:#1464da;color:white;}}""")
        layout = QVBoxLayout(w)
        layout.setContentsMargins(*[size(18)] * 4)
        layout.setSpacing(size(14))
        title = QLabel("Project files   /   Design   /   Review")
        title.setStyleSheet(f"font-size:{size(22)}px;font-weight:600;")
        row = QHBoxLayout()
        row.addWidget(title)
        row.addStretch()
        test = []

        def icon(prompt, kind, w=w):
            b = QPushButton()
            b.setIcon(w.style().standardIcon(getattr(QStyle.StandardPixmap, "SP_" + kind)))
            b.setIconSize(QSize(size(21), size(21)))
            b.setFixedSize(size(40), size(38))
            return b

        icons = [
            ("refresh", "BrowserReload"),
            ("open folder", "DirOpenIcon"),
            ("save", "DialogSaveButton"),
            ("delete", "TrashIcon"),
            ("help", "DialogHelpButton"),
            ("close window", "TitleBarCloseButton"),
        ]
        icons = icons[i * 2 :] + icons[: i * 2]
        for query, name in icons:
            b = icon(query, name)
            row.addWidget(b)
            if query in ("save", "close window", "refresh"):
                test.append(("icon", query, b))
        layout.addLayout(row)
        bar = QHBoxLayout()
        path = QLineEdit("Design   /   Review")
        bar.addWidget(path, 2)
        search = QLineEdit()
        search.setPlaceholderText("Search files")
        bar.addWidget(search, 1)
        test.append(("text", "Search files", search))
        layout.addLayout(bar)
        middle = QHBoxLayout()
        nav = QListWidget()
        nav.addItems(
            [
                "Home",
                "Pinned",
                "Documents",
                "Downloads",
                "Pictures",
                "Music",
                "Videos",
                "Desktop",
                "Archive",
                "Trash",
            ]
        )
        nav.setMaximumWidth(size(189))
        nav.setSpacing(size(3))
        middle.addWidget(nav)
        files = QListWidget()
        files.setSpacing(size(5))
        files.addItems(
            [
                "  Design brief.pdf",
                "  Site map.png",
                "  Master plan.docx",
                "  Brand guidelines.pdf",
                "  Meeting notes.txt",
                "  Launch checklist.docx",
                "  Figures.xlsx",
                "  Draft copy.txt",
                "  Release notes.txt",
            ]
        )
        files.setCurrentRow(i + 1)
        middle.addWidget(files, 1)
        layout.addLayout(middle, 1)
        bottom = QHBoxLayout()
        labels = [
            ["New folder", "Export", "Cancel", "Open"],
            ["Open", "Rename", "New folder", "Cancel"],
            ["New folder", "Cancel", "Open", "Export"],
        ][i]
        for k, name in enumerate(labels):
            b = QPushButton(name)
            b.setFixedWidth(size(121))
            if name == "Open":
                b.setProperty("main", True)
            if name in ("Open", "Cancel", "New folder"):
                test.append(("text", name, b))
            if k == 1:
                bottom.addStretch()
            bottom.addWidget(b)
            if name == "Cancel":
                test.append(("Hebrew", "ביטול", b))
        layout.addLayout(bottom)
        test.append(("absent", "Print document", None))
        w.show()
        for _ in range(4):
            app.processEvents()
        file = f"panel{i}.png"
        if not w.grab().save(str(out / file)):
            raise OSError("Failed to save the synthetic panel")
        for kind, prompt, b in test:
            box = None
            if b:
                origin = b.mapTo(w, QPoint(0, 0))
                box = [origin.x(), origin.y(), b.width(), b.height()]
            items.append(dict(file=file, kind=kind, query=prompt, target=box))
        w.close()
    (out / "cases.json").write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    print(len(items))


if __name__ == "__main__":
    main()
