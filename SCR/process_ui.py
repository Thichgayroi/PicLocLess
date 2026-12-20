from collections import OrderedDict
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Optional

from PyQt5 import uic
from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFontMetrics, QPixmap
from PyQt5.QtWidgets import (
    QFileDialog,
    QHeaderView,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
)

from process_core import (
    collect_image_paths,
    filter_gps_entries,
    format_size,
    gen_image_details,
    strip_gps_from_image,
)


@dataclass
class ImageEntry:
    path: str
    key: str
    size_text: str
    gps_status: str = "--"
    status_text: str = "Pending"
    checkable: bool = False
    checked: bool = False


class ImageTableModel(QAbstractTableModel):
    HEADERS = ("STT", "File Name", "Size", "GPS Data", "Status")
    UNCHECKABLE_STATUSES = {"Skipped", "Removed", "GPS Removed"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries: list[ImageEntry] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            if 0 <= section < len(self.HEADERS):
                return self.HEADERS[section]
        return super().headerData(section, orientation, role)

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        if not index.isValid():
            return Qt.NoItemFlags
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == 0 and self.entries[index.row()].checkable:
            base |= Qt.ItemIsUserCheckable
        return base

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        row = index.row()
        col = index.column()

        if not (0 <= row < len(self.entries)):
            return None

        if not (0 <= col < 5):
            return None

        entry = self.entries[row]

        # Hiển thị dữ liệu
        if role == Qt.DisplayRole:
            if col == 0:
                return str(row + 1)
            elif col == 1:
                return os.path.basename(entry.path)
            elif col == 2:
                return entry.size_text
            elif col == 3:
                return entry.gps_status
            elif col == 4:
                return entry.status_text

        # Tooltip hiển thị đường dẫn đầy đủ
        elif role == Qt.ToolTipRole and col == 1:
            return entry.path

        # Checkbox
        elif role == Qt.CheckStateRole and col == 0:
            if not entry.checkable:
                return None

            return Qt.Checked if entry.checked else Qt.Unchecked

        # Căn chỉnh nội dung
        elif role == Qt.TextAlignmentRole:
            if col == 0:
                return int(Qt.AlignLeft | Qt.AlignVCenter)
            elif col == 2:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            elif col in (3, 4):
                return int(Qt.AlignCenter)

        # Màu chữ trạng thái
        elif role == Qt.ForegroundRole and col == 4:
            if entry.status_text == "Skipped":
                return QBrush(QColor("#888888"))

            elif entry.status_text == "Ready":
                return QBrush(QColor("#2E7D32"))

            elif entry.status_text in ("Removed", "GPS Removed"):
                return QBrush(QColor("#1565C0"))

            elif entry.status_text.startswith("Error"):
                return QBrush(QColor("#C62828"))

        return None

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:
        if not index.isValid() or role != Qt.CheckStateRole or index.column() != 0:
            return False
        entry = self.entries[index.row()]
        if not entry.checkable:
            entry.checked = False
            self.dataChanged.emit(index, index, [Qt.CheckStateRole])
            return False
        entry.checked = value == Qt.Checked
        self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        return True

    def append_entries(self, new_entries: list[ImageEntry]):
        if not new_entries:
            return
        start = len(self.entries)
        end = start + len(new_entries) - 1
        self.beginInsertRows(QModelIndex(), start, end)
        self.entries.extend(new_entries)
        self.endInsertRows()

    def update_details(self, row: int, details: Optional[dict], auto_check_gps: bool = False):
            if row < 0 or row >= len(self.entries):
                return
            entry = self.entries[row]
            if details is None:
                entry.gps_status, entry.status_text, entry.checkable, entry.checked = (
                    "N/A", "Error", False, False
                )
            elif details.get("has_gps"):
                entry.gps_status, entry.status_text, entry.checkable, entry.checked = (
                    "Yes", "Ready", True, auto_check_gps
                )
            else:
                entry.gps_status, entry.status_text, entry.checkable, entry.checked = (
                    "No", "Skipped", False, False
                )
            self.dataChanged.emit(self.index(row, 0), self.index(row, 4))

    def update_strip_result(
        self, row: int, gps_status: str, status_text: str, has_gps_after: bool
    ):
        if row < 0 or row >= len(self.entries):
            return
        entry = self.entries[row]
        entry.gps_status = gps_status
        entry.status_text = status_text
        blocked = status_text in self.UNCHECKABLE_STATUSES or status_text.startswith(
            "Error")
        entry.checkable = (not blocked) and has_gps_after
        if not entry.checkable:
            entry.checked = False
        self.dataChanged.emit(self.index(row, 0), self.index(row, 4))

    def set_all_checks(self, checked: bool):
        if not self.entries:
            return
        for entry in self.entries:
            entry.checked = bool(checked and entry.checkable)
        self.dataChanged.emit(
            self.index(0, 0),
            self.index(len(self.entries) - 1, 0),
            [Qt.CheckStateRole],
        )

    def checked_rows(self) -> list[int]:
        return [i for i, e in enumerate(self.entries) if e.checked and e.checkable]


class StripWorker(QObject):
    progress = pyqtSignal(int, int, str)
    item_done = pyqtSignal(int, str, str, bool)
    finished = pyqtSignal(int, int, int, int, str)

    def __init__(
        self,
        targets: list[tuple[int, str]],
        skipped_count: int,
        delete_gps_only: bool,
        backup: bool,
        backup_dir: str = "",
    ):
        super().__init__()
        self.targets = targets
        self.skipped_count = skipped_count
        self.delete_gps_only = delete_gps_only
        self.backup = backup
        self.backup_dir = backup_dir

    def run(self):
        total = len(self.targets)
        ok_count = 0
        backup_error_count = 0

        for idx, (row, path) in enumerate(self.targets, start=1):
            ok, status_text, in_place = strip_gps_from_image(
                src_path=path,
                delete_gps_only=self.delete_gps_only,
                backup=self.backup,
                backup_dir=self.backup_dir,
            )
            if ok:
                ok_count += 1
                self.item_done.emit(row, "No", status_text, in_place)
            else:
                if status_text.startswith("Error: Backup"):
                    backup_error_count += 1
                self.item_done.emit(row, "N/A", status_text, False)

            self.progress.emit(idx, total, os.path.basename(path))

        self.finished.emit(
            ok_count,
            total,
            self.skipped_count,
            backup_error_count,
            self.backup_dir if self.backup else "",
        )


class App(QMainWindow):
    _PREVIEW_CACHE_LIMIT = 24

    def __init__(self):
        super().__init__()
        ui_path = self._resolve_ui_path()
        uic.loadUi(str(ui_path), self)

        self.image_paths: list[str] = []
        self.lineEdit_bakupPath.setText(self._default_backup_folder())
        self._image_path_keys: set[str] = set()
        self._details_cache: dict[str, tuple[float, dict]] = {}
        self._preview_cache: OrderedDict[tuple[str,
            int, int], QPixmap] = OrderedDict()
        self._current_preview_path: Optional[str] = None
        self._pending_preview_row: Optional[int] = None
        self._worker_thread: Optional[QThread] = None
        self._worker: Optional[StripWorker] = None
        self._closing = False

        self.table_model = ImageTableModel(self)
        self.tableView.setModel(self.table_model)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(60)
        self._preview_timer.timeout.connect(self._apply_pending_preview)

        self._setup_ui_constraints()
        self._connect_signals()

    @staticmethod
    def _resolve_ui_path() -> Path:
        here = Path(__file__).resolve().parent
        candidates = [
            here.parent / "UI" / "main.ui",
            here / "UI" / "main.ui",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return candidates[0]

    @staticmethod
    def _cache_key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    def _setup_ui_constraints(self):
        self.lbl_preview.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lbl_preview.setFixedHeight(210)
        self.lbl_preview.setScaledContents(False)
        self.lbl_preview.setAlignment(Qt.AlignCenter)

        self.lbl_file.setMinimumWidth(0)
        self.lbl_file.setWordWrap(False)
        self.lbl_file.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.grpGpsDetails.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lbl_gps_details.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed)

        header = self.tableView.horizontalHeader()
        header.setStretchLastSection(False)
        self.tableView.setColumnWidth(0, 56)
        self.tableView.setColumnWidth(1, 220)
        self.tableView.setColumnWidth(2, 85)
        self.tableView.setColumnWidth(3, 75)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(4, QHeaderView.Stretch)

    def _connect_signals(self):
        self.btn_Add.clicked.connect(self.Add_Picture)
        self.btn_SFolder.clicked.connect(self.select_folder)
        self.btn_CPath.clicked.connect(self.browse_save_folder)
        self.tableView.clicked.connect(
            lambda idx: self.on_table_row_selected(idx.row()))
        if self.tableView.selectionModel() is not None:
            self.tableView.selectionModel().currentRowChanged.connect(
                lambda cur, _: self.on_table_row_selected(cur.row())
            )
        self.btn_DelGPSsele.clicked.connect(self.delete_gps_selected)
        self.btn_DelGPSall.clicked.connect(self.delete_gps_all)
        self.btn_CheckAll.clicked.connect(
            lambda: self.table_model.set_all_checks(True))
        self.btn_UncheckAll.clicked.connect(
            lambda: self.table_model.set_all_checks(False))
        self.mainSplitter.splitterMoved.connect(
            lambda *_: QTimer.singleShot(0, self._refresh_current_preview)
        )

    def _set_busy(self, busy: bool):
        for widget in (
            self.btn_Add,
            self.btn_SFolder,
            self.btn_CPath,
            self.btn_CheckAll,
            self.btn_UncheckAll,
            self.btn_DelGPSsele,
            self.btn_DelGPSall,
            self.ckbox_delOnly,
            self.ckbox_backup,
        ):
            widget.setEnabled(not busy)

    def _get_cached_details(self, path: str, force_refresh: bool = False) -> Optional[dict]:
        key = self._cache_key(path)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            self._details_cache.pop(key, None)
            return None

        cached = self._details_cache.get(key)
        if not force_refresh and cached is not None and cached[0] == mtime:
            return cached[1]

        details = gen_image_details(path)
        self._details_cache[key] = (mtime, details)
        return details

    def _mark_cache_gps_removed(self, path: str) -> None:
        key = self._cache_key(path)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            self._details_cache.pop(key, None)
            return

        prev = self._details_cache.get(key)
        device = prev[1].get("device", "--") if prev else "--"
        cleared = {
            "has_gps": False,
            "vido": "--",
            "kinhdo": "--",
            "lat": None,
            "lon": None,
            "device": device,
        }
        self._details_cache[key] = (mtime, cleared)

    def _invalidate_preview_cache_for_path(self, path: str) -> None:
        key = self._cache_key(path)
        for k in [k for k in self._preview_cache if k[0] == key]:
            self._preview_cache.pop(k, None)

    def _add_paths(self, candidate_paths):
        new_entries: list[ImageEntry] = []
        for path in candidate_paths:
            norm_path = os.path.normpath(path)
            key = self._cache_key(norm_path)
            if key in self._image_path_keys:
                continue
            self._image_path_keys.add(key)
            self.image_paths.append(norm_path)
            try:
                size_text = format_size(os.path.getsize(norm_path))
            except OSError:
                size_text = "--"
            new_entries.append(ImageEntry(
                path=norm_path, key=key, size_text=size_text))

        added_count = len(new_entries)
        if added_count > 0:
            start_row = len(self.table_model.entries)
            self.table_model.append_entries(new_entries)
            for offset, entry in enumerate(new_entries):
                row = start_row + offset
                details = self._get_cached_details(entry.path)
                self.table_model.update_details(row, details)

        self.label_7.setText(
            f"Loaded {len(self.image_paths)} images (+{added_count} new)")

    def Add_Picture(self):
        file_filter = "Images (*.jpg *.jpeg *.png *.webp *.tif *.tiff);;All Files (*)"
        files, _ = QFileDialog.getOpenFileNames(
            self, "Select Images", "", file_filter)
        if files:
            self._add_paths(files)

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select Image Folder", "")
        if folder:
            self._add_paths(collect_image_paths(folder))

    def _default_backup_folder(self) -> str:
        here = Path(__file__).resolve().parent
        return os.path.normpath(str((here.parent / "backup").resolve()))


    def browse_save_folder(self):
        current_dir = self.lineEdit_bakupPath.text().strip()
        start_dir = current_dir if current_dir and os.path.isdir(current_dir) else self._default_backup_folder()
        folder = QFileDialog.getExistingDirectory(self, "Select Save Folder", start_dir)
        if folder:
            self.lineEdit_bakupPath.setText(os.path.normpath(folder))


    def _set_elided_file_label(self, path: str):
        avail_w = max(60, self.lbl_file.width() - 8)
        metrics = QFontMetrics(self.lbl_file.font())
        self.lbl_file.setText(
            metrics.elidedText(
                f"File: {os.path.basename(path)}", Qt.ElideMiddle, avail_w)
        )
        self.lbl_file.setToolTip(path)

    def _render_preview(self, path: str):
        self._set_elided_file_label(path)
        self.lbl_preview.clear()

        rect = self.lbl_preview.contentsRect()
        target_w = max(120, rect.width() - 4)
        target_h = max(100, min(rect.height() - 4, 206))
        cache_key = (self._cache_key(path), target_w, target_h)

        scaled = self._preview_cache.get(cache_key)
        if scaled is not None:
            self._preview_cache.move_to_end(cache_key)
            self.lbl_preview.setPixmap(scaled)
            return

        pixmap = QPixmap(path)
        if pixmap.isNull():
            self.lbl_preview.setText("Cannot load preview")
            return

        scaled = pixmap.scaled(
            target_w, target_h, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self._preview_cache[cache_key] = scaled
        if len(self._preview_cache) > self._PREVIEW_CACHE_LIMIT:
            self._preview_cache.popitem(last=False)
        self.lbl_preview.setPixmap(scaled)

    def _refresh_current_preview(self):
        if self._closing or not self._current_preview_path:
            return
        self._render_preview(self._current_preview_path)

    def on_table_row_selected(self, row: int):
        if self._closing or row < 0 or row >= len(self.table_model.entries):
            return
        self._pending_preview_row = row
        self._preview_timer.start()

    def _apply_pending_preview(self):
        if self._closing:
            return
        row = self._pending_preview_row
        if row is None or row < 0 or row >= len(self.table_model.entries):
            return

        path = self.table_model.entries[row].path
        self._current_preview_path = path
        details = self._get_cached_details(path) or {
            "has_gps": False,
            "vido": "--",
            "kinhdo": "--",
            "device": "--",
        }

        self._render_preview(path)
        self.lbl_gps_details.setText(
            f"Status:    {'GPS Found' if details['has_gps'] else 'No GPS'}\n"
            f"Latitude:  {details['vido']}\n"
            f"Longitude: {details['kinhdo']}\n"
            f"Device:    {details['device']}"
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._closing:
            QTimer.singleShot(0, self._refresh_current_preview)

    def closeEvent(self, event):
        self._closing = True
        self._preview_timer.stop()
        if self._worker_thread is not None and self._worker_thread.isRunning():
            if self._worker is not None:
                try:
                    self._worker.item_done.disconnect(self._on_worker_item_done)
                    self._worker.progress.disconnect(self._on_worker_progress)
                    self._worker.finished.disconnect()
                except (TypeError, RuntimeError):
                    pass
            self._worker_thread.quit()
            self._worker_thread.wait(2000)
        super().closeEvent(event)


    def _collect_entries(self, rows: list[int]) -> list[tuple[int, str, str]]:
        entries = []
        total = len(self.table_model.entries)
        for row in sorted(set(rows)):
            if 0 <= row < total:
                entry = self.table_model.entries[row]
                entries.append((row, entry.path, entry.status_text))
        return entries

    def _start_strip_job(self, rows: list[int]):
        if self._closing or self._worker_thread is not None:
            return
        if not rows:
            QMessageBox.information(self, "Info", "No images selected.")
            return

        entries = self._collect_entries(rows)
        targets, skipped_count = filter_gps_entries(
            entries, self._get_cached_details)

        if not targets:
            self.progressBar.setRange(0, 1)
            self.progressBar.setValue(1)
            self.label_7.setText(
                f"Skipped all ({skipped_count} images had no GPS)")
            QMessageBox.information(
                self, "Info", "No images with GPS to process.")
            return

        backup_enabled = hasattr(self, "ckbox_backup") and self.ckbox_backup.isChecked()
        backup_dir = (
            self.lineEdit_bakupPath.text().strip() or self._default_backup_folder()
            if backup_enabled
            else ""
        )

        self._set_busy(True)
        self.progressBar.setRange(0, len(targets))
        self.progressBar.setValue(0)

        self._worker_thread = QThread(self)
        self._worker = StripWorker(
            targets=targets,
            skipped_count=skipped_count,
            delete_gps_only=self.ckbox_delOnly.isChecked(),
            backup=backup_enabled,
            backup_dir=backup_dir,
        )
        self._worker.moveToThread(self._worker_thread)

        self._worker_thread.started.connect(self._worker.run)
        self._worker.item_done.connect(self._on_worker_item_done)
        self._worker.progress.connect(self._on_worker_progress)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.finished.connect(self._worker_thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker_thread.finished.connect(self._cleanup_worker_thread)

        self._worker_thread.start()

    def _on_worker_item_done(
        self, row: int, gps_status: str, status_text: str, in_place: bool
    ):
        if self._closing or row < 0 or row >= len(self.table_model.entries):
            return
        entry = self.table_model.entries[row]
        path = entry.path
        gps_removed_in_place = in_place and status_text == "GPS Removed"
        if gps_removed_in_place:
            self._mark_cache_gps_removed(path)
            self._invalidate_preview_cache_for_path(path)
        self.table_model.update_strip_result(
            row, gps_status, status_text, has_gps_after=not gps_removed_in_place
        )
        if (
            self._current_preview_path is not None
            and self._cache_key(path) == self._cache_key(self._current_preview_path)
        ):
            self._pending_preview_row = row
            self._apply_pending_preview()


    def _on_worker_progress(self, current: int, total: int, filename: str):
        if self._closing:
            return
        self.progressBar.setValue(current)
        self.label_7.setText(f"Processing {current}/{total}: {filename}")

    def _on_worker_finished(
        self,
        ok_count: int,
        total: int,
        skipped_count: int,
        backup_error_count: int,
        backup_dir: str,
    ):
        if self._closing:
            return
        self._set_busy(False)

        msg = f"Done: {ok_count}/{total} cleaned, {skipped_count} skipped"
        if backup_error_count > 0:
            msg += f" | cannot create backup folder ({backup_error_count})"
        if backup_dir:
            self.label_7.setToolTip(f"Backup folder: {backup_dir}")

        self.label_7.setText(msg)

        if backup_error_count > 0:
            QMessageBox.warning(
                self,
                "Backup Warning",
                f"Cannot create backup folder ({backup_error_count} file(s) failed).\n"
                f"Path: {backup_dir or '(default)'}",
            )


    def _cleanup_worker_thread(self):
        if self._worker_thread is not None:
            self._worker_thread.deleteLater()
            self._worker_thread = None
        self._worker = None

    def delete_gps_selected(self):
        checked_rows = self.table_model.checked_rows()
        if not checked_rows:
            QMessageBox.information(self, "Info", "No images checked.")
            return
        self._start_strip_job(checked_rows)

    def delete_gps_all(self):
        total = len(self.table_model.entries)
        if total == 0:
            return
        entries = self._collect_entries(list(range(total)))
        ready_entries, _ = filter_gps_entries(
            entries, self._get_cached_details)
        if not ready_entries:
            QMessageBox.information(self, "Info", "No images with GPS found.")
            return

        confirm = QMessageBox.question(
            self,
            "Confirm",
            f"Remove GPS metadata from {len(ready_entries)} image(s)?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if confirm == QMessageBox.Yes:
            self._start_strip_job([row for row, _ in ready_entries])
