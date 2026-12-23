"""UniFile dialogs — Settings dialogs (Ollama, Photo, Face, Model Manager)."""
import base64

from PyQt6.QtCore import QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from unifile.accessibility import ensure_accessible_metadata
from unifile.bootstrap import HAS_CV2, HAS_FACE_RECOGNITION, HAS_REVERSE_GEOCODER
from unifile.confidence import ConfidenceTiers
from unifile.config import get_active_stylesheet, get_active_theme
from unifile.dialogs.common import build_dialog_header, running_job, scrolling, start_job
from unifile.ollama import (
    _MODEL_CATALOG,
    _MODEL_CATALOG_MAP,
    _OLLAMA_DEFAULTS,
    _normalize_ollama_url,
    _ollama_list_models,
    load_ollama_settings,
    normalize_vision_batch_size,
    save_ollama_settings,
)
from unifile.photos import _PHOTO_FOLDER_PRESETS, FaceDB, load_photo_settings, save_photo_settings, sface_file
from unifile.plain_text import QInputDialog, QLabel, plain
from unifile.profiles import get_active_profile_name, get_confidence_tiers, get_profile_names
from unifile.workers import (
    ModelDeleteWorker,
    ModelListWorker,
    ModelPullWorker,
    OllamaCheckWorker,
    format_size,
)

_AMBER = "#f59e0b"
_RED = "#ef4444"


class ConfidenceTiersDialog(QDialog):
    """Configure review and automation thresholds for each scan profile."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Confidence Tiers")
        self.setMinimumWidth(500)
        self.setStyleSheet(get_active_stylesheet())
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(build_dialog_header(
            _t,
            "Review policy",
            "Confidence Tiers",
            "Use a high-confidence tier for unattended jobs, keep medium-confidence "
            "results for review, and skip weak matches. Each scan profile can have its own policy.",
        ))

        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("Scan profile:"))
        self.cmb_profile = QComboBox()
        self.cmb_profile.addItems(get_profile_names())
        active_name = get_active_profile_name()
        active_index = self.cmb_profile.findText(active_name)
        if active_index >= 0:
            self.cmb_profile.setCurrentIndex(active_index)
        self.cmb_profile.currentTextChanged.connect(self._load_profile)
        profile_row.addWidget(self.cmb_profile, 1)
        layout.addLayout(profile_row)

        tier_grid = QGridLayout()
        tier_grid.setHorizontalSpacing(14)
        tier_grid.setVerticalSpacing(8)
        tier_grid.addWidget(QLabel("Auto-apply threshold:"), 0, 0)
        self.spn_auto = QSpinBox()
        self.spn_auto.setRange(0, 100)
        self.spn_auto.setSuffix("%")
        self.spn_auto.setToolTip("Results at or above this score may be applied by scheduled jobs.")
        tier_grid.addWidget(self.spn_auto, 0, 1)
        tier_grid.addWidget(QLabel("Suggest threshold:"), 1, 0)
        self.spn_suggest = QSpinBox()
        self.spn_suggest.setRange(0, 100)
        self.spn_suggest.setSuffix("%")
        self.spn_suggest.setToolTip("Results from this score up to the auto-apply threshold stay selected for review.")
        tier_grid.addWidget(self.spn_suggest, 1, 1)
        layout.addLayout(tier_grid)

        self.lbl_summary = QLabel()
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        layout.addWidget(self.lbl_summary)

        self.spn_auto.valueChanged.connect(self._constrain_suggest)
        self.spn_suggest.valueChanged.connect(self._constrain_auto)

        footer = QHBoxLayout()
        btn_reset = QPushButton("Reset defaults")
        btn_reset.setProperty("class", "toolbar")
        btn_reset.clicked.connect(self._reset_defaults)
        footer.addWidget(btn_reset)
        footer.addStretch()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)
        self.cmb_profile.setAccessibleName("Scan profile")
        self.spn_auto.setAccessibleName("Auto-apply threshold")
        self.spn_suggest.setAccessibleName("Suggest threshold")
        ensure_accessible_metadata(self, "Confidence tiers")

        self._load_profile(self.cmb_profile.currentText())

    def _load_profile(self, name: str):
        tiers = get_confidence_tiers(name)
        self.spn_auto.blockSignals(True)
        self.spn_suggest.blockSignals(True)
        self.spn_auto.setMinimum(0)
        self.spn_suggest.setMaximum(100)
        self.spn_suggest.setValue(tiers.suggest)
        self.spn_auto.setValue(tiers.auto_apply)
        self.spn_suggest.setMaximum(tiers.auto_apply)
        self.spn_auto.setMinimum(tiers.suggest)
        self.spn_auto.blockSignals(False)
        self.spn_suggest.blockSignals(False)
        self._update_summary()

    def _constrain_suggest(self, value: int):
        self.spn_suggest.setMaximum(value)
        if self.spn_suggest.value() > value:
            self.spn_suggest.setValue(value)
        self._update_summary()

    def _constrain_auto(self, value: int):
        self.spn_auto.setMinimum(value)
        if self.spn_auto.value() < value:
            self.spn_auto.setValue(value)
        self._update_summary()

    def _update_summary(self):
        tiers = ConfidenceTiers(self.spn_auto.value(), self.spn_suggest.value())
        self.lbl_summary.setText(tiers.describe())

    def _reset_defaults(self):
        self.spn_auto.setMinimum(0)
        self.spn_suggest.setMaximum(100)
        self.spn_suggest.setValue(70)
        self.spn_auto.setValue(90)
        self.spn_suggest.setMaximum(90)
        self.spn_auto.setMinimum(70)
        self._update_summary()

    def get_profile_name(self) -> str:
        return self.cmb_profile.currentText()

    def get_tiers(self) -> ConfidenceTiers:
        return ConfidenceTiers(self.spn_auto.value(), self.spn_suggest.value())


class _OllamaLookWorker(OllamaCheckWorker):
    """Ask what state Ollama is in and which models it has."""
    found = pyqtSignal(str, str, list)  # state, what to do about it, model names

    def run(self):
        state, _badge, tip = self.look()
        self.found.emit(state, tip, [] if state == 'off' else _ollama_list_models(self.url))


def _changed(now: dict, shown: dict) -> dict:
    """What was changed in a window. A stored value outside a control's range looks different there and is kept."""
    return {key: value for key, value in now.items() if key not in shown or shown[key] != value}


