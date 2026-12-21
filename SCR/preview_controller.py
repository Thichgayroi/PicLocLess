from collections import OrderedDict
import os
from typing import Callable, Optional

from PyQt5.QtCore import QObject, QTimer, Qt
from PyQt5.QtGui import QFontMetrics, QPixmap


class PreviewController(QObject):
    """Quản lý debounce, LRU cache QPixmap, elide tên file và hiển thị chi tiết GPS."""

    def __init__(
        self,
        lbl_file,
        lbl_preview,
        lbl_gps_details,
        cache_key_fn: Callable[[str], str],
        details_loader: Callable[[str], Optional[dict]],
        cache_limit: int = 24,
        parent=None,
    ):
        super().__init__(parent)
        self.lbl_file = lbl_file
        self.lbl_preview = lbl_preview
        self.lbl_gps_details = lbl_gps_details
        self._cache_key = cache_key_fn
        self._get_details = details_loader
        self._cache_limit = cache_limit

        self._preview_cache: OrderedDict[tuple[str, int, int], QPixmap] = OrderedDict()
        self._current_path: Optional[str] = None
        self._pending_path: Optional[str] = None
        self._disabled = False

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._apply_pending)

    @property
    def current_path(self) -> Optional[str]:
        return self._current_path

    def schedule(self, path: str) -> None:
        if self._disabled:
            return
        self._pending_path = path
        self._timer.start()

    def render_now(self, path: str) -> None:
        if self._disabled:
            return
        self._pending_path = path
        self._apply_pending()

    def refresh(self) -> None:
        if not self._disabled and self._current_path:
            self._render_pixmap(self._current_path)

    def invalidate(self, path: str) -> None:
        key = self._cache_key(path)
        for cache_key in [k for k in self._preview_cache if k[0] == key]:
            self._preview_cache.pop(cache_key, None)

    def shutdown(self) -> None:
        self._disabled = True
        self._timer.stop()

    def _apply_pending(self) -> None:
            if self._disabled or not self._pending_path:
                return
            path = self._pending_path
            self._current_path = path
            details = self._get_details(path) or {}
            has_gps = bool(details.get("has_gps", False))
            vido = details.get("vido", "--")
            kinhdo = details.get("kinhdo", "--")
            device = details.get("device", "--")

            self._render_pixmap(path)
            self.lbl_gps_details.setText(
                f"Status:    {'GPS Found' if has_gps else 'No GPS'}\n"
                f"Latitude:  {vido}\n"
                f"Longitude: {kinhdo}\n"
                f"Device:    {device}"
            )

    def _set_elided_file_label(self, path: str) -> None:
        avail_w = max(60, self.lbl_file.width() - 8)
        metrics = QFontMetrics(self.lbl_file.font())
        self.lbl_file.setText(
            metrics.elidedText(f"File: {os.path.basename(path)}", Qt.ElideMiddle, avail_w)
        )
        self.lbl_file.setToolTip(path)

    def _render_pixmap(self, path: str) -> None:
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
        if len(self._preview_cache) > self._cache_limit:
            self._preview_cache.popitem(last=False)
        self.lbl_preview.setPixmap(scaled)