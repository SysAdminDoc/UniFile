"""Shared dialog UI helpers."""

from PyQt6.QtCore import QEvent, QSize, Qt, QThread
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFrame,
    QLayout,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from unifile.plain_text import QLabel

_jobs: list[QThread] = []


class _Pane(QScrollArea):
    def quiet_wheel(self) -> None:
        """Scroll the pane, not the value of a control the pointer happens to be over."""
        for kind in (QComboBox, QAbstractSpinBox, QSlider):
            for control in self.widget().findChildren(kind):
                if control.focusPolicy() == Qt.FocusPolicy.WheelFocus:
                    control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                control.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and watched is not self.widget() and not watched.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    def minimumSizeHint(self) -> QSize:
        wide = self.widget().minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width()
        return QSize(wide, super().minimumSizeHint().height())


def scrolling(content: QLayout | QWidget) -> QScrollArea:
    """Put a layout or widget in a pane that scrolls when the window is too short for it."""
    if isinstance(content, QLayout):
        page = QWidget()
        page.setLayout(content)
    else:
        page = content
    area = _Pane()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(page)
    area.quiet_wheel()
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