class OllamaSettingsDialog(QDialog):
    """Choose the Ollama server and model, and how the model is used."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ollama LLM Settings")
        self.resize(640, 640)
        self.setStyleSheet(get_active_stylesheet())
        self.settings = load_ollama_settings()
        self._look_worker = None
        self._look_again = False
        self._late_look = None  # its answer comes after a download ended, and mustn't hide how
        self._download = None
        self._build_ui()
        self._shown = self._values()
        self._select_preset(self.settings['model'])
        self._look()
        download = running_job(ModelPullWorker)
        if download is not None:
            self._show_download(download)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(18, 18, 18, 18)
        root.addWidget(build_dialog_header(
            get_active_theme(), "AI", "Ollama Settings",
            "Pick the model that sorts your files. It runs on your own computer or server."))
        tabs = QTabWidget()
        tabs.addTab(self._model_page(), "Model")
        tabs.addTab(scrolling(self._options_page()), "Options")
        root.addWidget(tabs, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_save = QPushButton("Save AI Settings")
        btn_save.setProperty("class", "primary")
        btn_save.clicked.connect(self._save)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_save)
        footer.addWidget(btn_cancel)
        root.addLayout(footer)

        ensure_accessible_metadata(self, "Ollama settings")
        self.setTabOrder(self.txt_url, self.lst_models)
        self.txt_url.setFocus()

    @staticmethod
    def _row(form: QGridLayout, label: str, control: QWidget, tip: str):
        control.setAccessibleName(label)
        control.setAccessibleDescription(tip)
        control.setToolTip(tip)
        row = form.rowCount()
        form.addWidget(QLabel(label), row, 0)
        form.addWidget(control, row, 1)

    def _model_page(self) -> QWidget:
        t = get_active_theme()
        tab = QWidget()
        page = QVBoxLayout(tab)
        page.setSpacing(10)
        form = QGridLayout()
        form.setColumnStretch(1, 1)
        self.txt_url = QLineEdit(self.settings['url'])
        self.txt_url.setPlaceholderText(_OLLAMA_DEFAULTS['url'])
        self.txt_url.setClearButtonEnabled(True)
        self.txt_url.editingFinished.connect(self._on_url_edited)
        self._row(form, "Server", self.txt_url, "Leave it as it is unless Ollama runs on another computer.")
        self.cmb_model = QComboBox()
        self.cmb_model.setEditable(True)
        self.cmb_model.addItem(self.settings['model'])
        self.cmb_model.textActivated.connect(self._on_model_typed)
        self._row(form, "Model", self.cmb_model, "A model Ollama already has, or the name of one to download.")
        page.addLayout(form)

        page.addWidget(QLabel("Presets"))
        self.lst_models = QListWidget()
        self.lst_models.setAccessibleName("Presets")
        self.lst_models.setAccessibleDescription("Models with settings that suit them")
        self.lst_models.setMinimumHeight(100)
        self.lst_models.setStyleSheet(
            f"QListWidget {{ background: {t['input_bg']}; border: 1px solid {t['border']}; border-radius: 4px; }}"
            f"QListWidget::item {{ padding: 5px 10px; }}"
            f"QListWidget::item:selected {{ background: {t['selection']}; color: {t['fg_bright']}; }}")
        group = None
        for entry in _MODEL_CATALOG:
            if entry['group'] != group:
                group = entry['group']
                heading = QListWidgetItem(group)
                heading.setFlags(Qt.ItemFlag.NoItemFlags)
                heading.setForeground(QColor(t['muted']))
                font = heading.font()
                font.setBold(True)
                heading.setFont(font)
                self.lst_models.addItem(heading)
            item = QListWidgetItem(entry['label'])
            item.setData(Qt.ItemDataRole.UserRole, entry['name'])
            item.setToolTip(plain(entry['description']))
            item.setForeground(QColor(t['accent'] if entry.get('vision') else t['fg']))
            self.lst_models.addItem(item)
        self.lst_models.currentItemChanged.connect(self._on_preset_picked)
        self.lst_models.itemClicked.connect(self._on_preset_picked)  # the marked one can be picked again
        page.addWidget(self.lst_models, 1)

        self.lbl_desc = QLabel("A preset also fills in the settings under Options.")
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet(f"color: {t['muted']}; font-size: 11px;")
        page.addWidget(self.lbl_desc)

        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        page.addWidget(self.lbl_status)
        buttons = QHBoxLayout()
        self.btn_check = QPushButton("Check again")
        self.btn_check.setToolTip("Ask Ollama whether it's on and which models it has")
        self.btn_check.clicked.connect(self._look)
        self.btn_pull = QPushButton("Download model")
        self.btn_pull.setProperty("class", "success")
        self.btn_pull.clicked.connect(self._start_or_stop_download)
        self.btn_pull.hide()
        self.btn_get = QPushButton("Get Ollama")
        self.btn_get.setToolTip("Open ollama.com/download in your browser")
        self.btn_get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://ollama.com/download")))
        self.btn_get.hide()
        btn_manager = QPushButton("Manage models")
        btn_manager.setToolTip("See, download and delete the models on this server")
        btn_manager.clicked.connect(self._open_model_manager)
        for button in (self.btn_check, self.btn_pull, self.btn_get, btn_manager):
            if button is not self.btn_pull:
                button.setProperty("class", "toolbar")
            buttons.addWidget(button)
        buttons.addStretch()
        page.addLayout(buttons)
        return tab

    def _options_page(self) -> QVBoxLayout:
        page = QVBoxLayout()
        page.setSpacing(10)

        def group(title: str) -> QGridLayout:
            box = QGroupBox(title)
            page.addWidget(box)
            grid = QGridLayout(box)
            grid.setColumnStretch(1, 1)
            return grid

        def number(key: str, low: int, high: int, step: int = 1, suffix: str = "") -> QSpinBox:
            box = QSpinBox()
            box.setRange(low, high)
            box.setSingleStep(step)
            box.setSuffix(suffix)
            box.setValue(int(self.settings.get(key, _OLLAMA_DEFAULTS[key])))
            return box

        form = group("Answers")
        self.spn_temp = QSlider(Qt.Orientation.Horizontal)
        self.spn_temp.setRange(0, 10)
        self.lbl_temp = QLabel()
        self.spn_temp.valueChanged.connect(lambda value: self.lbl_temp.setText(f"{value / 10:.1f}"))
        self.spn_temp.setValue(round(self.settings['temperature'] * 10))
        self.lbl_temp.setText(f"{self.spn_temp.value() / 10:.1f}")
        temperature = QHBoxLayout()
        temperature.addWidget(self.spn_temp, 1)
        temperature.addWidget(self.lbl_temp)
        self.spn_temp.setAccessibleName("Temperature")
        self.spn_temp.setAccessibleDescription("Low gives the same answer each time, high varies more")
        self.spn_temp.setToolTip("Low gives the same answer each time, high varies more")
        form.addWidget(QLabel("Temperature"), 0, 0)
        form.addLayout(temperature, 0, 1)
        self.spn_tokens = number('num_predict', 256, 8192, 512, " tokens")
        self._row(form, "Longest answer", self.spn_tokens, "How much the model may write for one request")
        self.spn_batch = number('batch_size', 1, 25)
        self._row(form, "Folders per request", self.spn_batch, "Fewer is more reliable, more is faster")
        self.chk_think = QCheckBox("Let the model think first")
        self.chk_think.setToolTip("Slower, but it may sort better. Works with models that support it, such as Qwen3.")
        self.chk_think.setChecked(self.settings['think'])
        form.addWidget(self.chk_think, form.rowCount(), 0, 1, 2)

        form = group("Pictures")
        self.chk_vision = QCheckBox("Show pictures to models that can see them")
        self.chk_vision.setChecked(self.settings['vision_enabled'])
        form.addWidget(self.chk_vision, 0, 0, 1, 2)
        self.spn_vision_mb = number('vision_max_file_mb', 1, 100, suffix=" MB")
        self._row(form, "Largest picture", self.spn_vision_mb, "Bigger pictures are sorted without the model seeing them")
        self.spn_vision_px = number('vision_max_pixels', 256, 4096, 256, " px")
        self._row(form, "Shrink to", self.spn_vision_px, "The longest side of the copy that goes to the model")
        self.spn_vision_batch = number('vision_batch_size', 1, 32)
        self.spn_vision_batch.setValue(normalize_vision_batch_size(self.settings['vision_batch_size']))
        self._row(form, "Pictures per request", self.spn_vision_batch, "More is faster but needs more memory")

        form = group("Text")
        self.chk_content = QCheckBox("Read the text in files")
        self.chk_content.setToolTip("The start of PDFs, documents and code goes to the model for better names")
        self.chk_content.setChecked(self.settings['content_extraction'])
        form.addWidget(self.chk_content, 0, 0, 1, 2)
        self.spn_content_chars = number('content_max_chars', 200, 2000, 100, " characters")
        self._row(form, "Text per file", self.spn_content_chars, "How much of each file's text the model gets")
        page.addStretch()
        return page

    # ── Model and preset ─────────────────────────────────────────────────────
    def _model(self) -> str:
        return self.cmb_model.currentText().strip() or _OLLAMA_DEFAULTS['model']

    def _url(self) -> str:
        return _normalize_ollama_url(self.txt_url.text().strip())

    def _select_preset(self, model: str):
        """Mark the row of a model without touching the settings, which may be the user's own."""
        rows = (self.lst_models.item(row) for row in range(self.lst_models.count()))
        self.lst_models.blockSignals(True)
        self.lst_models.setCurrentItem(
            next((item for item in rows if item.data(Qt.ItemDataRole.UserRole) == model), None))
        self.lst_models.blockSignals(False)
        entry = _MODEL_CATALOG_MAP.get(model)
        if entry:
            self.lbl_desc.setText(entry['description'])

    def _on_preset_picked(self, item):
        entry = _MODEL_CATALOG_MAP.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
        if entry is None:
            return
        for key in ('temperature', 'num_predict', 'batch_size', 'think'):
            self._shown.pop(key, None)  # the preset's value goes in even if the control already showed it
        self.cmb_model.setCurrentText(entry['name'])
        self.spn_temp.setValue(round(entry['temperature'] * 10))
        self.spn_tokens.setValue(entry['num_predict'])
        self.spn_batch.setValue(entry['batch_size'])
        self.chk_think.setChecked(entry.get('think', False))
        self.lbl_desc.setText(entry['description'])
        self._look()

    def _on_model_typed(self, model: str):
        self._select_preset(model.strip())
        self._look()

    def _on_url_edited(self):
        if self._look_worker is None or self._look_worker.url != self._url():
            self._look()

    # ── What Ollama says ─────────────────────────────────────────────────────
    def _say(self, text: str, color: str):
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _look(self):
        """Ask Ollama in the background. A second question waits for the first answer."""
        if self._look_worker is not None and self._look_worker.isRunning():
            self._look_again = True
            return
        if self._download is None:
            self._say("Checking Ollama...", get_active_theme()['muted'])
        self._look_worker = _OllamaLookWorker(self._url(), self._model())
        self._look_worker.found.connect(self._on_found)
        self._look_worker.finished.connect(self._on_look_done)
        start_job(self._look_worker)

    def _on_look_done(self):
        if self._look_again:
            self._look_again = False
            self._look()

    def _on_found(self, state: str, tip: str, models: list):
        typed = self.cmb_model.currentText()
        self.cmb_model.clear()
        self.cmb_model.addItems(models)
        self.cmb_model.setCurrentText(typed)
        for row in range(self.lst_models.count()):
            item = self.lst_models.item(row)
            entry = _MODEL_CATALOG_MAP.get(item.data(Qt.ItemDataRole.UserRole))
            if entry:
                here = entry['name'] in models or f"{entry['name']}:latest" in models
                item.setText(f"{entry['label']}  (downloaded)" if here else entry['label'])
        self.btn_get.setVisible(state == 'off')
        if self._download is not None or self._look_worker is self._late_look:
            return  # the status line belongs to the download
        t = get_active_theme()
        self.btn_pull.setVisible(state == 'no_model')
        if state == 'ready':
            self._say(f"Ollama is on and has {self._look_worker.model}.", t['green'])
        elif state == 'no_model':
            self._say(f"Ollama is on, but it doesn't have {self._look_worker.model} yet.", _AMBER)
        else:
            self._say(tip, _AMBER)

    # ── Download ─────────────────────────────────────────────────────────────
    def _start_or_stop_download(self):
        if self._download is not None:
            self.btn_pull.setEnabled(False)
            self._download.cancel()
        elif running_job(ModelPullWorker) is None:
            worker = ModelPullWorker(self._model(), self._url())
            self._show_download(worker)
            start_job(worker)

    def _show_download(self, worker: ModelPullWorker):
        """Follow a download, also one that was started before this window opened."""
        self._download = worker
        self.btn_pull.setText("Stop download")
        self.btn_pull.setEnabled(True)
        self.btn_pull.show()
        self._say(f"Downloading {worker.model}. It goes on if you close this window.", _AMBER)
        worker.progress.connect(self._on_download_progress)
        worker.finished.connect(self._on_download_done)

    def _on_download_progress(self, done: int, total: int, _status: str):
        if total and self._download is not None:
            self._say(f"Downloading {self._download.model}: {format_size(done)} of {format_size(total)}. "
                      "It goes on if you close this window.", _AMBER)

    def _on_download_done(self, success: bool, model: str):
        worker, self._download = self._download, None
        self._late_look = self._look_worker
        self.btn_pull.setText("Download model")
        self.btn_pull.setEnabled(True)
        if success:
            self._look()
        elif worker.cancelled:
            self._say(f"The download of {model} was stopped. What's there so far is kept.", get_active_theme()['muted'])
        else:
            self._say(f"The download of {model} failed. {worker.last_error}".rstrip(), _RED)

    def _open_model_manager(self):
        ModelManagerDialog(url=self._url(), parent=self).exec()
        download = running_job(ModelPullWorker)
        if download is not None and self._download is None:
            self._show_download(download)
        self._look()

    def _values(self) -> dict:
        return {
            'temperature': self.spn_temp.value() / 10,
            'num_predict': self.spn_tokens.value(),
            'batch_size': self.spn_batch.value(),
            'think': self.chk_think.isChecked(),
            'vision_enabled': self.chk_vision.isChecked(),
            'vision_max_file_mb': self.spn_vision_mb.value(),
            'vision_max_pixels': self.spn_vision_px.value(),
            'vision_batch_size': self.spn_vision_batch.value(),
            'content_extraction': self.chk_content.isChecked(),
            'content_max_chars': self.spn_content_chars.value(),
        }

    def _save(self):
        self.settings.update(_changed(self._values(), self._shown), url=self._url(), model=self._model())
        save_ollama_settings(self.settings)
        self.accept()


