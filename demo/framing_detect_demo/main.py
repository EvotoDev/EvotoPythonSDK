"""Standalone shot-framing detection demo.

Walks through the whole flow: prepare the framing model asynchronously, watch
its state, then start a framing detect task on selected images or on a whole
project.

Both halves are asynchronous and mirror ``face_detect_demo``. ``detect()``
returns a task ID immediately and the UI is driven by the ``framing.detect.*``
events, while per-image outcomes stream row by row on
``framing.detect.progress``.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import evoto
from demo.shared import (
    Card,
    Phase2DemoWindow,
    apply_theme,
    fix_checkbox_width,
)
from evoto.core.api_commands import FramingCmd
from evoto.core.api_fields import (
    FramingField,
    FramingModelStatusValue,
    FramingTypeValue,
)

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("framing_detect_demo")

MODEL_EVENTS = (
    FramingCmd.MODEL_LOADING,
    FramingCmd.MODEL_LOADED,
    FramingCmd.MODEL_FAILED,
)
DETECT_EVENTS = (
    FramingCmd.DETECT_STARTED,
    FramingCmd.DETECT_PROGRESS,
    FramingCmd.DETECT_COMPLETED,
    FramingCmd.DETECT_FAILED,
    FramingCmd.DETECT_CANCELED,
)
TERMINAL_DETECT_EVENTS = (
    FramingCmd.DETECT_COMPLETED,
    FramingCmd.DETECT_FAILED,
    FramingCmd.DETECT_CANCELED,
)

RESULT_COLUMNS = ("Image ID", "Status", "Framing", "Detail", "Cost(ms)")


class FramingDetectDemoWindow(Phase2DemoWindow):
    """Dedicated FramingAPI debug window."""

    framing_event_received = Signal(str, object)

    window_title = "Framing Detect Demo"
    connect_title = "Framing Detect Demo"
    image_hint = "Select rows to classify only those images; check 'whole project' to classify every image."

    def __init__(self):
        self._framing_event_callbacks: list[tuple[str, object]] = []
        self._current_task_id: str = ""
        super().__init__()
        self.framing_event_received.connect(self._on_framing_event_main)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def build_actions_panel(self) -> QWidget:
        box = Card(
            title="FramingAPI",
            subtitle="Async model load & shot-framing classification",
        )
        layout = box.layout()
        layout.setSpacing(10)
        layout.addWidget(self._build_model_section())
        layout.addWidget(self._build_divider())
        layout.addWidget(self._build_detect_section())
        layout.addWidget(self._build_result_table(), 1)
        return box

    @staticmethod
    def _build_divider() -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        line.setStyleSheet("background: rgba(255, 255, 255, 0.08); border: none;")
        return line

    def _build_model_section(self) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 2)
        layout.setSpacing(8)

        caption = QLabel(
            "Classifies photos locally into full_body, partial_body, close_up, "
            "or unassigned without network calls. The model stays resident "
            "until Unload Model is called."
        )
        caption.setProperty("ev_role", "section-caption")
        caption.setWordWrap(True)
        layout.addWidget(caption)

        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(8)
        folder_row.addWidget(QLabel("Model folder:"))
        self.model_folder_edit = QLineEdit()
        self.model_folder_edit.setPlaceholderText(
            "Leave empty to use host default (recommended)"
        )
        folder_row.addWidget(self.model_folder_edit, 1)
        layout.addLayout(folder_row)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(8)
        button_row.addWidget(self.action_button("Load Model", self._load_model), 1)
        button_row.addWidget(self.action_button("Wait For Model", self._wait_for_model), 1)
        button_row.addWidget(self.action_button("Model Status", self._model_status), 1)
        button_row.addWidget(self.action_button("Unload Model", self._unload_model), 1)
        layout.addLayout(button_row)

        self.model_status_label = QLabel("Model: unknown")
        self.model_status_label.setProperty("ev_role", "section-caption")
        self.model_status_label.setWordWrap(True)
        layout.addWidget(self.model_status_label)
        return section

    def _build_detect_section(self) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)

        self.chk_auto_load = QCheckBox("auto_load_model")
        self.chk_auto_load.setChecked(True)
        self.chk_auto_load.setToolTip(
            "Prepare the model on demand. Uncheck to fail fast with a 412 error instead."
        )
        self.chk_whole_project = QCheckBox("whole project")
        self.chk_whole_project.setToolTip(
            "Ignore the selected rows and classify every image of the loaded project."
        )

        options_row = QHBoxLayout()
        options_row.setContentsMargins(0, 0, 0, 0)
        options_row.setSpacing(20)
        for check in (self.chk_auto_load, self.chk_whole_project):
            fix_checkbox_width(check)
            options_row.addWidget(check)
        options_row.addStretch(1)
        layout.addLayout(options_row)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(8)
        button_row.addWidget(self.action_button("Detect Framing", self._detect), 1)
        button_row.addWidget(self.action_button("Task Status", self._detect_status), 1)
        button_row.addWidget(self.action_button("Cancel Detect", self._cancel_detect), 1)
        layout.addLayout(button_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(
            "QProgressBar {"
            "  background: rgba(255, 255, 255, 0.08);"
            "  border: none;"
            "  border-radius: 4px;"
            "}"
            "QProgressBar::chunk {"
            "  background: #3083ff;"
            "  border-radius: 4px;"
            "}"
        )
        layout.addWidget(self.progress_bar)

        meta_layout = QVBoxLayout()
        meta_layout.setContentsMargins(0, 2, 0, 0)
        meta_layout.setSpacing(4)

        self.progress_label = QLabel("Idle")
        self.progress_label.setProperty("ev_role", "section-caption")
        self.progress_label.setWordWrap(True)
        meta_layout.addWidget(self.progress_label)

        self.counts_label = QLabel(
            "Buckets: full_body=0  partial_body=0  close_up=0  unassigned=0"
        )
        self.counts_label.setProperty("ev_role", "section-caption")
        self.counts_label.setWordWrap(True)
        meta_layout.addWidget(self.counts_label)

        self.task_label = QLabel("Task: -")
        self.task_label.setProperty("ev_role", "section-caption")
        self.task_label.setWordWrap(True)
        meta_layout.addWidget(self.task_label)

        layout.addLayout(meta_layout)
        return section

    def _build_result_table(self) -> QWidget:
        self.result_table = QTableWidget(0, len(RESULT_COLUMNS))
        self.result_table.setHorizontalHeaderLabels(RESULT_COLUMNS)
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.setMinimumHeight(150)
        header = self.result_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        return self.result_table

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _model_folder(self) -> str | None:
        folder = self.model_folder_edit.text().strip()
        return folder or None

    def _load_model(self) -> None:
        self._run(
            "framing.load_model",
            lambda: evoto.framing.load_model(model_folder=self._model_folder()),
        )

    def _wait_for_model(self) -> None:
        self._run(
            "framing.wait_for_model",
            lambda: evoto.framing.wait_for_model(model_folder=self._model_folder()),
        )

    def _model_status(self) -> None:
        self._run("framing.model_status", evoto.framing.model_status)

    def _unload_model(self) -> None:
        self._run("framing.unload_model", evoto.framing.unload_model)

    def _detect(self) -> None:
        auto_load_model = self.chk_auto_load.isChecked()

        try:
            if self.chk_whole_project.isChecked():
                project_id = self._project_id()
                image_ids = None
                self._log(f"Detect scope: whole project {project_id}")
            else:
                project_id = None
                image_ids = self._selected_ids()
                self._log(f"Detect scope: {len(image_ids)} image(s)")
        except RuntimeError as exc:
            self._log(f"Cannot detect: {exc}")
            return

        self.result_table.setRowCount(0)
        self.progress_bar.setValue(0)
        self.progress_label.setText("Starting...")
        self._render_framing_counts({})

        self._run(
            "framing.detect",
            lambda: evoto.framing.detect(
                image_ids=image_ids,
                project_id=project_id,
                auto_load_model=auto_load_model,
            ),
        )

    def _detect_status(self) -> None:
        task_id = self._current_task_id or None
        self._run(
            "framing.detect_status",
            lambda: evoto.framing.detect_status(task_id, include_results=True),
        )

    def _cancel_detect(self) -> None:
        task_id = self._current_task_id or None
        self._run("framing.cancel_detect", lambda: evoto.framing.cancel_detect(task_id))

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------

    def _on_call_success(self, label: str, payload: object) -> None:
        super()._on_call_success(label, payload)
        if not isinstance(payload, dict):
            return
        if FramingField.TASK_ID in payload:
            self._render_task_state(payload)
        elif FramingField.STATUS in payload:
            self._render_model_state(payload)

    def _render_model_state(self, payload: dict) -> None:
        status = payload.get(FramingField.STATUS, "-")
        folder = payload.get(FramingField.MODEL_FOLDER) or "(host default)"
        text = f"Model: {status}  folder={folder}"
        if status == FramingModelStatusValue.FAILED:
            text += f"  error={payload.get(FramingField.ERROR_MESSAGE, '-')}"
        self.model_status_label.setText(text)

    def _render_framing_counts(self, counts: dict | None) -> None:
        data = counts if isinstance(counts, dict) else {}
        self.counts_label.setText(
            "Buckets: full_body={full}  partial_body={partial}  "
            "close_up={close}  unassigned={unassigned}".format(
                full=data.get(FramingTypeValue.FULL_BODY, 0),
                partial=data.get(FramingTypeValue.PARTIAL_BODY, 0),
                close=data.get(FramingTypeValue.CLOSE_UP, 0),
                unassigned=data.get(FramingTypeValue.UNASSIGNED, 0),
            )
        )

    def _render_task_state(self, payload: dict) -> None:
        task_id = payload.get(FramingField.TASK_ID) or ""
        if task_id:
            self._current_task_id = task_id

        status = payload.get(FramingField.STATUS, "-")
        parts = [f"Task: {task_id or '-'}", f"status={status}"]
        if payload.get(FramingField.CANCEL_REQUESTED):
            parts.append("cancel requested")
        if FramingField.ELAPSED_MS in payload:
            parts.append(f"{payload[FramingField.ELAPSED_MS]}ms")
        self.task_label.setText("  ".join(parts))

        if FramingField.FRAMING_COUNTS in payload:
            self._render_framing_counts(payload.get(FramingField.FRAMING_COUNTS))

        if FramingField.RESULTS in payload:
            self._render_detect_results(payload)
        else:
            self._render_task_counters(payload)

    def _render_task_counters(self, payload: dict) -> None:
        total = payload.get(
            FramingField.TOTAL, payload.get(FramingField.REQUESTED_COUNT, 0)
        )
        self.progress_bar.setValue(int(payload.get(FramingField.PROGRESS, 0) or 0))
        self.progress_label.setText(
            "{ok} ok, {failed} failed of {total}".format(
                ok=payload.get(FramingField.SUCCESS_COUNT, 0),
                failed=payload.get(FramingField.FAILED_COUNT, 0),
                total=total,
            )
        )

    def _fill_result_row(self, row_index: int, row: dict) -> None:
        framing = row.get(FramingField.FRAMING) or "-"
        detail = row.get(FramingField.REASON) or ""
        error_msg = row.get(FramingField.ERROR_MESSAGE) or ""
        if error_msg:
            detail = f"{detail}: {error_msg}" if detail else error_msg
        if not detail:
            path = str(row.get(FramingField.ABSOLUTE_PATH) or "")
            detail = Path(path).name if path else "-"

        cells = (
            str(row.get(FramingField.IMAGE_ID, "-")),
            str(row.get(FramingField.STATUS, "-")),
            str(framing),
            detail,
            str(row.get(FramingField.ELAPSED_MS, "-")),
        )
        for column, value in enumerate(cells):
            self.result_table.setItem(row_index, column, QTableWidgetItem(value))

    def _append_result_row(self, row: dict) -> None:
        row_index = self.result_table.rowCount()
        self.result_table.insertRow(row_index)
        self._fill_result_row(row_index, row)
        self.result_table.scrollToBottom()

    def _render_detect_results(self, payload: dict) -> None:
        results = payload.get(FramingField.RESULTS) or []
        self.result_table.setRowCount(len(results))
        for row_index, row in enumerate(results):
            self._fill_result_row(row_index, row)

        self.progress_bar.setValue(int(payload.get(FramingField.PROGRESS, 100) or 0))
        self.progress_label.setText(
            "{status}: {ok} ok, {failed} failed of {total}".format(
                status=payload.get(FramingField.STATUS, "done"),
                ok=payload.get(FramingField.SUCCESS_COUNT, 0),
                failed=payload.get(FramingField.FAILED_COUNT, 0),
                total=payload.get(
                    FramingField.TOTAL, payload.get(FramingField.REQUESTED_COUNT, 0)
                ),
            )
        )

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _on_connected(self) -> None:
        super()._on_connected()
        self._register_framing_events()
        self._run("framing.model_status", evoto.framing.model_status)

    def _on_disconnected(self) -> None:
        self._unregister_framing_events()
        super()._on_disconnected()

    def _register_framing_events(self) -> None:
        if self._framing_event_callbacks:
            return
        for event_name in (*MODEL_EVENTS, *DETECT_EVENTS):
            def callback(data, _event_name=event_name):
                self.framing_event_received.emit(_event_name, data or {})

            evoto.on(event_name, callback)
            self._framing_event_callbacks.append((event_name, callback))

    def _unregister_framing_events(self) -> None:
        for event_name, callback in self._framing_event_callbacks:
            try:
                evoto.off(event_name, callback)
            except Exception as exc:  # noqa: BLE001 - best-effort disconnect cleanup
                logger.debug("Failed to unsubscribe %s: %s", event_name, exc)
        self._framing_event_callbacks.clear()

    def _on_framing_event_main(self, event_name: str, data: object) -> None:
        try:
            if not isinstance(data, dict):
                self._log(f"{event_name}: {data}")
                return

            if event_name in MODEL_EVENTS:
                self._render_model_state(data)
                self._log(
                    f"{event_name}: status={data.get(FramingField.STATUS, '-')}, "
                    f"ready={data.get(FramingField.READY, False)}"
                )
                return

            progress = max(0, min(int(data.get(FramingField.PROGRESS, 0) or 0), 100))
            total = int(data.get(FramingField.TOTAL, 0) or 0)
            completed = int(data.get(FramingField.COMPLETED_COUNT, 0) or 0)
            task_id = data.get(FramingField.TASK_ID) or ""
            if task_id:
                self._current_task_id = task_id

            if FramingField.FRAMING_COUNTS in data:
                self._render_framing_counts(data.get(FramingField.FRAMING_COUNTS))

            if event_name == FramingCmd.DETECT_STARTED:
                self.progress_bar.setValue(0)
                self.progress_label.setText(f"Started, {total} image(s) queued")
                self.task_label.setText(f"Task: {task_id or '-'}  status=running")
            elif event_name == FramingCmd.DETECT_PROGRESS:
                self.progress_bar.setValue(progress)
                self.progress_label.setText(
                    f"Classifying {completed}/{total} ({progress}%)"
                )
                row = data.get(FramingField.RESULT)
                if isinstance(row, dict):
                    self._append_result_row(row)
            elif event_name == FramingCmd.DETECT_FAILED:
                self.task_label.setText(f"Task: {task_id or '-'}  status=failed")
                self.progress_label.setText(
                    f"Failed: {data.get(FramingField.ERROR_MESSAGE, 'unknown error')}"
                )
            elif event_name in TERMINAL_DETECT_EVENTS:
                self._render_task_state(data)

            row = data.get(FramingField.RESULT)
            row_note = ""
            if isinstance(row, dict):
                outcome = row.get(FramingField.FRAMING) or row.get(
                    FramingField.REASON, "-"
                )
                row_note = f", result={row.get(FramingField.STATUS, '-')}/{outcome}"
            self._log(
                f"{event_name}: task={task_id or '-'}, "
                f"image={data.get(FramingField.IMAGE_ID, '-')}, "
                f"progress={progress}%, completed={completed}/{total}{row_note}"
            )
        except Exception as exc:  # noqa: BLE001 - keep Qt slot exceptions non-fatal
            logger.exception("Failed to handle framing event %s", event_name)
            self._log(f"{event_name}: event handler failed: {exc}")


def main() -> int:
    app = QApplication(sys.argv)
    window = FramingDetectDemoWindow()
    apply_theme(window)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
