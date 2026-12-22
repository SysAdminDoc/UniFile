"""Shared dialog UI helpers."""

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QLayout, QScrollArea, QVBoxLayout, QWidget

_jobs: list[QThread] = []


def scrolling(content: QLayout) -> QScrollArea:
    """Put a layout in a pane that scrolls when the window is too small for it."""
    page = QWidget()
    page.setLayout(content)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(page)
    return area


def start_job(worker: QThread) -> None:
    """Start a worker that may go on after the window that asked for it has closed."""
    if not _jobs:
        QApplication.instance().aboutToQuit.connect(_end_jobs)
    _jobs[:] = [job for job in _jobs if not job.isFinished()]
    _jobs.append(worker)
    worker.start()


def running_job(kind: type) -> QThread | None:
    """Return the worker of this kind that's still busy, if there is one."""
    return next((job for job in _jobs if isinstance(job, kind) and job.isRunning()), None)


def _end_jobs() -> None:
    for job in _jobs:
        if hasattr(job, "cancel"):
            job.cancel()
    for job in _jobs:
        job.wait(5_000)


def build_dialog_header(t: dict, kicker: str, title: str, description: str) -> QFrame:
    """Create a consistent dialog header card used across settings and tools."""
    frame = QFrame()
    frame.setProperty("class", "card")
    frame.setStyleSheet(
        f".QFrame {{ background: {t['bg_alt']}; border: 1px solid {t['border']}; "
        f"border-radius: 16px; }}"
    )
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(4)

    lbl_kicker = QLabel(kicker.upper())
    lbl_kicker.setStyleSheet(
        f"color: {t['accent']}; font-size: 10px; font-weight: 700; letter-spacing: 1.6px;"
    )
    layout.addWidget(lbl_kicker)

    lbl_title = QLabel(title)
    lbl_title.setStyleSheet(f"color: {t['fg_bright']}; font-size: 21px; font-weight: 700;")
    layout.addWidget(lbl_title)

    lbl_desc = QLabel(description)
    lbl_desc.setWordWrap(True)
    lbl_desc.setStyleSheet(f"color: {t['muted']}; font-size: 12px; line-height: 1.4;")
    layout.addWidget(lbl_desc)
    return frame