class PhotoSettingsDialog(QDialog):
    """Dialog for configuring photo library organization features."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Photo Organization Settings")
        self.resize(560, 640)
        self.setStyleSheet(get_active_stylesheet())
        self.settings = load_photo_settings()
        self._build_ui()
        self._shown = self._values()

    def _build_ui(self):
        _t = get_active_theme()
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(18, 18, 18, 18)
        root.addWidget(build_dialog_header(
            _t, "Photos", "Photo Organization Settings",
            "How photos are grouped, and what UniFile looks up about each one."))
        layout = QVBoxLayout()
        layout.setSpacing(12)
        layout.setContentsMargins(0, 0, 6, 0)
        root.addWidget(scrolling(layout), 1)

        # ── Master enable ────────────────────────────────────────────────────
        self.chk_enabled = QCheckBox("Enable photo organization workflow")
        self.chk_enabled.setChecked(self.settings['enabled'])
        self.chk_enabled.setStyleSheet(f"QCheckBox {{ color: {_t['green']}; font-size: 13px; font-weight: bold; }}")
        self.chk_enabled.toggled.connect(self._on_toggle)
        layout.addWidget(self.chk_enabled)

        sep1 = QFrame(); sep1.setFrameShape(QFrame.Shape.HLine)
        sep1.setStyleSheet(f"QFrame{{background-color:{_t['border']};max-height:1px;border:none;}}"); layout.addWidget(sep1)

        # ── Folder structure preset ──────────────────────────────────────────
        row_preset = QHBoxLayout()
        row_preset.addWidget(QLabel("Folder Structure"))
        self.cmb_preset = QComboBox()
        self._preset_keys = list(_PHOTO_FOLDER_PRESETS.keys())
        for key in self._preset_keys:
            self.cmb_preset.addItem(_PHOTO_FOLDER_PRESETS[key]['label'])
        current_idx = self._preset_keys.index(self.settings.get('folder_preset', 'year_month'))
        self.cmb_preset.setCurrentIndex(current_idx)
        self.cmb_preset.currentIndexChanged.connect(self._on_preset_changed)
        row_preset.addWidget(self.cmb_preset, 1)
        layout.addLayout(row_preset)

        self.lbl_preview = QLabel()
        self.lbl_preview.setStyleSheet(
            f"color: {_t['sidebar_btn_active_fg']}; font-size: 11px; padding: 8px 10px; "
            f"background: {_t['bg_alt']}; border: 1px solid {_t['border']}; border-radius: 10px;"
        )
        layout.addWidget(self.lbl_preview)
        self._update_preview()

        sep2 = QFrame(); sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"QFrame{{background-color:{_t['border']};max-height:1px;border:none;}}"); layout.addWidget(sep2)

        # ── Feature toggles ──────────────────────────────────────────────────
        lbl_feat = QLabel("Features")
        lbl_feat.setStyleSheet(f"color: {_t['sidebar_profile_fg']}; font-size: 12px; font-weight: bold;")
        layout.addWidget(lbl_feat)

        self.chk_geocoding = QCheckBox("Reverse geocoding (GPS to city and country)")
        self.chk_geocoding.setChecked(self.settings['geocoding_enabled'])
        if not HAS_REVERSE_GEOCODER:
            self.chk_geocoding.setToolTip("reverse_geocoder package not installed")
            self.chk_geocoding.setEnabled(False)
            self.chk_geocoding.setChecked(False)
        layout.addWidget(self.chk_geocoding)

        self.chk_blur = QCheckBox("Blur detection (OpenCV quality scoring)")
        self.chk_blur.setChecked(self.settings['blur_detection_enabled'])
        if not HAS_CV2:
            self.chk_blur.setToolTip("opencv-python-headless package not installed")
            self.chk_blur.setEnabled(False)
            self.chk_blur.setChecked(False)
        layout.addWidget(self.chk_blur)

        row_thresh = QHBoxLayout()
        row_thresh.addSpacing(24)
        row_thresh.addWidget(QLabel("Blur threshold:"))
        self.spn_blur = QSpinBox()
        self.spn_blur.setRange(10, 1000)
        self.spn_blur.setValue(int(self.settings.get('blur_threshold', 100)))
        self.spn_blur.setToolTip("Laplacian variance below this value = blurry (default 100)")
        row_thresh.addWidget(self.spn_blur)
        row_thresh.addStretch()
        layout.addLayout(row_thresh)

        self.chk_scene = QCheckBox("Scene tagging (portrait, landscape, food, and more)")
        self.chk_scene.setChecked(self.settings['scene_tagging_enabled'])
        layout.addWidget(self.chk_scene)

        self.chk_face = QCheckBox("Face recognition (detect and organize by person)")
        self.chk_face.setChecked(self.settings.get('face_recognition_enabled', False))
        if not HAS_FACE_RECOGNITION:
            self.chk_face.setToolTip("Needs OpenCV and Pillow: pip install opencv-python-headless Pillow")
            self.chk_face.setEnabled(False)
            self.chk_face.setChecked(False)
        elif not sface_file():
            self.chk_face.setText("Face recognition (the first scan downloads an 11 MB model from OpenCV)")
            self.chk_face.setToolTip("Photos are only looked at on this computer. The model is downloaded once from "
                                     "OpenCV's GitHub page and nothing is sent.")
        layout.addWidget(self.chk_face)

        row_face = QHBoxLayout()
        row_face.addSpacing(24)
        self.btn_face_mgr = QPushButton("Open Face Library")
        self.btn_face_mgr.setProperty("class", "toolbar")
        self.btn_face_mgr.setEnabled(HAS_FACE_RECOGNITION)
        if not HAS_FACE_RECOGNITION:
            self.btn_face_mgr.setToolTip("Needs OpenCV and Pillow")
        self.btn_face_mgr.clicked.connect(self._open_face_manager)
        row_face.addWidget(self.btn_face_mgr)
        row_face.addStretch()
        layout.addLayout(row_face)

        self.chk_enhanced = QCheckBox("Enhanced AI descriptions (richer vision prompts)")
        self.chk_enhanced.setChecked(self.settings['enhanced_descriptions'])
        layout.addWidget(self.chk_enhanced)

        layout.addStretch()

        # ── Status bar ───────────────────────────────────────────────────────
        deps = []
        if HAS_REVERSE_GEOCODER:
            deps.append("reverse_geocoder")
        if HAS_CV2:
            deps.append("OpenCV")
        dep_text = f"Available: {', '.join(deps)}" if deps else "No optional photo packages installed"
        lbl_deps = QLabel(dep_text)
        lbl_deps.setStyleSheet(f"color: {_t['disabled']}; font-size: 10px;")
        layout.addWidget(lbl_deps)

        # ── Buttons ──────────────────────────────────────────────────────────
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btn_box.button(QDialogButtonBox.StandardButton.Ok).setText("Save Photo Settings")
        btn_box.button(QDialogButtonBox.StandardButton.Ok).setProperty("class", "primary")
        btn_box.accepted.connect(self._save_and_close)
        btn_box.rejected.connect(self.reject)
        root.addWidget(btn_box)
        self.cmb_preset.setAccessibleName("Folder Structure")
        self.spn_blur.setAccessibleName("Blur threshold")
        ensure_accessible_metadata(self, "Photo settings")

        self._on_toggle(self.chk_enabled.isChecked())

        # Tab order: master toggle drives everything; pin the sequence
        # explicitly so it survives layout refactors.
        self.setTabOrder(self.chk_enabled, self.cmb_preset)
        self.setTabOrder(self.cmb_preset, self.chk_geocoding)
        self.setTabOrder(self.chk_geocoding, self.chk_blur)
        self.setTabOrder(self.chk_blur, self.spn_blur)
        self.setTabOrder(self.spn_blur, self.chk_scene)
        self.setTabOrder(self.chk_scene, self.chk_face)
        self.setTabOrder(self.chk_face, self.btn_face_mgr)
        self.setTabOrder(self.btn_face_mgr, self.chk_enhanced)
        self.setTabOrder(self.chk_enhanced, btn_box)
        self.chk_enabled.setFocus()

    def _on_toggle(self, checked):
        for w in (self.cmb_preset, self.chk_geocoding, self.chk_blur,
                  self.spn_blur, self.chk_scene, self.chk_face,
                  self.btn_face_mgr, self.chk_enhanced):
            w.setEnabled(checked)
        if not HAS_REVERSE_GEOCODER:
            self.chk_geocoding.setEnabled(False)
        if not HAS_CV2:
            self.chk_blur.setEnabled(False)
            self.spn_blur.setEnabled(False)
        if not HAS_FACE_RECOGNITION:
            self.chk_face.setEnabled(False)
            self.btn_face_mgr.setEnabled(False)

    def _on_preset_changed(self, idx):
        self._update_preview()

    def _update_preview(self):
        key = self._preset_keys[self.cmb_preset.currentIndex()]
        tmpl = _PHOTO_FOLDER_PRESETS[key]['template']
        if tmpl:
            example = tmpl.replace('{year}', '2024').replace('{month_name}', 'January')
            example = example.replace('{day}', '15').replace('{city}', 'Denver')
            example = example.replace('{scene}', 'landscape')
            example = example.replace('{person}', 'Mom')
            self.lbl_preview.setText(f"Example output: Photos/ -> {example}photo.jpg")
        else:
            self.lbl_preview.setText("Example output: Photos/ -> photo.jpg")

    def _values(self) -> dict:
        return {
            'enabled': self.chk_enabled.isChecked(),
            'folder_preset': self._preset_keys[self.cmb_preset.currentIndex()],
            'geocoding_enabled': self.chk_geocoding.isChecked(),
            'blur_detection_enabled': self.chk_blur.isChecked(),
            'blur_threshold': float(self.spn_blur.value()),
            'scene_tagging_enabled': self.chk_scene.isChecked(),
            'face_recognition_enabled': self.chk_face.isChecked(),
            'enhanced_descriptions': self.chk_enhanced.isChecked(),
        }

    def _save_and_close(self):
        self.settings.update(_changed(self._values(), self._shown))
        save_photo_settings(self.settings)
        self.accept()

    def _open_face_manager(self):
        dlg = FaceManagerDialog(self)
        dlg.exec()


class FaceManagerDialog(QDialog):
    """Dialog to view, rename, and delete known face clusters."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Face Manager")
        self.setObjectName("face_mgr")
        self.setMinimumSize(440, 400)
        _t = get_active_theme()
        self.setStyleSheet(f"""
            #face_mgr {{ background: {_t['bg_alt']}; }}
            #face_mgr QLabel {{ color: {_t['fg_bright']}; }}
            #face_mgr QListWidget {{ background: {_t['input_bg']}; color: {_t['fg_bright']}; border: 1px solid {_t['border']};
                                     border-radius: 6px; font-size: 12px; }}
            #face_mgr QListWidget::item {{ padding: 6px; border-bottom: 1px solid {_t['border']}; }}
            #face_mgr QListWidget::item:selected {{ background: {_t['selection']}; }}
            #face_mgr QPushButton {{ background: {_t['btn_bg']}; color: {_t['fg_bright']}; border: 1px solid {_t['border']};
                                     border-radius: 4px; padding: 6px 14px; }}
            #face_mgr QPushButton:hover {{ background: {_t['btn_hover']}; }}
            #face_mgr QPushButton[class="primary"] {{ background: {_t['accent']}; color: #ffffff; border-color: {_t['accent']}; }}
            #face_mgr QPushButton[class="primary"]:hover {{ background: {_t['accent_hover']}; }}
            #face_mgr QPushButton[class="danger"] {{ background: #3a1f25; color: #ffb4c0; border-color: #6e3241; }}
            #face_mgr QPushButton[class="danger"]:hover {{ background: #4a2730; color: #ffd5db; }}
            #face_mgr QPushButton:disabled {{ color: {_t['disabled']}; }}
            #face_mgr QSlider::groove:horizontal {{ background: {_t['btn_bg']}; height: 6px; border-radius: 3px; }}
            #face_mgr QSlider::handle:horizontal {{ background: {_t['sidebar_btn_active_fg']}; width: 14px; margin: -4px 0;
                                                     border-radius: 7px; }}
        """)
        self._face_db = FaceDB() if HAS_FACE_RECOGNITION else None
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 16)

        layout.addWidget(build_dialog_header(
            _t,
            "People",
            "Face Library",
            "Review known face clusters, rename people, and adjust the matching tolerance used during recognition."
        ))

        if not HAS_FACE_RECOGNITION:
            warn = QLabel("People can't be shown because OpenCV or Pillow isn't installed.\n"
                          "Install with: pip install opencv-python-headless Pillow")
            warn.setStyleSheet("color: #f38ba8; font-size: 11px; padding: 8px;")  # semantic: error
            warn.setWordWrap(True)
            layout.addWidget(warn)

        self.lbl_face_summary = QLabel("")
        self.lbl_face_summary.setWordWrap(True)
        self.lbl_face_summary.setStyleSheet(f"color: {_t['muted']}; font-size: 11px; padding: 0 2px;")
        layout.addWidget(self.lbl_face_summary)

        # ── Tolerance slider ────────────────────────────────────────────────
        row_tol = QHBoxLayout()
        row_tol.addWidget(QLabel("Match Tolerance"))
        self.sld_tolerance = QSlider(Qt.Orientation.Horizontal)
        self.sld_tolerance.setRange(30, 90)
        self.sld_tolerance.setAccessibleName("Match tolerance")
        self.sld_tolerance.setAccessibleDescription("Lower is stricter, higher is more lenient")
        tol_val = round((self._face_db.tolerance if self._face_db else 0.55) * 100)
        self.sld_tolerance.setValue(tol_val)
        self.sld_tolerance.valueChanged.connect(self._on_tolerance_changed)
        row_tol.addWidget(self.sld_tolerance, 1)
        self.lbl_tol = QLabel(f"{tol_val / 100:.2f}")
        self.lbl_tol.setFixedWidth(40)
        row_tol.addWidget(self.lbl_tol)
        layout.addLayout(row_tol)

        tol_hint = QLabel("Lower = stricter matching, higher = more lenient")
        tol_hint.setStyleSheet(f"color: {_t['disabled']}; font-size: 10px; margin-left: 4px;")
        layout.addWidget(tol_hint)

        # ── Face list ───────────────────────────────────────────────────────
        self.lst_faces = QListWidget()
        self.lst_faces.setIconSize(QSize(64, 64))
        self.lst_faces.setAccessibleName("Saved people")
        self.lst_faces.setAccessibleDescription("Pick someone to rename or delete")
        self.lst_faces.itemSelectionChanged.connect(self._update_actions)
        layout.addWidget(self.lst_faces, 1)

        # ── Buttons ─────────────────────────────────────────────────────────
        row_btns = QHBoxLayout()
        self.btn_rename = QPushButton("Rename Person")
        self.btn_rename.clicked.connect(self._rename_face)
        row_btns.addWidget(self.btn_rename)
        self.btn_delete = QPushButton("Delete Face")
        self.btn_delete.setProperty("class", "danger")
        self.btn_delete.clicked.connect(self._delete_face)
        row_btns.addWidget(self.btn_delete)
        row_btns.addStretch()
        btn_close = QPushButton("Save and Close")
        btn_close.setProperty("class", "primary")
        btn_close.clicked.connect(self._close_and_save)
        row_btns.addWidget(btn_close)
        layout.addLayout(row_btns)
        self._refresh_list()
        ensure_accessible_metadata(self, "Face Library")

    def _refresh_list(self):
        self.lst_faces.clear()
        if not self._face_db:
            self.lbl_face_summary.setText("Face identity management is unavailable until the required library is installed.")
            self._update_actions()
            return
        for face in self._face_db.get_all_summaries():
            text = f"{face['label']}  ({face['sample_count']} samples)"
            if face['relearn']:
                text += "\nLearned again in the next photo scan"
            elif not face['matchable']:
                text += "\nCan't be recognized: no face found in the saved picture"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, face['id'])
            if face.get('thumbnail'):
                try:
                    thumb_data = base64.b64decode(face['thumbnail'])
                    pixmap = QPixmap()
                    pixmap.loadFromData(thumb_data)
                    item.setIcon(QIcon(pixmap))
                except Exception:
                    pass
            self.lst_faces.addItem(item)
        count = self.lst_faces.count()
        self.lbl_face_summary.setText(
            f"{count} saved face cluster{'s' if count != 1 else ''} in the library."
            if count else
            "No saved face clusters yet."
        )
        if any(not face['matchable'] and not face['relearn'] for face in self._face_db.get_all_summaries()):
            self.lbl_face_summary.setText(
                self.lbl_face_summary.text() + " Someone who can't be recognized shows up in the next scan as a new "
                "person. Give that new person the same name and the two become one."
            )
        self._update_actions()

    def _on_tolerance_changed(self, val):
        self.lbl_tol.setText(f"{val / 100:.2f}")
        if self._face_db:
            self._face_db.set_tolerance(val / 100)

    def _update_actions(self):
        has_selection = self.lst_faces.currentItem() is not None and self._face_db is not None
        self.btn_rename.setEnabled(has_selection)
        self.btn_delete.setEnabled(has_selection)

    def _rename_face(self):
        item = self.lst_faces.currentItem()
        if not item or not self._face_db:
            return
        face_id = item.data(Qt.ItemDataRole.UserRole)
        current_label = item.text().split('  (')[0]
        new_label, ok = QInputDialog.getText(self, "Rename Face", "New name:", text=current_label)
        if ok and new_label.strip():
            self._face_db.rename(face_id, new_label.strip())
            self._refresh_list()

    def _delete_face(self):
        item = self.lst_faces.currentItem()
        if not item or not self._face_db:
            return
        face_id = item.data(Qt.ItemDataRole.UserRole)
        self._face_db.delete(face_id)
        self._refresh_list()

    def _close_and_save(self):
        if self._face_db:
            self._face_db.save()
        self.accept()


