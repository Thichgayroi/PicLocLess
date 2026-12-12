import os
from PyQt5 import uic
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QBrush, QColor, QPixmap
from PyQt5.QtWidgets import QFileDialog, QMainWindow, QTableWidgetItem

from process_core import IMAGE_EXTS, check_gps_status, format_size, gen_image_details


class App(QMainWindow):
    def __init__(self):
        super().__init__()
        uic.loadUi("./UI/main.ui", self)

        self.image_paths = []
        self.btn_Add.clicked.connect(self.Add_Picture)
        self.btn_SFolder.clicked.connect(self.select_folder)
        self.btn_CPath.clicked.connect(self.browse_save_folder)
        self.tableWidget.cellClicked.connect(self.on_table_row_selected)

    def make_status_item(self,text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignCenter)

        if text == "Skipped":
            item.setForeground(QBrush(QColor("#888888")))  # xám nhạt
        elif text == "Ready":
            item.setForeground(QBrush(QColor("#2E7D32")))  # xanh lá
        elif text == "GPS Removed":
            item.setForeground(QBrush(QColor("#1565C0")))  # xanh dương
        elif text.startswith("Error"):
            item.setForeground(QBrush(QColor("#C62828")))  # đỏ

        return item

    def _add_paths(self, candidate_paths):
        added_count = 0
        for path in candidate_paths:
            norm_path = os.path.normpath(path)
            if norm_path not in self.image_paths:
                self.image_paths.append(norm_path)
                added_count += 1

        if added_count > 0:
            self.refresh_table()
        self.label_7.setText(
            f"Loaded {len(self.image_paths)} images (+{added_count} new)"
        )

    def Add_Picture(self):
        file_filter = "Images (*.jpg *.jpeg *.png *.webp *.tif *.tiff);;All Files (*)"
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Images",
            "",
            file_filter,
        )
        if files:
            self._add_paths(files)

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select Image Folder",
            "",
        )
        if not folder:
            return

        found_files = []
        for root, _, files in os.walk(folder):
            for fname in files:
                if os.path.splitext(fname)[1].lower() in IMAGE_EXTS:
                    found_files.append(os.path.join(root, fname))

        self._add_paths(found_files)

    def browse_save_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select Save Folder",
            "",
        )
        if folder:
            self.lineEdit.setText(os.path.normpath(folder))

    def refresh_table(self):
        self.tableWidget.setRowCount(len(self.image_paths))
        for row, path in enumerate(self.image_paths):
            gps_status=check_gps_status(path)
            if gps_status == "N/A":
                status_text = "Error"
            elif gps_status == "No":
                status_text = "Skipped"
            else:
                status_text = "Ready"
            stt_item = QTableWidgetItem(str(row + 1))
            name_item = QTableWidgetItem(os.path.basename(path))
            name_item.setToolTip(path)

            try:
                size_text = format_size(os.path.getsize(path))
            except OSError:
                size_text = "--"

            size_item = QTableWidgetItem(size_text)
            gps_item = QTableWidgetItem(gps_status)

            status_item = self.make_status_item(status_text)
            self.tableWidget.setItem(row, 4, status_item)

            stt_item.setTextAlignment(Qt.AlignCenter)
            size_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            gps_item.setTextAlignment(Qt.AlignCenter)
            status_item.setTextAlignment(Qt.AlignCenter)

            self.tableWidget.setItem(row, 0, stt_item)
            self.tableWidget.setItem(row, 1, name_item)
            self.tableWidget.setItem(row, 2, size_item)
            self.tableWidget.setItem(row, 3, gps_item)
            self.tableWidget.setItem(row, 4, status_item)

    def on_table_row_selected(self, row):
        if row < 0 or row >= len(self.image_paths):
            return

        path = self.image_paths[row]
        details = gen_image_details(path)

        self.lbl_file.setText(f"File: {os.path.basename(path)}")

        pixmap = QPixmap(path)
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                self.lbl_preview.size(),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
            self.lbl_preview.setPixmap(scaled)
        else:
            self.lbl_preview.setText("Cannot load preview")

        gps_text = (
            f"Status:    {'GPS Found' if details['has_gps'] else 'No GPS'}\n"
            f"Latitude:  {details['vido']}\n"
            f"Longitude: {details['kinhdo']}\n"
            f"Device:    {details['device']}"
        )
        self.lbl_gps_details.setText(gps_text)