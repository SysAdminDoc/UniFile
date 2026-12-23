"""What the main window says about Ollama, checked again while the window is open.

One background request answers whether Ollama is on and has the chosen model.
Every label that mentions the AI is set in `_show_ai_state`, so they can't
disagree with each other.
"""
import json
import os

from PyQt6.QtCore import QTimer

from unifile import config
from unifile.ollama import load_ollama_settings
from unifile.plain_text import plain
from unifile.workers import OllamaCheckWorker

_WAITING = '#f59e0b'


class AIStatusMixin:
    """Expected on the composed class: the `lbl_*` labels, `_log`, `_worker_controller`,
    `_refresh_workspace_copy` and `_show_scan_toast`."""

    AI_CHECK_MS = 30_000

    _ai_badge = "Checking AI"
    _ai_tip = "Looking for Ollama."
    _ai_state = ""
    _ai_worker = None
    _ai_check_again = False
    _ollama_ready = False

    def _start_ai_checks(self):
        """Look for Ollama now, then every half minute while the window is on screen."""
        self._ai_timer = QTimer(self)
        self._ai_timer.setInterval(self.AI_CHECK_MS)
        self._ai_timer.timeout.connect(self._on_ai_timer)
        self._ai_timer.start()
        self._check_ai()
        QTimer.singleShot(3_000, self._leave_nexa)

    def _on_ai_timer(self):
        if self.isVisible() and not self.isMinimized():
            self._check_ai()

    def _check_ai(self):
        if self._ai_worker is not None and self._ai_worker.isRunning():
            self._ai_check_again = True
            return
        settings = load_ollama_settings()
        self._ai_worker = OllamaCheckWorker(settings['url'], settings['model'])
        self._ai_worker.checked.connect(self._on_ai_checked)
        self._ai_worker.finished.connect(self._on_ai_check_done)
        self._worker_controller.start("ollama", self._ai_worker)

    def _on_ai_check_done(self):
        if self._ai_check_again:
            self._ai_check_again = False
            self._check_ai()

    def _on_ai_checked(self, state: str, badge: str, tip: str):
        if (state, badge, tip) == (self._ai_state, self._ai_badge, self._ai_tip):
            return
        self._ai_state, self._ai_badge, self._ai_tip = state, badge, tip
        self._ollama_ready = state == 'ready'
        self._show_ai_state()
        self._log(f"{badge}: {tip}")

    def _show_ai_state(self):
        """Paint every AI label from the last check, in the current theme."""
        t = config.get_active_theme()
        color = {'ready': t['green'], '': _WAITING, 'no_model': _WAITING}.get(self._ai_state, t['muted'])
        small = f"color: {color}; font-size: 11px;"
        self.lbl_workspace_ai.setText(self._ai_badge)
        self.lbl_workspace_ai.setStyleSheet(
            f"background: {t['selection']}; color: {color}; border: 1px solid {t['border']}; "
            "border-radius: 999px; padding: 4px 10px; font-size: 10px; font-weight: 700; letter-spacing: 0.5px;")
        self.lbl_llm_status.setText(self._ai_badge)
        self.lbl_llm_status.setStyleSheet(small + " background: transparent;")
        self.lbl_ollama.setText(f"● {self._ai_badge}")
        self.lbl_ollama.setStyleSheet(small + " font-family: monospace;")
        for label in (self.lbl_workspace_ai, self.lbl_llm_status, self.lbl_ollama):
            label.setToolTip(plain(self._ai_tip))
        self._refresh_workspace_copy()

    def _leave_nexa(self):
        """Tell people who had picked the Nexa backend, once, that Ollama does the work now."""
        path = os.path.join(config._APP_DATA_DIR, 'nexa_settings.json')
        try:
            with open(path, encoding='utf-8') as f:
                chosen = bool(json.load(f).get('enabled'))
        except FileNotFoundError:
            return
        except (OSError, ValueError, AttributeError):
            chosen = False
        try:
            os.remove(path)
        except OSError:
            return
        if chosen:
            notice = "Nexa no longer works with UniFile, so AI sorting uses Ollama now. Pick a model in Tools > Ollama LLM."
            self._log(notice)
            self._show_scan_toast(notice, duration_ms=15000)