class ModelManagerDialog(QDialog):
    """Full-featured Ollama model manager with tree view, download, and delete."""

    def __init__(self, url: str = None, parent=None):
        super().__init__(parent)
        self.url = url or load_ollama_settings()['url']
        self.setWindowTitle("Ollama Model Manager")
        self.resize(720, 600)
        self.setStyleSheet(get_active_stylesheet())
        self._installed = {}  # name -> model_obj
        self._pull_worker = None
        self._delete_worker = None
        self._list_worker = None
        self._build_ui()
        self._load_models()
        ensure_accessible_metadata(self, "Model manager")
        download = running_job(ModelPullWorker)
        if download is not None:
            self._show_download(download)

    def _build_ui(self):
        _t = get_active_theme()
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(18, 18, 18, 18)

        # ── Header ────────────────────────────────────────────────────────────
        layout.addWidget(build_dialog_header(
            _t,
            "Models",
            "Ollama Model Manager",
            "Review installed models, compare catalog coverage, and download or remove local models without leaving UniFile."
        ))

        hdr = QHBoxLayout()
        hdr.addStretch()
        self.lbl_server = QLabel("Checking server...")
        self.lbl_server.setStyleSheet("color: #f59e0b; font-size: 11px;")  # semantic: warning amber
        hdr.addWidget(self.lbl_server)
        layout.addLayout(hdr)

        # ── Summary ───────────────────────────────────────────────────────────
        self.lbl_summary = QLabel("")
        self.lbl_summary.setStyleSheet(f"color: {_t['muted']}; font-size: 12px; padding: 2px 0;")
        layout.addWidget(self.lbl_summary)

        # ── Search ────────────────────────────────────────────────────────────
        self.txt_filter = QLineEdit()
        self.txt_filter.setPlaceholderText("Search the catalog or your installed models")
        self.txt_filter.setClearButtonEnabled(True)
        self.txt_filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.txt_filter)

        # ── Tree Widget ───────────────────────────────────────────────────────
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Model", "Size", "Status", ""])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setAnimated(True)
        self.tree.setStyleSheet(
            f"QTreeWidget {{ background: {_t['input_bg']}; border: 1px solid {_t['border']}; border-radius: 4px; }}"
            f"QTreeWidget::item {{ padding: 4px 6px; color: {_t['fg']}; }}"
            f"QTreeWidget::item:alternate {{ background: {_t['bg_alt']}; }}"
            f"QTreeWidget::item:selected {{ background: {_t['selection']}; color: {_t['fg_bright']}; }}"
            f"QHeaderView::section {{ background: {_t['header_bg']}; color: {_t['muted']}; border: 1px solid {_t['border']};"
            f"  padding: 4px 8px; font-weight: bold; }}"
        )
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.tree, 1)

        # ── Progress Panel (hidden) ───────────────────────────────────────────
        self.progress_frame = QFrame()
        self.progress_frame.setStyleSheet(
            f".QFrame {{ background: {_t['header_bg']}; border: 1px solid {_t['border']}; border-radius: 6px; padding: 8px; }}"
        )
        self.progress_frame.setVisible(False)
        pf_lay = QVBoxLayout(self.progress_frame)
        pf_lay.setContentsMargins(10, 6, 10, 6)

        pf_top = QHBoxLayout()
        self.lbl_pull_name = QLabel("")
        self.lbl_pull_name.setStyleSheet(f"color: {_t['fg_bright']}; font-weight: bold;")
        pf_top.addWidget(self.lbl_pull_name)
        pf_top.addStretch()
        self.lbl_pull_bytes = QLabel("")
        self.lbl_pull_bytes.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        pf_top.addWidget(self.lbl_pull_bytes)
        self.btn_stop = QPushButton("Stop download")
        self.btn_stop.setProperty("class", "toolbar")
        self.btn_stop.setToolTip("What's already downloaded is kept, so you can go on later.")
        self.btn_stop.clicked.connect(self._stop_download)
        pf_top.addWidget(self.btn_stop)
        pf_lay.addLayout(pf_top)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {_t['input_bg']}; border: 1px solid {_t['border']}; border-radius: 4px;"
            f"  height: 18px; text-align: center; color: {_t['fg']}; }}"
            f"QProgressBar::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
            f"  stop:0 {_t['accent']}; stop:1 {_t['sidebar_profile_fg']}); border-radius: 3px; }}"
        )
        pf_lay.addWidget(self.progress_bar)

        self.lbl_pull_status = QLabel("")
        self.lbl_pull_status.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        pf_lay.addWidget(self.lbl_pull_status)

        layout.addWidget(self.progress_frame)

        # ── Bottom Buttons ────────────────────────────────────────────────────
        row_btns = QHBoxLayout()
        btn_refresh = QPushButton("Refresh Model List")
        btn_refresh.setProperty("class", "toolbar")
        btn_refresh.clicked.connect(self._load_models)
        row_btns.addWidget(btn_refresh)
        row_btns.addStretch()
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        row_btns.addWidget(btn_close)
        layout.addLayout(row_btns)

    # ── Data Loading ──────────────────────────────────────────────────────────
    def _load_models(self):
        self.lbl_summary.setText("Loading installed models and catalog status...")
        self.lbl_server.setText("Checking connection...")
        self.lbl_server.setStyleSheet("color: #f59e0b; font-size: 11px;")  # semantic: warning amber
        if self._list_worker is not None:
            try: self._list_worker.finished.disconnect()
            except (TypeError, RuntimeError): pass
        self._list_worker = ModelListWorker(self.url)
        self._list_worker.finished.connect(self._on_models_loaded)
        start_job(self._list_worker)

    def _on_models_loaded(self, models: list):
        self._installed = {m['name']: m for m in models}

        if self._list_worker.online:
            self.lbl_server.setText("Connected")
            self.lbl_server.setStyleSheet(f"color: {get_active_theme()['green']}; font-size: 11px;")
        else:
            self.lbl_server.setText("Not connected")
            self.lbl_server.setStyleSheet("color: #ef4444; font-size: 11px;")

        total_bytes = sum(m.get('size', 0) for m in models)
        self.lbl_summary.setText(
            f"{len(models)} installed model{'s' if len(models) != 1 else ''} using {format_size(total_bytes)} on disk."
        )
        self._populate_tree()

    # ── Tree Population ───────────────────────────────────────────────────────
    def _populate_tree(self):
        self.tree.clear()

        # Collect catalog groups
        groups = {}
        for entry in _MODEL_CATALOG:
            g = entry['group']
            if g not in groups:
                groups[g] = []
            groups[g].append(entry)

        # Track which installed models are in the catalog
        catalog_names = {e['name'] for e in _MODEL_CATALOG}
        non_catalog_installed = [n for n in self._installed if n not in catalog_names]

        for group_name, entries in groups.items():
            installed_in_group = sum(1 for e in entries if e['name'] in self._installed)
            group_item = QTreeWidgetItem(self.tree)
            count_txt = f"  ({installed_in_group}/{len(entries)} installed)" if installed_in_group else ""
            group_item.setText(0, f"{group_name}{count_txt}")
            group_item.setFirstColumnSpanned(True)
            f = group_item.font(0)
            f.setBold(True)
            group_item.setFont(0, f)
            is_vision = entries[0].get('vision', False)
            group_item.setForeground(0, QColor("#22d3ee" if is_vision else "#7c9fc4"))
            group_item.setFlags(Qt.ItemFlag.ItemIsEnabled)

            for entry in entries:
                name = entry['name']
                installed = name in self._installed
                child = QTreeWidgetItem(group_item)
                child.setText(0, name)
                child.setData(0, Qt.ItemDataRole.UserRole, name)
                child.setToolTip(0, plain(entry['description']))

                if installed:
                    m = self._installed[name]
                    child.setText(1, format_size(m.get('size', 0)))
                    child.setText(2, "Installed")
                    child.setForeground(0, QColor("#cdd6f4"))
                    child.setForeground(2, QColor("#4ade80"))
                    self._add_action_button(child, "Delete", name)
                else:
                    label = entry.get('label', '')
                    # Extract size hint from label like "~6.6 GB"
                    import re
                    size_match = re.search(r'~[\d.]+ [GMKT]B', label)
                    child.setText(1, size_match.group(0) if size_match else "")
                    child.setText(2, "Not installed")
                    child.setForeground(0, QColor("#666"))
                    child.setForeground(2, QColor("#666"))
                    self._add_action_button(child, "Download", name)

                if entry.get('vision'):
                    child.setForeground(0, QColor("#22d3ee") if installed else QColor("#1a8a9e"))

            if installed_in_group > 0:
                group_item.setExpanded(True)

        # Non-catalog installed models
        if non_catalog_installed:
            other_item = QTreeWidgetItem(self.tree)
            other_item.setText(0, f"Other Installed  ({len(non_catalog_installed)})")
            other_item.setFirstColumnSpanned(True)
            f = other_item.font(0)
            f.setBold(True)
            other_item.setFont(0, f)
            other_item.setForeground(0, QColor("#7c9fc4"))
            other_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            other_item.setExpanded(True)

            for name in sorted(non_catalog_installed):
                m = self._installed[name]
                child = QTreeWidgetItem(other_item)
                child.setText(0, name)
                child.setData(0, Qt.ItemDataRole.UserRole, name)
                child.setText(1, format_size(m.get('size', 0)))
                child.setText(2, "Installed")
                child.setForeground(0, QColor("#cdd6f4"))
                child.setForeground(2, QColor("#4ade80"))
                self._add_action_button(child, "Delete", name)

        self._apply_filter(self.txt_filter.text())

    def _add_action_button(self, item: QTreeWidgetItem, action: str, model: str):
        btn = QPushButton(action)
        btn.setAccessibleName(f"{action} {model}")
        btn.setAccessibleDescription(f"{action} {model} on the Ollama server")
        btn.setProperty("model", model)
        if action == "Download":
            btn.setProperty("class", "success")
            btn.clicked.connect(lambda checked, m=model: self._start_download(m))
        else:
            btn.setProperty("class", "danger")
            btn.clicked.connect(lambda checked, m=model: self._start_delete(m))
        self.tree.setItemWidget(item, 3, btn)

    # ── Filter ────────────────────────────────────────────────────────────────
    def _apply_filter(self, text: str):
        text = text.strip().lower()
        root = self.tree.invisibleRootItem()
        for gi in range(root.childCount()):
            group = root.child(gi)
            any_visible = False
            for ci in range(group.childCount()):
                child = group.child(ci)
                model_name = (child.data(0, Qt.ItemDataRole.UserRole) or '').lower()
                match = not text or text in model_name
                child.setHidden(not match)
                if match:
                    any_visible = True
            group.setHidden(not any_visible)

    # ── Download ──────────────────────────────────────────────────────────────
    def _start_download(self, model: str):
        if running_job(ModelPullWorker) is None:
            worker = ModelPullWorker(model, self.url)
            self._show_download(worker)
            start_job(worker)

    def _show_download(self, worker: ModelPullWorker):
        """Follow a download, also one that was started before this window opened."""
        self._pull_worker = worker
        self._set_all_buttons_enabled(False)
        self.progress_frame.setVisible(True)
        self.progress_bar.setValue(0)
        self.lbl_pull_name.setText(f"Downloading: {worker.model}")
        self.lbl_pull_bytes.setText("")
        self.lbl_pull_status.setText("It goes on if you close this window.")
        self.btn_stop.setEnabled(True)
        worker.progress.connect(self._on_pull_progress)
        worker.log.connect(self._on_pull_log)
        worker.finished.connect(self._on_pull_finished)

    def _stop_download(self):
        self.btn_stop.setEnabled(False)
        self.lbl_pull_status.setText("Stopping...")
        self._pull_worker.cancel()

    def _on_pull_progress(self, completed: int, total: int, status: str):
        if total > 0:
            pct = int(completed * 100 / total)
            self.progress_bar.setValue(pct)
            self.lbl_pull_bytes.setText(f"{format_size(completed)} / {format_size(total)}")
        self.lbl_pull_status.setText(status)

    def _on_pull_log(self, msg: str):
        self.lbl_pull_status.setText(msg)

    def _on_pull_finished(self, success: bool, model: str):
        self.btn_stop.setEnabled(False)
        if success:
            self.lbl_pull_status.setText(f"{model} is ready.")
            self.lbl_pull_status.setStyleSheet(f"color: {get_active_theme()['green']}; font-size: 11px;")
            self.progress_bar.setValue(100)
        elif self._pull_worker.cancelled:
            self.lbl_pull_status.setText(f"The download of {model} was stopped. What's there so far is kept.")
        else:
            self.lbl_pull_status.setText(f"The download of {model} failed. {self._pull_worker.last_error}".rstrip())
            self.lbl_pull_status.setStyleSheet("color: #ef4444; font-size: 11px;")
        self._set_all_buttons_enabled(True)
        self._load_models()

    # ── Delete ────────────────────────────────────────────────────────────────
    def _start_delete(self, model: str):
        if self._delete_worker and self._delete_worker.isRunning():
            return
        self._set_all_buttons_enabled(False)
        self.lbl_summary.setText(f"Deleting {model}...")
        self._delete_worker = ModelDeleteWorker(model, self.url)
        self._delete_worker.finished.connect(self._on_delete_finished)
        start_job(self._delete_worker)

    def _on_delete_finished(self, success: bool, model: str):
        self._set_all_buttons_enabled(True)
        if success:
            self.lbl_summary.setText(f"{model} deleted.")
        else:
            self.lbl_summary.setText(f"Failed to delete {model}")
        self._load_models()

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _set_all_buttons_enabled(self, enabled: bool):
        root = self.tree.invisibleRootItem()
        for gi in range(root.childCount()):
            group = root.child(gi)
            for ci in range(group.childCount()):
                child = group.child(ci)
                w = self.tree.itemWidget(child, 3)
                if w:
                    w.setEnabled(enabled)
