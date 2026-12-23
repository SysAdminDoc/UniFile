"""UniFile dialogs -- Advanced settings (AI Providers, Whisper, Semantic, Sidecars, Learning)."""
import os
import subprocess
import sys

from PyQt6.QtCore import QSettings, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from unifile.config import get_active_stylesheet, get_active_theme
from unifile.dialogs.common import build_dialog_header
from unifile.plain_text import QLabel, QMessageBox, plain


class DiskSpaceSettingsDialog(QDialog):
    """Configure the free-space floor used before filesystem applies."""

    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("Disk Space Protection")
        self.setMinimumSize(520, 300)
        self.setStyleSheet(get_active_stylesheet())
        self.settings = settings or QSettings("UniFile", "UniFile")
        self._build_ui()

    def _build_ui(self):
        from unifile.disk_space import (
            DEFAULT_MIN_FREE_MB,
            MAX_MIN_FREE_MB,
            min_free_mb_from_settings,
        )

        theme = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(build_dialog_header(
            theme,
            "Safety",
            "Disk Space Protection",
            "Stop a bulk move or rename before it starts when the destination volume would fall below a safe free-space floor.",
        ))

        self.lbl_status = QLabel(
            "The check includes the configured headroom and bytes needed for cross-volume copies."
        )
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        layout.addWidget(self.lbl_status)

        row = QHBoxLayout()
        row.addWidget(QLabel("Minimum free space"))
        self.spn_min_free = QSpinBox()
        self.spn_min_free.setRange(0, MAX_MIN_FREE_MB)
        self.spn_min_free.setValue(min_free_mb_from_settings(
            self.settings,
            default=DEFAULT_MIN_FREE_MB,
        ))
        self.spn_min_free.setSuffix(" MB")
        self.spn_min_free.setToolTip("Set to 0 to disable the free-space floor.")
        row.addWidget(self.spn_min_free)
        row.addStretch()
        layout.addLayout(row)

        hint = QLabel(
            f"Default: {DEFAULT_MIN_FREE_MB} MB. Same-volume renames still require this headroom;"
            " cross-volume moves also reserve the source bytes."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        layout.addWidget(hint)
        layout.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save Safety Setting")
        buttons.accepted.connect(self._save_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save_settings(self):
        from unifile.disk_space import MIN_FREE_MB_KEY

        self.settings.setValue(MIN_FREE_MB_KEY, self.spn_min_free.value())
        self.settings.sync()
        self.accept()


class ScanThrottleSettingsDialog(QDialog):
    """Configure pacing and battery-aware pauses for background scans."""

    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("Background Scan Throttle")
        self.setMinimumSize(560, 360)
        self.setStyleSheet(get_active_stylesheet())
        self.settings = settings or QSettings("UniFile", "UniFile")
        self._build_ui()

    def _build_ui(self):
        from unifile.scan_throttle import (
            DEFAULT_BATTERY_POLL_SECONDS,
            DEFAULT_DELAY_MS,
            DEFAULT_PAUSE_ON_BATTERY,
            MAX_BATTERY_POLL_SECONDS,
            MAX_DELAY_MS,
            load_scan_throttle_settings,
        )

        theme = get_active_theme()
        values = load_scan_throttle_settings(self.settings)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(build_dialog_header(
            theme,
            "Performance",
            "Background Scan Throttle",
            "Pace filesystem scans so large libraries do not saturate a hard drive. "
            "Cancellation remains responsive while a scan is paused.",
        ))

        row = QHBoxLayout()
        row.addWidget(QLabel("Delay between items"))
        self.spn_delay = QSpinBox()
        self.spn_delay.setRange(0, MAX_DELAY_MS)
        self.spn_delay.setValue(values['delay_ms'])
        self.spn_delay.setSuffix(" ms")
        self.spn_delay.setToolTip("Set to 0 to disable I/O pacing.")
        row.addWidget(self.spn_delay)
        row.addStretch()
        layout.addLayout(row)

        self.chk_pause_battery = QCheckBox(
            "Pause scans while running on battery power"
        )
        self.chk_pause_battery.setChecked(values['pause_on_battery'])
        self.chk_pause_battery.setToolTip(
            "The pause activates only when Windows reports a known battery state."
        )
        layout.addWidget(self.chk_pause_battery)

        poll_row = QHBoxLayout()
        poll_row.addWidget(QLabel("Battery status poll interval"))
        self.spn_poll = QSpinBox()
        self.spn_poll.setRange(1, MAX_BATTERY_POLL_SECONDS)
        self.spn_poll.setValue(values['battery_poll_seconds'])
        self.spn_poll.setSuffix(" seconds")
        poll_row.addWidget(self.spn_poll)
        poll_row.addStretch()
        layout.addLayout(poll_row)

        hint = QLabel(
            f"Defaults: {DEFAULT_DELAY_MS} ms per item, battery pause "
            f"{'on' if DEFAULT_PAUSE_ON_BATTERY else 'off'}, and a "
            f"{DEFAULT_BATTERY_POLL_SECONDS}-second power poll. Set the delay "
            "to 0 and uncheck battery pause for maximum throughput."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        layout.addWidget(hint)
        layout.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Save Scan Settings"
        )
        buttons.accepted.connect(self._save_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save_settings(self):
        from unifile.scan_throttle import save_scan_throttle_settings

        save_scan_throttle_settings(
            self.settings,
            delay_ms=self.spn_delay.value(),
            pause_on_battery=self.chk_pause_battery.isChecked(),
            battery_poll_seconds=self.spn_poll.value(),
        )
        self.accept()


class ThumbnailCacheSettingsDialog(QDialog):
    """Configure and clear the shared mmap-backed thumbnail cache."""

    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("Thumbnail Cache")
        self.setMinimumSize(560, 360)
        self.setStyleSheet(get_active_stylesheet())
        self.settings = settings or QSettings("UniFile", "UniFile")
        self._build_ui()

    def _build_ui(self):
        from unifile.thumbnail_cache import (
            DEFAULT_MAX_MB,
            MAX_MAX_MB,
            MIN_MAX_MB,
            get_thumbnail_cache,
            max_mb_from_settings,
        )

        theme = get_active_theme()
        values = get_thumbnail_cache().stats()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(build_dialog_header(
            theme,
            "Performance",
            "Shared Thumbnail Cache",
            "Keep one bounded cache for the PC grid, Tag Library, Collections, and Duplicate Finder. "
            "Encoded thumbnails are read through memory maps and evicted least-recently-used.",
        ))

        self.lbl_status = QLabel(
            f"Currently cached: {values['count']:,} thumbnails ({values['bytes'] / (1024 * 1024):.1f} MB)"
        )
        self.lbl_status.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        layout.addWidget(self.lbl_status)

        row = QHBoxLayout()
        row.addWidget(QLabel("Maximum cache size"))
        self.spn_max_mb = QSpinBox()
        self.spn_max_mb.setRange(MIN_MAX_MB, MAX_MAX_MB)
        self.spn_max_mb.setValue(max_mb_from_settings(self.settings))
        self.spn_max_mb.setSuffix(" MB")
        self.spn_max_mb.setToolTip("Least-recently-used thumbnails are removed above this cap.")
        row.addWidget(self.spn_max_mb)
        row.addStretch()
        layout.addLayout(row)

        hint = QLabel(
            f"Default: {DEFAULT_MAX_MB} MB. The cache stores encoded thumbnails only; source files are never copied or changed."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        layout.addWidget(hint)

        btn_clear = QPushButton("Clear Thumbnail Cache")
        btn_clear.clicked.connect(self._clear_cache)
        layout.addWidget(btn_clear)
        layout.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save Cache Setting")
        buttons.accepted.connect(self._save_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _clear_cache(self):
        from unifile.thumbnail_cache import get_thumbnail_cache

        removed = get_thumbnail_cache().clear()
        self.lbl_status.setText(f"Cleared {removed:,} cached thumbnail(s).")

    def _save_settings(self):
        from unifile.thumbnail_cache import save_max_mb

        save_max_mb(self.settings, self.spn_max_mb.value())
        self.accept()


class AIProviderSettingsDialog(QDialog):
    """Configure multi-provider AI backend (Ollama, OpenAI-compatible, Groq, OpenAI)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI Provider Settings")
        self.setMinimumSize(600, 520)
        self.setStyleSheet(get_active_stylesheet())
        from unifile.ai_providers import load_providers
        self._providers = load_providers()
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)

        layout.addWidget(build_dialog_header(
            _t,
            "Providers",
            "AI Provider Settings",
            "Configure fallback providers for classification. Lower priority numbers run first, so keep your fastest or most trusted provider at the top."
        ))

        lbl = QLabel(
            "Enable only the providers you want UniFile to try automatically. Local backends can leave the API key blank. "
            "Optional token rates feed the Provider Health dashboard's estimated cost column."
        )
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        layout.addWidget(lbl)

        self._provider_widgets = {}
        for key, cfg in self._providers.items():
            grp = QGroupBox(cfg.get('name', key))
            grp.setCheckable(True)
            grp.setChecked(cfg.get('enabled', False))
            g_lay = QGridLayout(grp)
            g_lay.setHorizontalSpacing(10)
            g_lay.setVerticalSpacing(8)

            helper = QLabel(
                f"Type: {cfg.get('type', 'provider')}  -  Set a lower priority number to try this provider earlier."
            )
            helper.setWordWrap(True)
            helper.setStyleSheet(f"color: {_t['muted']}; font-size: 10px;")
            g_lay.addWidget(helper, 0, 0, 1, 2)

            row = 1
            g_lay.addWidget(QLabel("URL:"), row, 0)
            url_edit = QLineEdit(cfg.get('url', ''))
            url_edit.setPlaceholderText("http://localhost:11434")
            g_lay.addWidget(url_edit, row, 1)

            row += 1
            g_lay.addWidget(QLabel("Model:"), row, 0)
            model_edit = QLineEdit(cfg.get('model', ''))
            g_lay.addWidget(model_edit, row, 1)

            row += 1
            g_lay.addWidget(QLabel("Vision Model:"), row, 0)
            vision_edit = QLineEdit(cfg.get('vision_model', ''))
            vision_edit.setPlaceholderText("(optional)")
            g_lay.addWidget(vision_edit, row, 1)

            row += 1
            g_lay.addWidget(QLabel("API Key:"), row, 0)
            key_edit = QLineEdit(cfg.get('api_key', ''))
            key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            key_edit.setPlaceholderText("(leave empty for local)")
            g_lay.addWidget(key_edit, row, 1)

            row += 1
            g_lay.addWidget(QLabel("Input $ / 1k tokens:"), row, 0)
            input_rate = QDoubleSpinBox()
            input_rate.setRange(0.0, 1000.0)
            input_rate.setDecimals(4)
            input_rate.setSingleStep(0.001)
            input_rate.setValue(float(cfg.get('input_cost_per_1k', 0.0) or 0.0))
            input_rate.setToolTip("Leave at 0 when the provider has no configured per-token price.")
            g_lay.addWidget(input_rate, row, 1)

            row += 1
            g_lay.addWidget(QLabel("Output $ / 1k tokens:"), row, 0)
            output_rate = QDoubleSpinBox()
            output_rate.setRange(0.0, 1000.0)
            output_rate.setDecimals(4)
            output_rate.setSingleStep(0.001)
            output_rate.setValue(float(cfg.get('output_cost_per_1k', 0.0) or 0.0))
            output_rate.setToolTip("Leave at 0 when the provider has no configured per-token price.")
            g_lay.addWidget(output_rate, row, 1)

            row += 1
            g_lay.addWidget(QLabel("Priority:"), row, 0)
            prio_spin = QSpinBox()
            prio_spin.setRange(1, 99)
            prio_spin.setValue(cfg.get('priority', 99))
            g_lay.addWidget(prio_spin, row, 1)

            row += 1
            btn_test = QPushButton("Test Connection")
            lbl_status = QLabel("Not checked yet")
            lbl_status.setStyleSheet(f"color: {_t['muted']}; font-size: 10px;")
            btn_test.clicked.connect(
                lambda _, u=url_edit, k=key_edit, t=cfg.get('type', 'ollama'),
                s=lbl_status, pid=key: self._test_provider(u.text(), k.text(), t, pid, s))
            h = QHBoxLayout()
            h.addWidget(btn_test)
            h.addWidget(lbl_status)
            h.addStretch()
            g_lay.addLayout(h, row, 0, 1, 2)

            layout.addWidget(grp)
            self._provider_widgets[key] = {
                'group': grp, 'url': url_edit, 'model': model_edit,
                'vision': vision_edit, 'api_key': key_edit, 'priority': prio_spin,
                'input_rate': input_rate, 'output_rate': output_rate,
            }

        layout.addStretch()

        # Buttons
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Save Provider Settings")
        btns.accepted.connect(self._save_and_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _test_provider(self, url, api_key, prov_type, provider_id, status_label):
        from unifile.ai_providers import AIProvider
        provider = AIProvider(
            {'type': prov_type, 'url': url, 'api_key': api_key, 'timeout': 5},
            provider_id=provider_id,
        )
        if provider.is_available():
            status_label.setText("Connected and ready")
            status_label.setStyleSheet(f"color: {get_active_theme()['green']}; font-size: 10px;")
        else:
            status_label.setText("Connection failed")
            status_label.setStyleSheet("color: #ef4444; font-size: 10px;")

    def _save_and_accept(self):
        from unifile.ai_providers import save_providers
        for key, widgets in self._provider_widgets.items():
            self._providers[key]['enabled'] = widgets['group'].isChecked()
            self._providers[key]['url'] = widgets['url'].text().strip()
            self._providers[key]['model'] = widgets['model'].text().strip()
            self._providers[key]['vision_model'] = widgets['vision'].text().strip()
            self._providers[key]['api_key'] = widgets['api_key'].text().strip()
            self._providers[key]['priority'] = widgets['priority'].value()
            self._providers[key]['input_cost_per_1k'] = widgets['input_rate'].value()
            self._providers[key]['output_cost_per_1k'] = widgets['output_rate'].value()
        save_providers(self._providers)
        self.accept()


class WhisperSettingsDialog(QDialog):
    """Configure Whisper audio transcription for content-based classification."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Whisper Audio Settings")
        self.setMinimumSize(400, 300)
        self.setStyleSheet(get_active_stylesheet())
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)

        from unifile.whisper_backend import WHISPER_MODELS, get_transcriber
        transcriber = get_transcriber()

        layout.addWidget(build_dialog_header(
            _t,
            "Audio",
            "Whisper Audio Settings",
            "Use transcription to classify audio and video files by spoken content, not just by filename."
        ))

        # Availability
        avail = transcriber.is_available
        self.lbl_status = QLabel(
            "Whisper is available."
            if avail else
            "Whisper is not installed yet. Install it with: pip install openai-whisper"
        )
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {_t['green'] if avail else '#ef4444'}; font-size: 11px;")
        layout.addWidget(self.lbl_status)

        # Model selection
        h = QHBoxLayout()
        h.addWidget(QLabel("Model Size"))
        self.cmb_model = QComboBox()
        for key, desc in WHISPER_MODELS.items():
            self.cmb_model.addItem(f"{key} - {desc}", key)
        idx = list(WHISPER_MODELS.keys()).index(transcriber._model_size) if transcriber._model_size in WHISPER_MODELS else 1
        self.cmb_model.setCurrentIndex(idx)
        h.addWidget(self.cmb_model)
        layout.addLayout(h)

        helper = QLabel("Smaller models run faster. Larger models usually improve accuracy on noisy recordings.")
        helper.setWordWrap(True)
        helper.setStyleSheet(f"color: {_t['muted']}; font-size: 11px; padding: 0 2px;")
        layout.addWidget(helper)

        # Clear cache button
        btn_clear = QPushButton("Clear Transcription Cache")
        btn_clear.clicked.connect(self._clear_cache)
        layout.addWidget(btn_clear)

        self.lbl_feedback = QLabel("")
        self.lbl_feedback.setWordWrap(True)
        self.lbl_feedback.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        layout.addWidget(self.lbl_feedback)

        layout.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Save Whisper Settings")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _clear_cache(self):
        from unifile.whisper_backend import get_transcriber
        get_transcriber().clear_cache()
        self.lbl_feedback.setText("Transcription cache cleared.")

    def get_model_size(self) -> str:
        return self.cmb_model.currentData() or "base"


class SemanticSearchSettingsDialog(QDialog):
    """Configure semantic/natural-language search via embeddings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Semantic Search Settings")
        self.setMinimumSize(620, 430)
        self.setStyleSheet(get_active_stylesheet())
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)

        layout.addWidget(build_dialog_header(
            _t,
            "Search",
            "Semantic Search Settings",
            "Semantic search finds files by meaning rather than exact keywords. Keep the embedding model available and the similarity threshold practical for your library."
        ))

        from unifile.semantic import (
            SemanticIndex,
            load_semantic_settings,
        )
        settings = load_semantic_settings()
        idx = SemanticIndex()

        # Status
        backend_status = idx.backend_status()
        if backend_status['active'] == 'onnx' and backend_status.get('available'):
            status_text = (
                f"ONNX backend ready ({backend_status.get('provider', 'CPUExecutionProvider')})."
            )
            status_color = _t['green']
        elif settings['backend'] == 'onnx':
            status_text = f"ONNX backend unavailable: {backend_status.get('error', 'model not found')}"
            status_color = '#ef4444'
        else:
            status_text = (
                "Auto mode will use the local ONNX model when present, then fall back to Ollama."
            )
            status_color = _t['muted']
        status = QLabel(status_text)
        status.setWordWrap(True)
        status.setStyleSheet(f"color: {status_color}; font-size: 11px;")
        layout.addWidget(status)

        count = idx.get_indexed_count()
        lbl_count = QLabel(f"{count:,} file{'s' if count != 1 else ''} are currently indexed.")
        lbl_count.setStyleSheet(f"color: {_t['fg']}; font-size: 12px;")
        layout.addWidget(lbl_count)

        # Backend
        # The search dialog reads these same persisted values, so changing
        # the backend here applies consistently to both index and query paths.
        h_backend = QHBoxLayout()
        h_backend.addWidget(QLabel("Embedding Backend"))
        self.cmb_backend = QComboBox()
        self.cmb_backend.addItem("Auto (ONNX → Ollama)", "auto")
        self.cmb_backend.addItem("ONNX (local)", "onnx")
        self.cmb_backend.addItem("Ollama", "ollama")
        backend_index = self.cmb_backend.findData(settings['backend'])
        self.cmb_backend.setCurrentIndex(max(0, backend_index))
        h_backend.addWidget(self.cmb_backend)
        layout.addLayout(h_backend)

        # Model
        h = QHBoxLayout()
        h.addWidget(QLabel("Ollama Model"))
        self.txt_model = QLineEdit(settings['model'])
        self.txt_model.setPlaceholderText("nomic-embed-text")
        h.addWidget(self.txt_model)
        layout.addLayout(h)

        # Local ONNX model directory
        h_onnx = QHBoxLayout()
        h_onnx.addWidget(QLabel("ONNX Model Folder"))
        self.txt_onnx_dir = QLineEdit(settings['onnx_model_dir'])
        self.txt_onnx_dir.setPlaceholderText("model.onnx + tokenizer.json")
        h_onnx.addWidget(self.txt_onnx_dir, 1)
        btn_browse_onnx = QPushButton("Browse")
        btn_browse_onnx.setProperty("class", "toolbar")
        btn_browse_onnx.clicked.connect(self._browse_onnx_dir)
        h_onnx.addWidget(btn_browse_onnx)
        layout.addLayout(h_onnx)

        h_provider = QHBoxLayout()
        h_provider.addWidget(QLabel("ONNX Execution Provider"))
        self.cmb_onnx_provider = QComboBox()
        self.cmb_onnx_provider.addItems(["Auto (CUDA → CPU)", "CPU", "CUDA"])
        provider_index = {"auto": 0, "cpu": 1, "cuda": 2}.get(settings['onnx_provider'], 0)
        self.cmb_onnx_provider.setCurrentIndex(provider_index)
        h_provider.addWidget(self.cmb_onnx_provider)
        layout.addLayout(h_provider)

        # Threshold
        h2 = QHBoxLayout()
        h2.addWidget(QLabel("Similarity Threshold"))
        self.spn_thresh = QSpinBox()
        self.spn_thresh.setRange(10, 90)
        self.spn_thresh.setValue(round(settings['threshold'] * 100))
        self.spn_thresh.setSuffix("%")
        h2.addWidget(self.spn_thresh)
        layout.addLayout(h2)

        thresh_hint = QLabel("Lower thresholds return broader matches. Higher thresholds are stricter and more precise.")
        thresh_hint.setWordWrap(True)
        thresh_hint.setStyleSheet(f"color: {_t['muted']}; font-size: 11px; padding: 0 2px;")
        layout.addWidget(thresh_hint)

        # Clear button
        btn_clear = QPushButton("Clear Semantic Index")
        btn_clear.clicked.connect(self._clear_index)
        layout.addWidget(btn_clear)

        layout.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("Save Search Settings")
        btns.accepted.connect(self._save_settings)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

        idx.close()

    def _browse_onnx_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Select ONNX Model Folder")
        if path:
            self.txt_onnx_dir.setText(path)

    def _save_settings(self):
        from unifile.semantic import save_semantic_settings
        provider = ["auto", "cpu", "cuda"][self.cmb_onnx_provider.currentIndex()]
        ok = save_semantic_settings({
            'backend': self.cmb_backend.currentData(),
            'model': self.txt_model.text().strip() or 'nomic-embed-text',
            'onnx_model_dir': self.txt_onnx_dir.text().strip(),
            'onnx_provider': provider,
            'threshold': self.spn_thresh.value() / 100.0,
        })
        if not ok:
            QMessageBox.warning(self, "Semantic Search Settings", "Could not save embedding settings.")
            return
        self.accept()

    def _clear_index(self):
        from unifile.semantic import SemanticIndex
        idx = SemanticIndex()
        idx.clear()
        idx.close()


class _SemanticSearchWorker(QThread):
    """Background worker so the UI stays responsive during embedding + query."""

    finished_ok = pyqtSignal(list)          # list[dict] of results
    finished_err = pyqtSignal(str)          # error message

    def __init__(self, query: str, limit: int, threshold: float, model: str):
        super().__init__()
        self.query = query
        self.limit = limit
        self.threshold = threshold
        self.model = model

    def run(self):
        try:
            from unifile.semantic import SemanticIndex
            idx = SemanticIndex(model=self.model)
            if not idx.is_available():
                idx.close()
                self.finished_err.emit(
                    "Embedding model not reachable. Make sure Ollama is running "
                    f"and `ollama pull {self.model}` has completed."
                )
                return
            results = idx.search(self.query, limit=self.limit,
                                 threshold=self.threshold)
            idx.close()
            self.finished_ok.emit(results)
        except Exception as e:
            self.finished_err.emit(f"{type(e).__name__}: {e}")


class SemanticSearchDialog(QDialog):
    """Natural-language search across previously-indexed files.

    Lets the user type a free-form query, runs it against the embedding
    index, and shows matching files sorted by similarity. Double-clicking
    a result reveals it in the OS file manager.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Semantic Search")
        self.setMinimumSize(820, 560)
        self.setStyleSheet(get_active_stylesheet())
        self._worker: _SemanticSearchWorker | None = None
        self._build_ui()
        self._refresh_status()

    # ── UI construction ─────────────────────────────────────────────────────

    def _build_ui(self):
        _t = get_active_theme()
        from unifile.semantic import load_semantic_settings
        settings = load_semantic_settings()
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(18, 18, 18, 18)

        layout.addWidget(build_dialog_header(
            _t,
            "Search",
            "Semantic Search",
            "Find files by meaning. Queries like \"photos from last summer\" "
            "or \"invoices with large totals\" match against the semantic "
            "index built by previous scans."
        ))

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(
            f"color: {_t['muted']}; font-size: 11px; padding: 0 2px;"
        )
        layout.addWidget(self.lbl_status)

        # ── Query row ──────────────────────────────────────────────────────
        query_row = QHBoxLayout()
        self.txt_query = QLineEdit()
        self.txt_query.setPlaceholderText(
            "Describe what you're looking for, e.g. \"tax documents from 2023\"…"
        )
        self.txt_query.returnPressed.connect(self._on_search)
        query_row.addWidget(self.txt_query, 1)

        self.btn_search = QPushButton("Search")
        self.btn_search.setProperty("class", "primary")
        self.btn_search.clicked.connect(self._on_search)
        query_row.addWidget(self.btn_search)
        layout.addLayout(query_row)

        # ── Parameters row ─────────────────────────────────────────────────
        params = QHBoxLayout()
        params.addWidget(QLabel("Model"))
        self.txt_model = QLineEdit(settings['model'])
        self.txt_model.setMaximumWidth(220)
        params.addWidget(self.txt_model)

        params.addSpacing(12)
        params.addWidget(QLabel("Similarity"))
        self.spn_thresh = QSpinBox()
        self.spn_thresh.setRange(5, 95)
        self.spn_thresh.setSuffix("%")
        self.spn_thresh.setValue(round(settings['threshold'] * 100))
        self.spn_thresh.setMaximumWidth(90)
        params.addWidget(self.spn_thresh)

        params.addSpacing(12)
        params.addWidget(QLabel("Max results"))
        self.spn_limit = QSpinBox()
        self.spn_limit.setRange(5, 500)
        self.spn_limit.setValue(50)
        self.spn_limit.setMaximumWidth(90)
        params.addWidget(self.spn_limit)
        params.addStretch()
        layout.addLayout(params)

        # ── Results table ──────────────────────────────────────────────────
        self.tbl = QTableWidget(0, 3)
        self.tbl.setHorizontalHeaderLabels(["Score", "File", "Description"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Interactive)
        self.tbl.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch)
        self.tbl.setColumnWidth(1, 280)
        self.tbl.itemDoubleClicked.connect(self._on_result_double_clicked)
        layout.addWidget(self.tbl, 1)

        # ── Footer ─────────────────────────────────────────────────────────
        footer = QHBoxLayout()
        self.lbl_hint = QLabel(
            "Double-click a row to reveal the file in your OS file manager."
        )
        self.lbl_hint.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        footer.addWidget(self.lbl_hint)
        footer.addStretch()
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.reject)
        footer.addWidget(btn_close)
        layout.addLayout(footer)

    # ── Actions ─────────────────────────────────────────────────────────────

    def _refresh_status(self):
        from unifile.semantic import SemanticIndex
        idx = SemanticIndex()
        try:
            count = idx.get_indexed_count()
            avail = idx.is_available()
        finally:
            idx.close()
        parts = [f"{count:,} file{'s' if count != 1 else ''} indexed"]
        if count == 0:
            parts.append(
                "Run a PC File Organizer scan with semantic search enabled "
                "to populate the index first."
            )
        parts.append(
            "Embedding model reachable."
            if avail else
            "Embedding model is not reachable — semantic search will fail "
            "until Ollama + `nomic-embed-text` are available."
        )
        self.lbl_status.setText("  •  ".join(parts))

    def _on_search(self):
        if self._worker is not None and self._worker.isRunning():
            return
        query = self.txt_query.text().strip()
        if not query:
            self.lbl_status.setText("Enter a query above and click Search.")
            return
        self.tbl.setRowCount(0)
        self.btn_search.setEnabled(False)
        self.btn_search.setText("Searching…")
        self._worker = _SemanticSearchWorker(
            query=query,
            limit=self.spn_limit.value(),
            threshold=self.spn_thresh.value() / 100.0,
            model=self.txt_model.text().strip() or "nomic-embed-text",
        )
        self._worker.finished_ok.connect(self._on_results)
        self._worker.finished_err.connect(self._on_search_error)
        self._worker.finished.connect(self._reset_search_button)
        self._worker.start()

    def _reset_search_button(self):
        self.btn_search.setEnabled(True)
        self.btn_search.setText("Search")

    def _on_results(self, results: list):
        if not results:
            self.lbl_status.setText(
                "No matches above the similarity threshold. Try lowering "
                "it, or rephrase the query."
            )
            return
        for r in results:
            row = self.tbl.rowCount()
            self.tbl.insertRow(row)
            score_item = QTableWidgetItem(f"{r['score']*100:.1f}%")
            score_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            file_item = QTableWidgetItem(os.path.basename(r.get('filepath', '')))
            file_item.setToolTip(plain(r.get('filepath', '')))
            # Store absolute path on the file-cell for the double-click handler
            file_item.setData(Qt.ItemDataRole.UserRole, r.get('filepath', ''))
            desc = r.get('description', '') or ''
            desc_item = QTableWidgetItem(desc[:200] + ('…' if len(desc) > 200 else ''))
            desc_item.setToolTip(plain(desc))
            self.tbl.setItem(row, 0, score_item)
            self.tbl.setItem(row, 1, file_item)
            self.tbl.setItem(row, 2, desc_item)
        self.lbl_status.setText(
            f"{len(results)} match{'es' if len(results) != 1 else ''} "
            f"(best {results[0]['score']*100:.1f}% similarity)."
        )

    def _on_search_error(self, message: str):
        self.lbl_status.setText(f"Search failed: {message}")

    def _on_result_double_clicked(self, item: QTableWidgetItem):
        row = item.row()
        path_item = self.tbl.item(row, 1)
        path = path_item.data(Qt.ItemDataRole.UserRole) if path_item else ''
        if not path or not os.path.exists(path):
            self.lbl_status.setText(f"File no longer exists: {path}")
            return
        _reveal_in_file_manager(path)


def _reveal_in_file_manager(path: str) -> None:
    """Cross-platform: open the OS file manager with `path` selected."""
    try:
        if sys.platform == 'win32':
            subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', '-R', path])
        else:
            subprocess.Popen(['xdg-open', os.path.dirname(path) or path])
    except (OSError, FileNotFoundError):
        pass


class SidecarSettingsDialog(QDialog):
    """Choose whether Organize writes an XMP sidecar next to each file."""

    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("XMP Sidecars")
        self.setMinimumWidth(560)
        self.setStyleSheet(get_active_stylesheet())
        self.settings = settings or QSettings("UniFile", "UniFile")
        self._build_ui()

    def _build_ui(self):
        theme = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(build_dialog_header(
            theme,
            "Metadata",
            "XMP Sidecars",
            "Save each file's category and tags in a small .xmp file next to it. digiKam, darktable and other "
            "photo apps can read it.",
        ))

        self.chk_auto = QCheckBox("Write a sidecar for every file I organize")
        self.chk_auto.setAccessibleDescription("photo.jpg gets a file named photo.jpg.xmp with its category and tags")
        self.chk_auto.setChecked(self.settings.value("auto_embed", False, type=bool))
        layout.addWidget(self.chk_auto)

        self.chk_people = QCheckBox("Add the names of people in photos as tags")
        self.chk_people.setAccessibleDescription(
            "Names come from the Face Library. People you haven't named yet are left out")
        self.chk_people.setToolTip("Names come from the Face Library. People you haven't named yet are left out.")
        self.chk_people.setChecked(self.settings.value("sidecar_people", False, type=bool))
        self.chk_people.setEnabled(self.chk_auto.isChecked())
        self.chk_auto.toggled.connect(self.chk_people.setEnabled)
        layout.addWidget(self.chk_people)

        hint = QLabel("Your files never change. Keywords, ratings and labels from other apps stay in a sidecar "
                      "that's already there, and Undo puts everything back.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        layout.addWidget(hint)
        layout.addStretch()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save_settings)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save_settings(self):
        self.settings.setValue("auto_embed", self.chk_auto.isChecked())
        self.settings.setValue("sidecar_people", self.chk_people.isChecked())
        self.accept()


class LearningStatsDialog(QDialog):
    """View and manage adaptive learning patterns."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Adaptive Learning")
        self.setMinimumSize(380, 280)
        self.setStyleSheet(get_active_stylesheet())
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)

        from unifile.learning import get_learner
        learner = get_learner()
        stats = learner.get_stats()

        layout.addWidget(build_dialog_header(
            _t,
            "Learning",
            "Adaptive Learning",
            "UniFile improves future classifications by learning from your corrections. Review what has been learned before deciding whether to reset it."
        ))

        info = QLabel(
            f"Total corrections: {stats['total_corrections']}\n"
            f"Extension patterns: {stats['extension_patterns']}\n"
            f"Token patterns: {stats['token_patterns']}\n"
            f"Folder patterns: {stats['folder_patterns']}\n"
            f"Size patterns: {stats['size_patterns']}"
        )
        info.setStyleSheet(
            f"color: {_t['fg']}; font-size: 12px; padding: 10px 12px; "
            f"background: {_t['bg_alt']}; border: 1px solid {_t['border']}; border-radius: 10px;"
        )
        layout.addWidget(info)

        btn_clear = QPushButton("Reset All Learned Patterns")
        btn_clear.setStyleSheet("QPushButton { color: #ef4444; }")
        btn_clear.clicked.connect(self._clear)
        layout.addWidget(btn_clear)

        layout.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        layout.addWidget(btns)

    def _clear(self):
        from unifile.learning import get_learner
        get_learner().clear()
        self.close()
