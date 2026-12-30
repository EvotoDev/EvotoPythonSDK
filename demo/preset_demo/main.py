"""Preset API demo - prepare, apply, overlay, stack, or reset presets on images.

Uses shared components for connection, project loading, preset tree, and the
image picker table.
"""

from __future__ import annotations

import sys
import logging
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QTextEdit, QFrame,
    QSplitter, QListWidget, QListWidgetItem, QButtonGroup,
    QStackedWidget,
)
from PySide6.QtCore import Qt, Signal

import evoto
from evoto import PresetApplyMode
from demo.shared import (
    apply_theme, themed_message,
    ConnectBar, ProjectImageLoader, PresetTreeWidget, ImageTable,
)

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s %(name)s: %(message)s',
)
logger = logging.getLogger('preset_demo')

_STACK_ID_ROLE = Qt.UserRole
_STACK_NAME_ROLE = Qt.UserRole + 1
_EDIT_MODULE_LABELS = (
    ('has_color', 'Color'),
    ('has_ai_color', 'AI Color'),
    ('has_portrait', 'Portrait'),
    ('has_background', 'Background'),
    ('has_crop', 'Crop'),
    ('has_clothes', 'Clothes'),
    ('has_pet', 'Pet'),
)


class PresetDemoWindow(QWidget):
    async_result_received = Signal(str, object, object)

    def __init__(self):
        super().__init__()
        self._current_project_id: int | None = None
        self._last_async_image_ids: list[int] = []
        self.async_result_received.connect(self._on_async_result)
        self._init_ui()
        apply_theme(self)
        self._apply_local_styles()
        self._update_plan_summary()

    # ------------------------------------------------------------------ UI --

    def _init_ui(self):
        self.setWindowTitle('Preset Demo')
        self.resize(1240, 820)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        self.connect_bar = ConnectBar(title='Preset Demo')
        self.connect_bar.connected.connect(self._on_connected)
        self.connect_bar.disconnected.connect(self._on_disconnected)
        self.connect_bar.connection_failed.connect(self._on_connect_failed)
        root.addWidget(self.connect_bar)

        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        body.addWidget(self._build_left_panel())
        body.addWidget(self._build_right_panel())
        body.setSizes([540, 660])
        root.addWidget(body, 1)

        root.addWidget(self._build_log_panel(), 0)

    def _build_left_panel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(10)

        self.loader = ProjectImageLoader()
        self.loader.log.connect(self._log)
        self.loader.project_loaded.connect(self._on_project_loaded)
        layout.addWidget(self.loader, 0)

        self.preset_tree = PresetTreeWidget(multi_select=False)
        self.preset_tree.setMinimumHeight(280)
        self.preset_tree.log.connect(self._log)
        self.preset_tree.selection_changed.connect(self._update_plan_summary)
        self.preset_tree.tree_recommended.itemDoubleClicked.connect(
            self._on_preset_double_clicked
        )
        self.preset_tree.tree_my.itemDoubleClicked.connect(
            self._on_preset_double_clicked
        )
        layout.addWidget(self.preset_tree, 1)

        layout.addWidget(self._build_find_panel(), 0)
        return container

    def _build_right_panel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 0, 0, 0)
        layout.setSpacing(10)

        self.image_table = ImageTable(
            title='IMAGES',
            hint='Select target image row(s), choose Replace or Overlay below, then Apply.',
        )
        self.image_table.setMinimumHeight(210)
        self.image_table.log.connect(self._log)
        self.image_table.selection_changed.connect(self._on_image_selection_changed)
        layout.addWidget(self.image_table, 3)

        layout.addWidget(self._build_stack_panel(), 2)
        layout.addLayout(self._build_action_buttons())
        return container

    def _build_stack_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName('panelCard')
        frame.setFrameShape(QFrame.StyledPanel)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(12, 10, 12, 12)
        inner.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel('APPLY MODE & ORDERED PRESET STACK')
        title.setProperty('ev_role', 'section-title')
        head.addWidget(title)
        head.addStretch()

        mode_label = QLabel('Mode:')
        head.addWidget(mode_label)

        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self.btn_mode_replace = QPushButton('Replace (Default)')
        self.btn_mode_replace.setObjectName('modeReplaceBtn')
        self.btn_mode_replace.setCheckable(True)
        self.btn_mode_replace.setChecked(True)
        self.btn_mode_overlay = QPushButton('Overlay')
        self.btn_mode_overlay.setObjectName('modeOverlayBtn')
        self.btn_mode_overlay.setCheckable(True)
        self._mode_group.addButton(self.btn_mode_replace, 0)
        self._mode_group.addButton(self.btn_mode_overlay, 1)
        self._mode_group.buttonClicked.connect(lambda _: self._update_plan_summary())
        head.addWidget(self.btn_mode_replace)
        head.addWidget(self.btn_mode_overlay)
        inner.addLayout(head)

        self.lbl_plan = QLabel()
        self.lbl_plan.setObjectName('applyPlanBanner')
        self.lbl_plan.setWordWrap(True)
        inner.addWidget(self.lbl_plan)

        self.stack_view_pages = QStackedWidget()
        self.stack_view_pages.setMinimumHeight(96)
        self.stack_view_pages.setMaximumHeight(140)

        self.lbl_stack_empty = QLabel(
            'Preset stack is empty -> applies the single preset selected on the left.\n'
            'Double-click presets on the left or click "+ Add Selected" to stack multiple presets in order.'
        )
        self.lbl_stack_empty.setObjectName('stackEmptyPlaceholder')
        self.lbl_stack_empty.setAlignment(Qt.AlignCenter)
        self.lbl_stack_empty.setWordWrap(True)
        self.stack_view_pages.addWidget(self.lbl_stack_empty)

        self.stack_list = QListWidget()
        self.stack_list.setObjectName('presetStackList')
        self.stack_list.setEnabled(False)
        self.stack_view_pages.addWidget(self.stack_list)
        self.stack_view_pages.setCurrentIndex(0)
        inner.addWidget(self.stack_view_pages, 1)

        stack_btns = QHBoxLayout()
        stack_btns.setSpacing(6)
        self.btn_stack_add = QPushButton('+ Add Selected')
        self.btn_stack_up = QPushButton('Move Up')
        self.btn_stack_down = QPushButton('Move Down')
        self.btn_stack_remove = QPushButton('Remove')
        self.btn_stack_clear = QPushButton('Clear Stack')
        self.btn_stack_clear.setProperty('ev_role', 'ghost')

        self.btn_stack_add.clicked.connect(self._on_stack_add)
        self.btn_stack_up.clicked.connect(lambda: self._on_stack_move(-1))
        self.btn_stack_down.clicked.connect(lambda: self._on_stack_move(1))
        self.btn_stack_remove.clicked.connect(self._on_stack_remove)
        self.btn_stack_clear.clicked.connect(self._on_stack_clear)

        for btn in (
            self.btn_stack_add,
            self.btn_stack_up,
            self.btn_stack_down,
            self.btn_stack_remove,
            self.btn_stack_clear,
        ):
            btn.setEnabled(False)
            stack_btns.addWidget(btn)
        stack_btns.addStretch()
        inner.addLayout(stack_btns)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.lbl_edit_status = QLabel('Active effects on selected image: -')
        self.lbl_edit_status.setObjectName('activeEffectsLabel')
        self.lbl_edit_status.setWordWrap(True)
        status_row.addWidget(self.lbl_edit_status, 1)

        self.btn_inspect_effects = QPushButton('Inspect Effects')
        self.btn_inspect_effects.setProperty('ev_role', 'ghost')
        self.btn_inspect_effects.setEnabled(False)
        self.btn_inspect_effects.clicked.connect(
            lambda _checked=False: self._inspect_selected_image_effects()
        )
        status_row.addWidget(self.btn_inspect_effects, 0)
        inner.addLayout(status_row)

        return frame

    def _build_action_buttons(self) -> QHBoxLayout:
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_ensure_ready = QPushButton('Ensure Ready')
        self.btn_ensure_ready.setEnabled(False)
        self.btn_ensure_ready.clicked.connect(self._on_ensure_ready)

        self.btn_apply_async = QPushButton('Apply Async')
        self.btn_apply_async.setProperty('ev_role', 'primary')
        self.btn_apply_async.setEnabled(False)
        self.btn_apply_async.clicked.connect(self._on_apply_async)

        self.btn_apply = QPushButton('Apply Preset (Sync)')
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self._on_apply)

        self.btn_reset = QPushButton('Reset Effect')
        self.btn_reset.setProperty('ev_role', 'danger')
        self.btn_reset.setEnabled(False)
        self.btn_reset.clicked.connect(self._on_reset)

        btn_row.addWidget(self.btn_ensure_ready, 1)
        btn_row.addWidget(self.btn_apply_async, 2)
        btn_row.addWidget(self.btn_apply, 2)
        btn_row.addWidget(self.btn_reset, 1)
        return btn_row

    def _build_find_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName('panelCard')
        frame.setFrameShape(QFrame.StyledPanel)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(12, 10, 12, 10)
        inner.setSpacing(6)

        title = QLabel('FIND PRESET ID BY NAME')
        title.setProperty('ev_role', 'section-title')
        inner.addWidget(title)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.edit_find_name = QLineEdit()
        self.edit_find_name.setPlaceholderText('Exact preset name, e.g. Soft Light')
        self.edit_find_name.setEnabled(False)
        self.edit_find_name.returnPressed.connect(self._on_find_by_name)
        row.addWidget(self.edit_find_name, 1)
        self.btn_find = QPushButton('Find ID')
        self.btn_find.setEnabled(False)
        self.btn_find.clicked.connect(self._on_find_by_name)
        row.addWidget(self.btn_find)
        inner.addLayout(row)

        self.lbl_find_result = QLabel('Matches appear here and in the events log.')
        self.lbl_find_result.setProperty('ev_role', 'section-caption')
        self.lbl_find_result.setWordWrap(True)
        self.lbl_find_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        inner.addWidget(self.lbl_find_result)

        return frame

    def _build_log_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName('panelCard')
        frame.setFrameShape(QFrame.StyledPanel)
        frame.setMaximumHeight(150)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(12, 8, 12, 10)
        inner.setSpacing(6)

        head = QHBoxLayout()
        log_title = QLabel('EVENTS LOG')
        log_title.setProperty('ev_role', 'section-title')
        head.addWidget(log_title)
        head.addStretch()
        btn_clear = QPushButton('Clear')
        btn_clear.setProperty('ev_role', 'ghost')
        head.addWidget(btn_clear)
        inner.addLayout(head)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet(
            'font-family: Menlo, Monaco, Consolas, monospace; font-size: 12px; '
            'background-color: #0a0a0a; color: #d8d8d8; '
            'border: 1px solid rgba(255, 255, 255, 0.05); '
            'border-radius: 6px; padding: 6px;')
        btn_clear.clicked.connect(self.log_view.clear)
        inner.addWidget(self.log_view, 1)

        return frame

    def _apply_local_styles(self):
        self.setStyleSheet(
            self.styleSheet()
            + """
            QPushButton#modeReplaceBtn, QPushButton#modeOverlayBtn {
                padding: 4px 12px;
                border-radius: 5px;
                border: 1px solid rgba(255, 255, 255, 0.08);
                background: rgba(255, 255, 255, 0.04);
                color: rgba(243, 240, 232, 0.64);
                font-weight: 600;
            }
            QPushButton#modeReplaceBtn:checked {
                background: rgba(240, 197, 72, 0.22);
                border: 1px solid rgba(240, 197, 72, 0.65);
                color: #f4cd62;
                font-weight: 700;
            }
            QPushButton#modeOverlayBtn:checked {
                background: rgba(48, 131, 255, 0.25);
                border: 1px solid rgba(77, 150, 255, 0.80);
                color: #8cc0ff;
                font-weight: 700;
            }
            QLabel#stackEmptyPlaceholder {
                padding: 12px;
                border-radius: 6px;
                background: rgba(0, 0, 0, 0.22);
                border: 1px dashed rgba(255, 255, 255, 0.14);
                color: rgba(243, 240, 232, 0.56);
            }
            QListWidget#presetStackList {
                background: rgba(0, 0, 0, 0.34);
                border: 1px solid rgba(77, 150, 255, 0.35);
                border-radius: 6px;
                padding: 4px;
            }
            QListWidget#presetStackList::item {
                padding: 6px 10px;
                margin: 2px 0;
                border-radius: 4px;
                background: rgba(255, 255, 255, 0.05);
                color: #f3f0e8;
                font-weight: 600;
            }
            QListWidget#presetStackList::item:selected {
                background: rgba(48, 131, 255, 0.28);
                border: 1px solid rgba(77, 150, 255, 0.70);
            }
            QLabel#activeEffectsLabel {
                color: #8fd7a7;
                font-size: 11px;
                background: transparent;
            }
            """
        )

    # ----------------------------------------------------------- Helpers --

    def _log(self, msg: str):
        self.log_view.append(msg)
        logger.info(msg)

    # --------------------------------------------------- Connection ---

    def _set_stack_controls_enabled(self, enabled: bool):
        self.stack_list.setEnabled(enabled)
        self.btn_stack_add.setEnabled(enabled)
        self.btn_stack_up.setEnabled(enabled)
        self.btn_stack_down.setEnabled(enabled)
        self.btn_stack_remove.setEnabled(enabled)
        self.btn_stack_clear.setEnabled(enabled)
        self.btn_inspect_effects.setEnabled(enabled)

    def _on_connected(self):
        self._log('Connected')
        self.loader.set_enabled(True)
        self.preset_tree.set_enabled(True)
        self.image_table.set_enabled(True)
        self.btn_ensure_ready.setEnabled(True)
        self.btn_apply_async.setEnabled(True)
        self.btn_apply.setEnabled(True)
        self.btn_reset.setEnabled(True)
        self.edit_find_name.setEnabled(True)
        self.btn_find.setEnabled(True)
        self._set_stack_controls_enabled(True)
        self.loader.auto_load(max_images=0)
        self.preset_tree.refresh()
        self._update_plan_summary()

    def _on_disconnected(self):
        self._log('Disconnected')
        self._current_project_id = None
        self._last_async_image_ids.clear()
        self.loader.set_enabled(False)
        self.preset_tree.set_enabled(False)
        self.image_table.set_enabled(False)
        self.image_table.clear()
        self.btn_ensure_ready.setEnabled(False)
        self.btn_apply_async.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self.btn_reset.setEnabled(False)
        self.edit_find_name.setEnabled(False)
        self.btn_find.setEnabled(False)
        self._set_stack_controls_enabled(False)
        self.lbl_edit_status.setText('Active effects on selected image: -')
        self._update_plan_summary()

    def _on_connect_failed(self, reason: str):
        # Surface the real host-side rejection reason (e.g. 409 Conflict /
        # 403 Forbidden) in the UI log so users see more than just "Failed".
        self._log(f'Connect failed: {reason}')

    def _on_project_loaded(self, project_id: int, name: str):
        self._current_project_id = project_id
        self.image_table.set_project(project_id, name)
        self.lbl_edit_status.setText('Active effects on selected image: select an image row')

    def _on_image_selection_changed(self):
        self._update_plan_summary()
        if evoto.host.is_connected and self.image_table.selected_image_ids():
            self._inspect_selected_image_effects(silent=True)

    # ------------------------------------------------- Stack helpers ---

    def _current_mode(self) -> PresetApplyMode:
        if self.btn_mode_overlay.isChecked():
            return PresetApplyMode.OVERLAY
        return PresetApplyMode.REPLACE

    def _refresh_stack_labels(self):
        count = self.stack_list.count()
        for idx in range(count):
            item = self.stack_list.item(idx)
            suit_id = item.data(_STACK_ID_ROLE)
            name = item.data(_STACK_NAME_ROLE)
            item.setText(f'#{idx + 1}   {name}   ({suit_id})')
        self.stack_view_pages.setCurrentIndex(1 if count > 0 else 0)
        self._update_plan_summary()

    def _stack_entries(self) -> list[tuple[str, str]]:
        entries: list[tuple[str, str]] = []
        for idx in range(self.stack_list.count()):
            item = self.stack_list.item(idx)
            entries.append((
                str(item.data(_STACK_ID_ROLE)),
                str(item.data(_STACK_NAME_ROLE)),
            ))
        return entries

    def _update_plan_summary(self):
        mode = self._current_mode()
        is_overlay = mode == PresetApplyMode.OVERLAY
        mode_tag = 'OVERLAY' if is_overlay else 'REPLACE'
        stack = self._stack_entries()

        if stack:
            chain = '  ->  '.join(f'[{i + 1}] {name}' for i, (_, name) in enumerate(stack))
            prefix = 'Existing  ->  ' if is_overlay else 'Clear  ->  '
            self.lbl_plan.setText(
                f'Will apply ({mode_tag}, Stack x{len(stack)}):  {prefix}{chain}'
            )
            self.btn_apply_async.setText(f'Apply Stack ({len(stack)}) Async')
            self.btn_apply.setText(f'Apply Stack ({len(stack)}) Sync')
        else:
            ids = self.preset_tree.selected_preset_ids()
            names = self.preset_tree.selected_preset_names()
            if ids:
                name = names[0] if names else ids[0]
                verb = 'merges onto existing effects' if is_overlay else 'replaces existing effects'
                self.lbl_plan.setText(
                    f'Will apply ({mode_tag}, Single):  "{name}" ({ids[0]})  —  {verb}'
                )
            else:
                self.lbl_plan.setText(
                    f'Mode: {mode_tag}  —  select a preset on the left (or double-click to add to stack).'
                )
            label = 'Overlay' if is_overlay else 'Replace'
            self.btn_apply_async.setText(f'Apply {label} (Async)')
            self.btn_apply.setText(f'Apply {label} (Sync)')

        if is_overlay:
            self.lbl_plan.setStyleSheet(
                'padding: 8px 10px; border-radius: 6px; '
                'background: rgba(48, 131, 255, 0.14); '
                'border: 1px solid rgba(77, 150, 255, 0.55); '
                'color: #d6e8ff; font-weight: 600;'
            )
        else:
            self.lbl_plan.setStyleSheet(
                'padding: 8px 10px; border-radius: 6px; '
                'background: rgba(240, 197, 72, 0.12); '
                'border: 1px solid rgba(240, 197, 72, 0.45); '
                'color: #f8e3a1; font-weight: 600;'
            )

    def _add_preset_to_stack(self, suit_id: str, name: str):
        item = QListWidgetItem()
        item.setData(_STACK_ID_ROLE, suit_id)
        item.setData(_STACK_NAME_ROLE, name)
        self.stack_list.addItem(item)
        self._refresh_stack_labels()
        self.stack_list.setCurrentItem(item)
        self._log(f'Added "{name}" (id={suit_id}) to stack at #{self.stack_list.count()}')

    def _on_preset_double_clicked(self, item, _col: int):
        if not evoto.host.is_connected:
            return
        suit_id = item.data(0, Qt.UserRole)
        if suit_id is None:
            return
        name = item.data(0, Qt.UserRole + 1) or item.text(0)
        self._add_preset_to_stack(str(suit_id), str(name))

    def _on_stack_add(self):
        selected = self._selected_preset()
        if selected is None:
            return
        suit_id, name = selected
        self._add_preset_to_stack(suit_id, name)

    def _on_stack_move(self, delta: int):
        row = self.stack_list.currentRow()
        if row < 0:
            return
        target = row + delta
        if target < 0 or target >= self.stack_list.count():
            return
        item = self.stack_list.takeItem(row)
        self.stack_list.insertItem(target, item)
        self._refresh_stack_labels()
        self.stack_list.setCurrentRow(target)

    def _on_stack_remove(self):
        row = self.stack_list.currentRow()
        if row < 0:
            return
        self.stack_list.takeItem(row)
        self._refresh_stack_labels()

    def _on_stack_clear(self):
        self.stack_list.clear()
        self._refresh_stack_labels()
        self._log('Cleared preset stack')

    # --------------------------------------------- Preset operations ---

    def _selected_preset(self):
        ids = self.preset_tree.selected_preset_ids()
        if not ids:
            themed_message(self, 'Hint', 'Select a preset (not a category)')
            return None

        suit_id = ids[0]
        names = self.preset_tree.selected_preset_names()
        return suit_id, names[0] if names else suit_id

    def _resolve_target_presets(self) -> tuple[bool, list[tuple[str, str]]] | None:
        stack = self._stack_entries()
        if stack:
            return True, stack
        selected = self._selected_preset()
        if selected is None:
            return None
        return False, [selected]

    def _inspect_selected_image_effects(self, *, silent: bool = False, image_ids: list[int] | None = None):
        if self._current_project_id is None or not evoto.host.is_connected:
            return
        ids = image_ids if image_ids is not None else self.image_table.selected_image_ids()
        if not ids:
            if not silent:
                themed_message(self, 'Hint', 'Select an image row to inspect active effects')
            return
        target_id = ids[0]
        try:
            rows = evoto.edit.status(project_id=self._current_project_id, image_ids=[target_id])
        except Exception as exc:
            if not silent:
                self._log(f'Inspect effects failed for image {target_id}: {exc}')
            return
        if not rows:
            self.lbl_edit_status.setText(f'Active effects on image {target_id}: unavailable')
            return
        row = rows[0]
        active = [label for key, label in _EDIT_MODULE_LABELS if row.get(key)]
        summary = ', '.join(active) if active else 'None (Original)'
        self.lbl_edit_status.setText(f'Active effects on image {target_id}: {summary}')
        if not silent:
            self._log(f'Image {target_id} active modules: {summary}')

    def _async_callback(self, operation: str):
        def callback(result, status):
            self.async_result_received.emit(operation, result, status)

        return callback

    def _on_ensure_ready(self):
        resolved = self._resolve_target_presets()
        if resolved is None:
            return
        _, entries = resolved
        suit_ids = [sid for sid, _ in entries]
        summary = ', '.join(f'"{name}" ({sid})' for sid, name in entries)

        self._log(f'Ensuring {len(suit_ids)} preset(s) ready: {summary}')
        try:
            request_id = evoto.preset.ensure_ready_async(
                suit_ids=suit_ids,
                callback=self._async_callback('ensure_ready'),
            )
            self._log(f'Ensure-ready request queued: {request_id}')
        except Exception as exc:
            self._log(f'Failed to queue ensure-ready request: {exc}')

    def _on_apply_async(self):
        resolved = self._resolve_target_presets()
        if resolved is None:
            return
        use_stack, entries = resolved

        image_ids = self.image_table.selected_image_ids()
        if not image_ids:
            themed_message(self, 'Hint', 'Select one or more images in the table')
            return

        mode = self._current_mode()
        self._last_async_image_ids = list(image_ids)
        try:
            if use_stack:
                suit_ids = [sid for sid, _ in entries]
                summary = ' -> '.join(f'{name}({sid})' for sid, name in entries)
                self._log(
                    f'Applying stack [{summary}] asynchronously '
                    f'(mode={mode.value}) to {len(image_ids)} image(s): {image_ids}'
                )
                request_id = evoto.preset.apply_presets_async(
                    suit_ids=suit_ids,
                    imageIds=image_ids,
                    callback=self._async_callback('apply_async'),
                    mode=mode,
                )
            else:
                suit_id, name = entries[0]
                self._log(
                    f'Applying "{name}" asynchronously (mode={mode.value}) to '
                    f'{len(image_ids)} image(s): {image_ids}'
                )
                request_id = evoto.preset.apply_to_image_async(
                    suit_id=suit_id,
                    imageIds=image_ids,
                    callback=self._async_callback('apply_async'),
                    mode=mode,
                )
            self._log(f'Async apply request queued: {request_id}')
        except Exception as exc:
            self._log(f'Failed to queue async apply request: {exc}')

    def _on_async_result(self, operation: str, result, status):
        if not status.is_success:
            outcome = 'timed out' if status.is_timeout else 'failed'
            self._log(
                f'{operation} {outcome}: request={status.request_id}, '
                f'code={status.error_code}, message={status.error_message}'
            )
            return

        success = result.get('success', False)
        if operation == 'ensure_ready':
            ready_ids = result.get('readySuitIds', [])
            downloaded = result.get('downloaded', False)
            self._log(
                f'Preset ready: request={status.request_id}, '
                f'success={success}, suitIds={ready_ids}, '
                f'downloaded={downloaded}'
            )
            return

        count = result.get('appliedCount', 0)
        downloaded = result.get('downloaded', False)
        self._log(
            f'Async apply completed: request={status.request_id}, '
            f'success={success}, appliedCount={count}, '
            f'downloaded={downloaded}'
        )
        if self._last_async_image_ids:
            self._inspect_selected_image_effects(silent=False, image_ids=self._last_async_image_ids)

    def _on_apply(self):
        resolved = self._resolve_target_presets()
        if resolved is None:
            return
        use_stack, entries = resolved

        image_ids = self.image_table.selected_image_ids()
        if not image_ids:
            themed_message(self, 'Hint', 'Select one or more images in the table')
            return

        mode = self._current_mode()
        try:
            if use_stack:
                suit_ids = [sid for sid, _ in entries]
                summary = ' -> '.join(f'{name}({sid})' for sid, name in entries)
                self._log(
                    f'Applying stack [{summary}] synchronously '
                    f'(mode={mode.value}) to {len(image_ids)} image(s): {image_ids}'
                )
                result = evoto.preset.apply_presets(
                    suit_ids=suit_ids,
                    imageIds=image_ids,
                    mode=mode,
                )
            else:
                suit_id, name = entries[0]
                self._log(
                    f'Applying "{name}" synchronously (id={suit_id}, mode={mode.value}) to '
                    f'{len(image_ids)} image(s): {image_ids}'
                )
                result = evoto.preset.apply_to_image(
                    suit_id=suit_id,
                    imageIds=image_ids,
                    mode=mode,
                )
            success = result.get('success', False)
            count = result.get('appliedCount', 0)
            self._log(f'Apply completed: success={success}, appliedCount={count}')
            self._inspect_selected_image_effects(silent=False, image_ids=image_ids)
        except Exception as exc:
            self._log(f'Apply failed: {exc}')

    def _on_find_by_name(self):
        name = self.edit_find_name.text().strip()
        if not name:
            themed_message(self, 'Hint', 'Type a preset name to look up')
            return

        self._log(f'Looking up preset name "{name}"')
        try:
            matches = evoto.preset.find_by_name(name)
        except Exception as exc:
            # find_by_name raises ApiError 404 when no preset carries the name;
            # anything else is a real failure worth showing verbatim.
            code = getattr(exc, 'code', None)
            summary = (f'No preset named "{name}"' if code == 404
                       else f'Lookup failed: {exc}')
            self.lbl_find_result.setText(summary)
            self._log(summary)
            return

        for m in matches:
            self._log(
                f'  {m["name"]}({m["id"]}) in {m["className"]} [{m["classType"]}]'
            )
        if len(matches) == 1:
            summary = f'1 match, id = {matches[0]["id"]}'
        else:
            detail = ', '.join(f'{m["className"]} -> {m["id"]}' for m in matches)
            summary = f'{len(matches)} matches in different classes: {detail}'
        self.lbl_find_result.setText(summary)
        self._log(summary)

    def _on_reset(self):
        image_ids = self.image_table.selected_image_ids()
        if not image_ids:
            themed_message(self, 'Hint', 'Select one or more images in the table')
            return

        self._log(f'Resetting {len(image_ids)} image(s): {image_ids}')
        try:
            result = evoto.preset.reset(imageIds=image_ids)
            success = result.get('success', False)
            count = result.get('appliedCount', 0)
            self._log(f'Reset completed: success={success}, appliedCount={count}')
            self._inspect_selected_image_effects(silent=False, image_ids=image_ids)
        except Exception as exc:
            self._log(f'Reset failed: {exc}')

    def closeEvent(self, event):
        evoto.shutdown()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    window = PresetDemoWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
