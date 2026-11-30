"""PySide6 Modal Dialog for One-Click Single-Session & Paired A/B Report Export (Milestone 7 Step 7.2).

Runs deterministic report generation off the GUI thread via `ReportExportWorker(QThread)`,
keeping the UI responsive with an indeterminate progress indicator, clear validation feedback,
and an "Open Output Folder" button upon completion.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from aircontrol.evaluation.report_export import (
    ExportResult,
    ReportFormat,
    export_session_report,
    find_latest_session_jsonl,
)


class ReportExportWorker(QThread):
    """Background QThread running export_session_report without blocking the Qt UI event loop."""

    export_succeeded = Signal(object)  # ExportResult
    export_failed = Signal(str)

    def __init__(
        self,
        session_path: Path,
        compare_path: Optional[Path],
        output_dir: Path,
        fmt: ReportFormat,
        run_os_audit: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.session_path = session_path
        self.compare_path = compare_path
        self.output_dir = output_dir
        self.fmt = fmt
        self.run_os_audit = run_os_audit

    def run(self) -> None:
        try:
            res = export_session_report(
                session_path=self.session_path,
                compare_path=self.compare_path,
                output_dir=self.output_dir,
                fmt=self.fmt,
                run_os_audit=self.run_os_audit,
            )
            self.export_succeeded.emit(res)
        except Exception as exc:
            self.export_failed.emit(str(exc))


class ReportExportDialog(QDialog):
    """Modal PySide6 dialog for exporting Single-Session or Paired A/B Markdown/HTML reports."""

    def __init__(
        self,
        default_logs_dir: Optional[Path] = None,
        initial_session_path: Optional[Path] = None,
        run_os_audit: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("AirControl AI — Export Session Benchmark Report")
        self.setModal(True)
        self.setMinimumWidth(600)

        self._logs_dir: Path = Path(default_logs_dir) if default_logs_dir is not None else Path("logs")
        self._run_os_audit: bool = bool(run_os_audit)
        self._worker: Optional[ReportExportWorker] = None
        self._last_result: Optional[ExportResult] = None
        self._last_output_dir: Optional[Path] = None

        self._apply_theme()
        self._build_ui()

        prefill = initial_session_path
        if prefill is None or not Path(prefill).is_file():
            prefill = find_latest_session_jsonl(self._logs_dir)
        if prefill is not None and Path(prefill).is_file():
            self.session_a_edit.setText(str(prefill))

        self.output_dir_edit.setText(str(self._logs_dir / "reports"))
        self.set_mode("single")

    @property
    def last_result(self) -> Optional[ExportResult]:
        """Most recent ExportResult produced by this dialog, if any."""
        return self._last_result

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
            QComboBox, QLineEdit {
                background-color: #202028;
                border: 1px solid #383846;
                border-radius: 4px;
                padding: 4px 8px;
                color: #ffffff;
            }
            QLineEdit:disabled, QPushButton:disabled {
                color: #6c6c7c;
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
            QRadioButton {
                color: #e0e0ea;
                spacing: 8px;
                font-weight: normal;
            }
            QProgressBar {
                background-color: #1a1a22;
                border: 1px solid #2e2e38;
                border-radius: 4px;
                height: 12px;
                text-align: center;
            }
            QProgressBar::chunk {
                background-color: #3b82f6;
                border-radius: 3px;
            }
            """
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # --- Section 1: Mode ---
        mode_group = QGroupBox("Report Mode")
        mode_layout = QHBoxLayout(mode_group)
        mode_layout.setSpacing(16)

        self.radio_single = QRadioButton("Single-Session Benchmark Report")
        self.radio_paired = QRadioButton("Paired A/B Comparison (Arm A vs. Arm B)")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.radio_single)
        self._mode_group.addButton(self.radio_paired)
        self.radio_single.toggled.connect(self._on_mode_toggled)

        mode_layout.addWidget(self.radio_single)
        mode_layout.addWidget(self.radio_paired)
        mode_layout.addStretch()
        root.addWidget(mode_group)

        # --- Section 2: Input JSONL Sessions ---
        in_group = QGroupBox("Session Recording Input(s)")
        in_form = QFormLayout(in_group)
        in_form.setSpacing(8)

        row_a = QHBoxLayout()
        self.session_a_label = QLabel("Session JSONL:")
        self.session_a_edit = QLineEdit()
        self.session_a_edit.setPlaceholderText("Select a recorded .jsonl session file...")
        self.btn_browse_a = QPushButton("Browse...")
        self.btn_browse_a.clicked.connect(self._on_browse_session_a)
        row_a.addWidget(self.session_a_edit, stretch=1)
        row_a.addWidget(self.btn_browse_a)
        in_form.addRow(self.session_a_label, row_a)

        row_b = QHBoxLayout()
        self.session_b_label = QLabel("Candidate Arm B:")
        self.session_b_edit = QLineEdit()
        self.session_b_edit.setPlaceholderText("Select Candidate Arm B .jsonl for A/B delta comparison...")
        self.btn_browse_b = QPushButton("Browse...")
        self.btn_browse_b.clicked.connect(self._on_browse_session_b)
        row_b.addWidget(self.session_b_edit, stretch=1)
        row_b.addWidget(self.btn_browse_b)
        in_form.addRow(self.session_b_label, row_b)

        root.addWidget(in_group)

        # --- Section 3: Output Format & Destination ---
        out_group = QGroupBox("Export Format & Destination")
        out_form = QFormLayout(out_group)
        out_form.setSpacing(8)

        self.format_combo = QComboBox()
        self.format_combo.addItem("Both (Markdown .md + Offline HTML .html)", "both")
        self.format_combo.addItem("Markdown (.md)", "md")
        self.format_combo.addItem("Self-Contained HTML (.html, Print-to-PDF Ready)", "html")
        out_form.addRow("Output Format:", self.format_combo)

        row_out = QHBoxLayout()
        self.output_dir_edit = QLineEdit()
        self.btn_browse_out = QPushButton("Browse...")
        self.btn_browse_out.clicked.connect(self._on_browse_output_dir)
        row_out.addWidget(self.output_dir_edit, stretch=1)
        row_out.addWidget(self.btn_browse_out)
        out_form.addRow("Output Directory:", row_out)

        root.addWidget(out_group)

        # --- Section 4: Progress & Status Banner ---
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # indeterminate
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        self.status_banner = QLabel("Select recorded .jsonl file(s) and click Export Report.")
        self.status_banner.setWordWrap(True)
        self.status_banner.setStyleSheet(
            "background-color: #1c1c24; color: #9e9eb0; border: 1px solid #2e2e38; "
            "border-radius: 4px; padding: 8px; font-size: 12px;"
        )
        root.addWidget(self.status_banner)

        # --- Section 5: Footer Actions ---
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_open_folder = QPushButton("Open Output Folder")
        self.btn_open_folder.setEnabled(False)
        self.btn_open_folder.clicked.connect(self._on_open_output_folder)
        btn_row.addWidget(self.btn_open_folder)

        btn_row.addStretch()

        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_close)

        self.btn_export = QPushButton("Export Report")
        self.btn_export.setStyleSheet(
            "background-color: #14532d; color: #86efac; border: 1px solid #22c55e; font-weight: bold;"
        )
        self.btn_export.clicked.connect(self.start_export)
        btn_row.addWidget(self.btn_export)

        root.addLayout(btn_row)

    def set_mode(self, mode: str) -> None:
        """Select 'single' or 'paired' mode programmatically or from radio controls."""
        is_paired = (mode.lower() in ("paired", "paired_ab"))
        self.radio_paired.setChecked(is_paired)
        self.radio_single.setChecked(not is_paired)
        self._on_mode_toggled()

    def _on_mode_toggled(self) -> None:
        is_paired = self.radio_paired.isChecked()
        self.session_a_label.setText("Baseline Arm A:" if is_paired else "Session JSONL:")
        self.session_b_label.setVisible(is_paired)
        self.session_b_edit.setVisible(is_paired)
        self.session_b_edit.setEnabled(is_paired)
        self.btn_browse_b.setVisible(is_paired)
        self.btn_browse_b.setEnabled(is_paired)

    def _on_browse_session_a(self) -> None:
        start_dir = str(Path(self.session_a_edit.text()).parent) if self.session_a_edit.text().strip() else str(self._logs_dir)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Recorded Session JSONL",
            start_dir,
            "JSONL Sessions (*.jsonl);;All Files (*)",
        )
        if selected:
            self.session_a_edit.setText(selected)

    def _on_browse_session_b(self) -> None:
        start_dir = str(Path(self.session_b_edit.text()).parent) if self.session_b_edit.text().strip() else str(self._logs_dir)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Candidate Arm B Session JSONL",
            start_dir,
            "JSONL Sessions (*.jsonl);;All Files (*)",
        )
        if selected:
            self.session_b_edit.setText(selected)

    def _on_browse_output_dir(self) -> None:
        start_dir = self.output_dir_edit.text().strip() or str(self._logs_dir / "reports")
        selected = QFileDialog.getExistingDirectory(self, "Select Report Output Directory", start_dir)
        if selected:
            self.output_dir_edit.setText(selected)

    def _set_status(self, text: str, kind: str = "info") -> None:
        styles = {
            "info": "background-color: #1c1c24; color: #9e9eb0; border: 1px solid #2e2e38;",
            "working": "background-color: #172542; color: #93c5fd; border: 1px solid #3b82f6;",
            "success": "background-color: #103316; color: #86efac; border: 1px solid #22c55e; font-weight: bold;",
            "error": "background-color: #451014; color: #fca5a5; border: 1px solid #ef4444; font-weight: bold;",
        }
        base = styles.get(kind, styles["info"])
        self.status_banner.setStyleSheet(f"{base} border-radius: 4px; padding: 8px; font-size: 12px;")
        self.status_banner.setText(text)

    def _set_busy(self, busy: bool) -> None:
        self.progress_bar.setVisible(busy)
        self.btn_export.setEnabled(not busy)
        self.radio_single.setEnabled(not busy)
        self.radio_paired.setEnabled(not busy)
        self.session_a_edit.setEnabled(not busy)
        self.btn_browse_a.setEnabled(not busy)
        if self.radio_paired.isChecked():
            self.session_b_edit.setEnabled(not busy)
            self.btn_browse_b.setEnabled(not busy)
        self.format_combo.setEnabled(not busy)
        self.output_dir_edit.setEnabled(not busy)
        self.btn_browse_out.setEnabled(not busy)

    def start_export(self) -> bool:
        """Validate selected inputs and launch ReportExportWorker on a background QThread."""
        if self._worker is not None and self._worker.isRunning():
            return False

        raw_a = self.session_a_edit.text().strip()
        if not raw_a:
            self._set_status("Please select a primary .jsonl session file.", kind="error")
            return False
        path_a = Path(raw_a)
        if not path_a.is_file():
            self._set_status(f"Session file not found: {path_a}", kind="error")
            return False

        path_b: Optional[Path] = None
        if self.radio_paired.isChecked():
            raw_b = self.session_b_edit.text().strip()
            if not raw_b:
                self._set_status("Please select Candidate Arm B .jsonl for Paired A/B export.", kind="error")
                return False
            path_b = Path(raw_b)
            if not path_b.is_file():
                self._set_status(f"Candidate Arm B file not found: {path_b}", kind="error")
                return False

        raw_out = self.output_dir_edit.text().strip()
        out_dir = Path(raw_out) if raw_out else (self._logs_dir / "reports")
        fmt: ReportFormat = str(self.format_combo.currentData() or "both")  # type: ignore[assignment]

        self._last_result = None
        self.btn_open_folder.setEnabled(False)
        self._set_busy(True)
        self._set_status("Analyzing session telemetry and generating report...", kind="working")

        self._worker = ReportExportWorker(
            session_path=path_a,
            compare_path=path_b,
            output_dir=out_dir,
            fmt=fmt,
            run_os_audit=self._run_os_audit,
            parent=self,
        )
        self._worker.export_succeeded.connect(self._on_export_succeeded)
        self._worker.export_failed.connect(self._on_export_failed)
        self._worker.start()
        return True

    def wait_for_export(self, timeout_ms: int = 15000) -> bool:
        """Helper for headless tests to wait deterministically for background export completion."""
        if self._worker is None:
            return True
        return bool(self._worker.wait(timeout_ms))

    @Slot(object)
    def _on_export_succeeded(self, result: ExportResult) -> None:
        self._last_result = result
        self._set_busy(False)
        if result.output_paths:
            self._last_output_dir = result.output_paths[0].parent
            self.btn_open_folder.setEnabled(True)
        listed = "\n".join(f"• {p} ({p.stat().st_size:,} B)" for p in result.output_paths)
        self._set_status(f"Export complete ({result.mode}):\n{listed}", kind="success")

    @Slot(str)
    def _on_export_failed(self, error_msg: str) -> None:
        self._set_busy(False)
        self._set_status(f"Export failed: {error_msg}", kind="error")

    def _on_open_output_folder(self) -> None:
        if self._last_output_dir is not None and self._last_output_dir.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_output_dir.resolve())))

    def _ensure_worker_stopped(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(5000)

    def reject(self) -> None:
        self._ensure_worker_stopped()
        super().reject()

    def closeEvent(self, event) -> None:
        self._ensure_worker_stopped()
        super().closeEvent(event)
