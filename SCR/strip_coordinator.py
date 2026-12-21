from dataclasses import dataclass
import os
from typing import Callable, Optional


@dataclass(frozen=True)
class FileFingerprint:
    mtime_ns: int
    size: int


@dataclass
class StripJobConfig:
    targets: list[tuple[int, str]]
    skipped_count: int
    delete_gps_only: bool
    backup_enabled: bool
    backup_dir: str


class MetadataCache:
    """Cache metadata ảnh theo fingerprint (mtime_ns, size), không phụ thuộc Qt."""

    def __init__(self):
        self._details: dict[str, tuple[FileFingerprint, dict]] = {}

    @staticmethod
    def norm_key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    @staticmethod
    def fingerprint(path: str) -> Optional[FileFingerprint]:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return FileFingerprint(mtime_ns=st.st_mtime_ns, size=st.st_size)

    def get(
        self,
        path: str,
        loader: Callable[[str], Optional[dict]],
        force_refresh: bool = False,
    ) -> Optional[dict]:
        key = self.norm_key(path)
        fp = self.fingerprint(path)
        if fp is None:
            self._details.pop(key, None)
            return None

        cached = self._details.get(key)
        if not force_refresh and cached is not None and cached[0] == fp:
            return cached[1]

        details = loader(path)
        if details is not None:
            self._details[key] = (fp, details)
        return details

    def mark_gps_removed(self, path: str) -> None:
        key = self.norm_key(path)
        fp = self.fingerprint(path)
        if fp is None:
            self._details.pop(key, None)
            return

        prev = self._details.get(key)
        device = prev[1].get("device", "--") if prev else "--"
        self._details[key] = (
            fp,
            {
                "has_gps": False,
                "vido": "--",
                "kinhdo": "--",
                "lat": None,
                "lon": None,
                "device": device,
            },
        )

    def invalidate(self, path: str) -> None:
        self._details.pop(self.norm_key(path), None)


def compute_post_strip_state(ok: bool, status_text: str, in_place: bool) -> tuple[str, bool]:
    """Trả về (gps_status, has_gps_after) sau khi strip."""
    if not ok:
        return "N/A", False
    if status_text == "GPS Removed" and in_place:
        return "No", False
    return "No", False


class StripCoordinator:
    def __init__(
        self,
        default_backup_dir: str,
        filter_fn: Callable[[list[tuple[int, str, str]]], tuple[list[tuple[int, str]], int]],
    ):
        self.default_backup_dir = os.path.normpath(default_backup_dir)
        self._filter_gps_entries = filter_fn

    def build_config(
        self,
        entries: list[tuple[int, str, str]],
        delete_gps_only: bool,
        backup_enabled: bool,
        raw_backup_dir: str,
    ) -> StripJobConfig:
        targets, skipped = self._filter_gps_entries(entries)
        backup_dir = ""
        if backup_enabled:
            cleaned = raw_backup_dir.strip()
            backup_dir = os.path.normpath(cleaned or self.default_backup_dir)
        return StripJobConfig(
            targets=targets,
            skipped_count=skipped,
            delete_gps_only=delete_gps_only,
            backup_enabled=backup_enabled,
            backup_dir=backup_dir,
        )

    @staticmethod
    def format_summary(
        ok_count: int, total: int, skipped_count: int, backup_error_count: int
    ) -> str:
        msg = f"Done: {ok_count}/{total} cleaned, {skipped_count} skipped"
        if backup_error_count > 0:
            msg += f" | cannot create backup folder ({backup_error_count})"
        return msg