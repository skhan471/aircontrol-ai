"""PySide6 Settings Modal for AirControl AI (Milestone 7 Step 7.1).

Provides validated desktop configuration for:
1. Camera & DirectShow Exposure override (Auto vs. Manual -13..0 EV),
2. Control Preset & Reachability Calibration JSON with live validation status,
3. Opt-in Intent Engine mode (`rule`, `shadow`, `learned_canary`) with explicit canary
   warning badge, live Candidate 3 SHA-256 verification, and `--require-ac-perf` toggle,
4. Reset to Safe Defaults, Cancel, and Save & Apply actions.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from aircontrol.core.config import PresetName
from aircontrol.core.settings_store import (
    ExposureMode,
    IntentModeType,
    PRIMARY_UI_PRESETS,
    UserSettings,
    validate_calibration_file,
    verify_model_integrity,
)
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256

COMMON_RESOLUTIONS: Tuple[Tuple[int, int], ...] = (
    (640, 480),
    (800, 600),
    (1280, 720),
    (1920, 1080),
)

PRESET_LABELS = {
    "m2_default": "m2_default — Basic Air-Mouse (Raw + Latch)",
    "m3_pinch_aware": "m3_pinch_aware — Frozen M3 One Euro + Pinch Latch (Benchmark Baseline)",
    "m4_calibrated": "m4_calibrated — M4 Precision + Depth-Consistent Pinch (Default)",
    "m4_full": "m4_full — M4 Full (Rule Intent + Dwell + Pinch)",
}

INTENT_MODE_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("rule", "Rule Baseline (Default / Safe Rollback)"),
    ("shadow", "Shadow Mode (Observation Only — 0% Dispatch Authority)"),
    ("learned_canary", "Learned Canary (Opt-In Safety-Veto + Active-Closing)"),
)


class SettingsDialog(QDialog):
    """Modal PySide6 dialog for viewing and editing persisted UserSettings."""

    def __init__(
        self,
        initial_settings: Optional[UserSettings] = None,
        available_cameras: Optional[List[int]] = None,
        expected_model_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("AirControl AI — Settings")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._available_cameras: List[int] = list(available_cameras) if available_cameras is not None else [0]
        self._expected_model_sha256 = expected_model_sha256
        self._result_settings: Optional[UserSettings] = None

        self._apply_theme()
        self._build_ui()
        self.load_settings(initial_settings or UserSettings())

    @property
    def result_settings(self) -> Optional[UserSettings]:
        """Validated UserSettings captured when user clicks Save & Apply."""
        return self._result_settings

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            """
            QDialog {
                background-color: #121216;
                color: #e4e4ec;
                font-family: 'Segoe UI', -apple-system, sans-serif;
            }
            QGroupBox {
                background-color: #19191f;
                border: 1px solid #2e2e38;
                border-radius: 6px;
                margin-top: 12px;
                padding: 12px 10px 10px 10px;
                font-weight: bold;
                color: #c8c8d6;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 6px;
                color: #90caf9;
            }
            QComboBox, QLineEdit, QSpinBox {
                background-color: #202028;
                border: 1px solid #383846;
                border-radius: 4px;
                padding: 4px 8px;
                color: #ffffff;
            }
            QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {
                color: #777788;
                background-color: #16161c;
            }
            QPushButton {
                background-color: #252530;
                border: 1px solid #3c3c4c;
                border-radius: 4px;
                padding: 6px 14px;
                color: #ffffff;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: #323242;
            }
            QCheckBox {
                color: #e0e0ea;
                spacing: 8px;
            }
            """
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # --- Section 1: Camera & Exposure ---
        cam_group = QGroupBox("Camera & DirectShow Exposure")
        cam_form = QFormLayout(cam_group)
        cam_form.setSpacing(8)

        self.cam_combo = QComboBox()
        cam_form.addRow("Camera Device:", self.cam_combo)

        self.res_combo = QComboBox()
        for w, h in COMMON_RESOLUTIONS:
            self.res_combo.addItem(f"{w} x {h}", (w, h))
        cam_form.addRow("Resolution:", self.res_combo)

        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(10, 120)
        self.fps_spin.setSuffix(" FPS")
        cam_form.addRow("Target FPS:", self.fps_spin)

        self.exposure_mode_combo = QComboBox()
        self.exposure_mode_combo.addItem("Auto (DirectShow Default)", "auto")
        self.exposure_mode_combo.addItem("Manual (Lock Exposure / Prevent 15 FPS Drop)", "manual")
        self.exposure_mode_combo.currentIndexChanged.connect(self._on_exposure_mode_changed)
        cam_form.addRow("Exposure Mode:", self.exposure_mode_combo)

        exp_row = QHBoxLayout()
        self.exposure_slider = QSlider(Qt.Orientation.Horizontal)
        self.exposure_slider.setRange(-13, 0)
        self.exposure_slider.setTickInterval(1)
        self.exposure_slider.setTickPosition(QSlider.TickPosition.TicksBelow)

        self.exposure_spin = QSpinBox()
        self.exposure_spin.setRange(-13, 0)
        self.exposure_spin.setSuffix(" EV")
        self.exposure_spin.setFixedWidth(78)

        self.exposure_slider.valueChanged.connect(self.exposure_spin.setValue)
        self.exposure_spin.valueChanged.connect(self.exposure_slider.setValue)

        exp_row.addWidget(self.exposure_slider, stretch=1)
        exp_row.addWidget(self.exposure_spin)
        cam_form.addRow("Manual Exposure:", exp_row)

        self.exposure_hint_label = QLabel(
            "Tip: Indoor DirectShow auto-exposure can step capture to ~15 FPS; Manual -6 to -3 EV locks ~30 FPS."
        )
        self.exposure_hint_label.setWordWrap(True)
        self.exposure_hint_label.setStyleSheet("color: #9e9eb0; font-size: 11px; font-weight: normal;")
        cam_form.addRow("", self.exposure_hint_label)

        root.addWidget(cam_group)

        # --- Section 2: Control & Calibration ---
        ctrl_group = QGroupBox("Control Preset & Reachability Calibration")
        ctrl_form = QFormLayout(ctrl_group)
        ctrl_form.setSpacing(8)

        self.preset_combo = QComboBox()
        for preset in PRIMARY_UI_PRESETS:
            self.preset_combo.addItem(PRESET_LABELS.get(preset, preset), preset)
        ctrl_form.addRow("Active Preset:", self.preset_combo)

        calib_row = QHBoxLayout()
        self.calib_path_edit = QLineEdit()
        self.calib_path_edit.setPlaceholderText("None (using default screen mapping)")
        self.calib_path_edit.textChanged.connect(self._refresh_calibration_status)
        self.btn_browse_calib = QPushButton("Browse...")
        self.btn_browse_calib.clicked.connect(self._on_browse_calibration)
        self.btn_clear_calib = QPushButton("Clear")
        self.btn_clear_calib.clicked.connect(lambda: self.calib_path_edit.setText(""))
        calib_row.addWidget(self.calib_path_edit, stretch=1)
        calib_row.addWidget(self.btn_browse_calib)
        calib_row.addWidget(self.btn_clear_calib)
        ctrl_form.addRow("Calibration JSON:", calib_row)

        self.calib_status_label = QLabel("")
        self.calib_status_label.setWordWrap(True)
        self.calib_status_label.setStyleSheet("font-size: 11px; font-weight: normal;")
        ctrl_form.addRow("Calibration Status:", self.calib_status_label)

        root.addWidget(ctrl_group)

        # --- Section 3: Intent Engine & Safety ---
        intent_group = QGroupBox("Intent Engine & Hardware Safety")
        intent_form = QFormLayout(intent_group)
        intent_form.setSpacing(8)

        self.intent_mode_combo = QComboBox()
        for mode_val, label in INTENT_MODE_OPTIONS:
            self.intent_mode_combo.addItem(label, mode_val)
        self.intent_mode_combo.currentIndexChanged.connect(self._refresh_intent_mode_badge)
        intent_form.addRow("Intent Mode:", self.intent_mode_combo)

        self.canary_warning_badge = QLabel("")
        self.canary_warning_badge.setWordWrap(True)
        intent_form.addRow("", self.canary_warning_badge)

        model_row = QHBoxLayout()
        self.model_path_edit = QLineEdit()
        self.model_path_edit.textChanged.connect(self._refresh_model_sha_status)
        self.btn_browse_model = QPushButton("Browse...")
        self.btn_browse_model.clicked.connect(self._on_browse_model)
        model_row.addWidget(self.model_path_edit, stretch=1)
        model_row.addWidget(self.btn_browse_model)
        intent_form.addRow("Intent Model JSON:", model_row)

        self.model_sha_label = QLabel("")
        self.model_sha_label.setWordWrap(True)
        self.model_sha_label.setStyleSheet("font-size: 11px; font-weight: normal;")
        intent_form.addRow("SHA-256 Integrity:", self.model_sha_label)

        self.require_ac_perf_checkbox = QCheckBox(
            "Enforce Windows AC Power & CPU Performance Preflight (--require-ac-perf)"
        )
        intent_form.addRow("", self.require_ac_perf_checkbox)

        boot_note = QLabel(
            "Safety Invariant: Applying settings always disarms OS control (DISABLED + release_all). "
            "AirControl AI always boots DISABLED regardless of saved preferences."
        )
        boot_note.setWordWrap(True)
        boot_note.setStyleSheet("color: #9e9eb0; font-size: 11px; font-weight: normal;")
        intent_form.addRow("", boot_note)

        root.addWidget(intent_group)

        # --- Section 4: Footer Actions ---
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_reset_defaults = QPushButton("Reset to Safe Defaults")
        self.btn_reset_defaults.setToolTip("Restore all fields to safe baseline defaults (rule mode, auto exposure)")
        self.btn_reset_defaults.clicked.connect(self.reset_to_safe_defaults)
        btn_row.addWidget(self.btn_reset_defaults)

        btn_row.addStretch()

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save_apply = QPushButton("Save & Apply")
        self.btn_save_apply.setStyleSheet(
            "background-color: #14532d; color: #86efac; border: 1px solid #22c55e; font-weight: bold;"
        )
        self.btn_save_apply.clicked.connect(self._on_save_and_apply)
        btn_row.addWidget(self.btn_save_apply)

        root.addLayout(btn_row)

    def _populate_camera_choices(self, selected_index: int) -> None:
        self.cam_combo.blockSignals(True)
        self.cam_combo.clear()
        seen = set()
        for idx in self._available_cameras:
            if idx >= 0 and idx not in seen:
                self.cam_combo.addItem(f"Camera Device {idx}", idx)
                seen.add(idx)
        if selected_index >= 0 and selected_index not in seen:
            self.cam_combo.addItem(f"Camera Device {selected_index} (Configured)", selected_index)
            seen.add(selected_index)
        self.cam_combo.addItem("Simulated Stream (Testing)", -1)
        pos = self.cam_combo.findData(selected_index)
        if pos >= 0:
            self.cam_combo.setCurrentIndex(pos)
        self.cam_combo.blockSignals(False)

    def load_settings(self, settings: UserSettings) -> None:
        """Populate all dialog widgets from a UserSettings instance."""
        self._populate_camera_choices(settings.camera_index)

        res_tuple = (settings.camera_width, settings.camera_height)
        res_idx = self.res_combo.findData(res_tuple)
        if res_idx < 0:
            self.res_combo.addItem(f"{settings.camera_width} x {settings.camera_height} (Custom)", res_tuple)
            res_idx = self.res_combo.findData(res_tuple)
        self.res_combo.setCurrentIndex(res_idx)

        self.fps_spin.setValue(int(settings.camera_fps))

        exp_idx = self.exposure_mode_combo.findData(settings.exposure_mode)
        if exp_idx >= 0:
            self.exposure_mode_combo.setCurrentIndex(exp_idx)
        self.exposure_spin.setValue(int(settings.manual_exposure))
        self.exposure_slider.setValue(int(settings.manual_exposure))
        self._on_exposure_mode_changed()

        preset_idx = self.preset_combo.findData(settings.preset)
        if preset_idx < 0:
            self.preset_combo.addItem(f"{settings.preset} (Custom)", settings.preset)
            preset_idx = self.preset_combo.findData(settings.preset)
        self.preset_combo.setCurrentIndex(preset_idx)

        self.calib_path_edit.setText(settings.calibration_file or "")
        self._refresh_calibration_status()

        mode_idx = self.intent_mode_combo.findData(settings.intent_mode)
        if mode_idx >= 0:
            self.intent_mode_combo.setCurrentIndex(mode_idx)
        self._refresh_intent_mode_badge()

        self.model_path_edit.setText(settings.intent_model_path)
        self._refresh_model_sha_status()

        self.require_ac_perf_checkbox.setChecked(bool(settings.require_ac_perf))

    def get_settings(self) -> UserSettings:
        """Build a validated UserSettings object from the current widget values."""
        res_data = self.res_combo.currentData() or (640, 480)
        width, height = int(res_data[0]), int(res_data[1])
        cam_data = self.cam_combo.currentData()
        cam_index = int(cam_data) if cam_data is not None else 0

        return UserSettings(
            camera_index=cam_index,
            camera_width=width,
            camera_height=height,
            camera_fps=int(self.fps_spin.value()),
            exposure_mode=cast(ExposureMode, str(self.exposure_mode_combo.currentData() or "auto")),
            manual_exposure=int(self.exposure_spin.value()),
            preset=cast(PresetName, str(self.preset_combo.currentData() or "m4_calibrated")),
            calibration_file=self.calib_path_edit.text().strip() or None,
            intent_mode=cast(IntentModeType, str(self.intent_mode_combo.currentData() or "rule")),
            intent_model_path=self.model_path_edit.text().strip(),
            require_ac_perf=bool(self.require_ac_perf_checkbox.isChecked()),
        )

    def reset_to_safe_defaults(self) -> None:
        """Reset every control in the dialog to UserSettings() safe defaults."""
        self.load_settings(UserSettings())

    def _on_exposure_mode_changed(self) -> None:
        is_manual = self.exposure_mode_combo.currentData() == "manual"
        self.exposure_slider.setEnabled(is_manual)
        self.exposure_spin.setEnabled(is_manual)

    def _refresh_calibration_status(self) -> None:
        raw_path = self.calib_path_edit.text().strip() or None
        ok, status = validate_calibration_file(raw_path)
        self.calib_status_label.setText(status)
        if not raw_path:
            self.calib_status_label.setStyleSheet("color: #9e9eb0; font-size: 11px; font-weight: normal;")
        elif ok:
            self.calib_status_label.setStyleSheet("color: #4caf50; font-size: 11px; font-weight: bold;")
        else:
            self.calib_status_label.setStyleSheet("color: #ff5252; font-size: 11px; font-weight: bold;")

    def _refresh_intent_mode_badge(self) -> None:
        mode = self.intent_mode_combo.currentData()
        if mode == "learned_canary":
            self.canary_warning_badge.setText(
                "WARNING — OPT-IN CANARY MODE: Safety-Veto + Active-Closing learned arbitration enabled. "
                "Requires verified Candidate 3 SHA-256 and fails closed to rule baseline on any anomaly."
            )
            self.canary_warning_badge.setStyleSheet(
                "background-color: #422600; color: #ffb74d; border: 1px solid #f57c00; "
                "border-radius: 4px; padding: 6px; font-size: 11px; font-weight: bold;"
            )
            self.canary_warning_badge.setVisible(True)
        elif mode == "shadow":
            self.canary_warning_badge.setText(
                "SHADOW MODE: Candidate 3 runs concurrently for telemetry logging only (0% OS dispatch authority)."
            )
            self.canary_warning_badge.setStyleSheet(
                "background-color: #1e1633; color: #ce93d8; border: 1px solid #7e57c2; "
                "border-radius: 4px; padding: 6px; font-size: 11px; font-weight: normal;"
            )
            self.canary_warning_badge.setVisible(True)
        else:
            self.canary_warning_badge.setText("SAFE DEFAULT: Deterministic rule-based baseline active.")
            self.canary_warning_badge.setStyleSheet(
                "background-color: #16221a; color: #81c784; border: 1px solid #2e7d32; "
                "border-radius: 4px; padding: 5px; font-size: 11px; font-weight: normal;"
            )
            self.canary_warning_badge.setVisible(True)

    def _refresh_model_sha_status(self) -> None:
        ok, status, _ = verify_model_integrity(
            self.model_path_edit.text(),
            expected_sha256=self._expected_model_sha256,
        )
        self.model_sha_label.setText(status)
        if ok:
            self.model_sha_label.setStyleSheet("color: #4caf50; font-size: 11px; font-weight: bold;")
        else:
            self.model_sha_label.setStyleSheet("color: #ff7043; font-size: 11px; font-weight: bold;")

    def _on_browse_calibration(self) -> None:
        start_dir = str(Path(self.calib_path_edit.text()).parent) if self.calib_path_edit.text().strip() else "configs"
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Reachability Calibration JSON",
            start_dir,
            "JSON Files (*.json);;All Files (*)",
        )
        if selected:
            self.calib_path_edit.setText(selected)

    def _on_browse_model(self) -> None:
        start_dir = str(Path(self.model_path_edit.text()).parent) if self.model_path_edit.text().strip() else "models"
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Learned Intent Model JSON",
            start_dir,
            "JSON Files (*.json);;All Files (*)",
        )
        if selected:
            self.model_path_edit.setText(selected)

    def _on_save_and_apply(self) -> None:
        self._result_settings = self.get_settings()
        self.accept()
