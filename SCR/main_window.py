from dataclasses import dataclass
import os
from pathlib import Path
import sys
from typing import Optional

from PyQt5 import uic
from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QIcon
from PyQt5.QtWidgets import (
    QFileDialog,
    QHeaderView,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
)

from preview_controller import PreviewController
from process_core import (
    collect_image_paths,
    filter_gps_entries,
    format_size,
    gen_image_details,
    strip_gps_from_image,
)
from strip_coordinator import MetadataCache, StripCoordinator, compute_post_strip_state


def _runtime_base_dir() -> Path:
    """Thư mục gốc khi chạy bản build PyInstaller hoặc chạy dev."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def _app_data_dir() -> Path:
    """Thư mục lưu dữ liệu ghi ra đĩa (backup) khi chạy .exe."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class UiBindings:
    status_label: object
    backup_path_edit: object
    btn_delete_selected: object
    btn_delete_all: object
    chk_delete_gps_only: object
    chk_backup: object

    @classmethod
    def from_window(cls, win: QMainWindow) -> "UiBindings":
        required = {
            "label_7": "status_label",
            "lineEdit_bakupPath": "backup_path_edit",
            "btn_DelGPSsele": "btn_delete_selected",
            "btn_DelGPSall": "btn_delete_all",
            "ckbox_delOnly": "chk_delete_gps_only",
            "ckbox_backup": "chk_backup",
        }
        missing = [name for name in required if not hasattr(win, name)]
        if missing:
            raise RuntimeError(
                f"main.ui thiếu widget bắt buộc: {', '.join(missing)}")
        return cls(
            status_label=win.label_7,
            backup_path_edit=win.lineEdit_bakupPath,
            btn_delete_selected=win.btn_DelGPSsele,
            btn_delete_all=win.btn_DelGPSall,
            chk_delete_gps_only=win.ckbox_delOnly,
            chk_backup=win.ckbox_backup,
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
        if not (0 <= row < len(self.entries)) or not (0 <= col < 5):
            return None

        entry = self.entries[row]

        if role == Qt.DisplayRole:
            if col == 0:
                return str(row + 1)
            if col == 1:
                return os.path.basename(entry.path)
            if col == 2:
                return entry.size_text
            if col == 3:
                return entry.gps_status
            if col == 4:
                return entry.status_text

        elif role == Qt.ToolTipRole and col == 1:
            return entry.path

        elif role == Qt.CheckStateRole and col == 0:
            if not entry.checkable:
                return None
            return Qt.Checked if entry.checked else Qt.Unchecked

        elif role == Qt.TextAlignmentRole:
            if col == 0:
                return int(Qt.AlignLeft | Qt.AlignVCenter)
            if col == 2:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            if col in (3, 4):
                return int(Qt.AlignCenter)

        elif role == Qt.ForegroundRole and col == 4:
            if entry.status_text == "Skipped":
                return QBrush(QColor("#888888"))
            if entry.status_text == "Ready":
                return QBrush(QColor("#2E7D32"))
            if entry.status_text in ("Removed", "GPS Removed"):
                return QBrush(QColor("#1565C0"))
            if entry.status_text.startswith("Error"):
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

        icon_path = self._resolve_icon_path()
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.ui = UiBindings.from_window(self)

        self.image_paths: list[str] = []
        self._image_path_keys: set[str] = set()
        self._metadata_cache = MetadataCache()
        self._worker_thread: Optional[QThread] = None
        self._worker: Optional[StripWorker] = None
        self._closing = False

        self.ui.backup_path_edit.setText(self._default_backup_folder())
        self.strip_coord = StripCoordinator(
            default_backup_dir=self._default_backup_folder(),
            filter_fn=lambda entries: filter_gps_entries(
                entries, self._get_cached_details),
        )

        self.table_model = ImageTableModel(self)
        self.tableView.setModel(self.table_model)

        self.preview = PreviewController(
            lbl_file=self.lbl_file,
            lbl_preview=self.lbl_preview,
            lbl_gps_details=self.lbl_gps_details,
            cache_key_fn=MetadataCache.norm_key,
            details_loader=self._get_cached_details,
            cache_limit=self._PREVIEW_CACHE_LIMIT,
            parent=self,
        )

        self._setup_ui_constraints()
        self._connect_signals()

    @staticmethod
    def _resolve_ui_path() -> Path:
        base = _runtime_base_dir()
        here = Path(__file__).resolve().parent
        candidates = [
            base / "UI" / "main.ui",
            here.parent / "UI" / "main.ui",
            here / "UI" / "main.ui",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return candidates[0]

    @staticmethod
    def _resolve_icon_path() -> Path:
        base = _runtime_base_dir()
        here = Path(__file__).resolve().parent
        candidates = [
            base / "UI" / "icon.ico",
            here.parent / "UI" / "icon.ico",
            here / "UI" / "icon.ico",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return candidates[0]

    def _default_backup_folder(self) -> str:
        return os.path.normpath(str((_app_data_dir() / "backup").resolve()))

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
        self.ui.btn_delete_selected.clicked.connect(self.delete_gps_selected)
        self.ui.btn_delete_all.clicked.connect(self.delete_gps_all)
        self.btn_CheckAll.clicked.connect(
            lambda: self.table_model.set_all_checks(True))
        self.btn_UncheckAll.clicked.connect(
            lambda: self.table_model.set_all_checks(False))
        self.mainSplitter.splitterMoved.connect(
            lambda *_: QTimer.singleShot(0, self.preview.refresh)
        )

    def _set_busy(self, busy: bool):
        for widget in (
            self.btn_Add,
            self.btn_SFolder,
            self.btn_CPath,
            self.btn_CheckAll,
            self.btn_UncheckAll,
            self.ui.btn_delete_selected,
            self.ui.btn_delete_all,
            self.ui.chk_delete_gps_only,
            self.ui.chk_backup,
        ):
            widget.setEnabled(not busy)

    def _get_cached_details(self, path: str, force_refresh: bool = False) -> Optional[dict]:
        return self._metadata_cache.get(path, gen_image_details, force_refresh=force_refresh)

    def _add_paths(self, candidate_paths):
        new_entries: list[ImageEntry] = []
        for path in candidate_paths:
            norm_path = os.path.normpath(path)
            key = MetadataCache.norm_key(norm_path)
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

        self.ui.status_label.setText(
            f"Loaded {len(self.image_paths)} images (+{added_count} new)"
        )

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

    def browse_save_folder(self):
        current_dir = self.ui.backup_path_edit.text().strip()
        start_dir = (
            current_dir
            if current_dir and os.path.isdir(current_dir)
            else self._default_backup_folder()
        )
        folder = QFileDialog.getExistingDirectory(
            self, "Select Save Folder", start_dir)
        if folder:
            self.ui.backup_path_edit.setText(os.path.normpath(folder))

    def on_table_row_selected(self, row: int):
        if self._closing or row < 0 or row >= len(self.table_model.entries):
            return
        self.preview.schedule(self.table_model.entries[row].path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._closing:
            QTimer.singleShot(0, self.preview.refresh)

    def closeEvent(self, event):
        self._closing = True
        self.preview.shutdown()
        if self._worker_thread is not None and self._worker_thread.isRunning():
            if self._worker is not None:
                try:
                    self._worker.item_done.disconnect(
                        self._on_worker_item_done)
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
        job = self.strip_coord.build_config(
            entries=entries,
            delete_gps_only=self.ui.chk_delete_gps_only.isChecked(),
            backup_enabled=self.ui.chk_backup.isChecked(),
            raw_backup_dir=self.ui.backup_path_edit.text(),
        )

        if not job.targets:
            self.progressBar.setRange(0, 1)
            self.progressBar.setValue(1)
            self.ui.status_label.setText(
                f"Skipped all ({job.skipped_count} images had no GPS)")
            QMessageBox.information(
                self, "Info", "No images with GPS to process.")
            return

        self._set_busy(True)
        self.progressBar.setRange(0, len(job.targets))
        self.progressBar.setValue(0)

        self._worker_thread = QThread(self)
        self._worker = StripWorker(
            targets=job.targets,
            skipped_count=job.skipped_count,
            delete_gps_only=job.delete_gps_only,
            backup=job.backup_enabled,
            backup_dir=job.backup_dir,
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
        ok = not status_text.startswith("Error")
        normalized_gps, has_gps_after = compute_post_strip_state(
            ok, status_text, in_place)

        if ok and in_place and status_text == "GPS Removed":
            self._metadata_cache.mark_gps_removed(path)
        elif ok:
            self._metadata_cache.invalidate(path)

        self.preview.invalidate(path)
        self.table_model.update_strip_result(
            row,
            normalized_gps if ok else gps_status,
            status_text,
            has_gps_after=has_gps_after,
        )

        if (
            self.preview.current_path is not None
            and MetadataCache.norm_key(path) == MetadataCache.norm_key(self.preview.current_path)
        ):
            self.preview.render_now(path)

    def _on_worker_progress(self, current: int, total: int, filename: str):
        if self._closing:
            return
        self.progressBar.setValue(current)
        self.ui.status_label.setText(
            f"Processing {current}/{total}: {filename}")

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

        msg = self.strip_coord.format_summary(
            ok_count, total, skipped_count, backup_error_count
        )
        if backup_dir:
            self.ui.status_label.setToolTip(f"Backup folder: {backup_dir}")
        self.ui.status_label.setText(msg)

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