import os
import shutil
import tempfile
from typing import Callable, Optional

import piexif
from PIL import ExifTags, Image

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
EXIF_EXTS = {".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
JPEG_EXTS = {".jpg", ".jpeg"}
WEBP_EXTS = {".webp"}
TIFF_EXTS = {".tif", ".tiff"}

_PIL_FMT_MAP = {
    ".png": "PNG",
    ".webp": "WEBP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
}

_PIEXIF_FALLBACK_ERRORS = (
    piexif.InvalidImageDataError,
    ValueError,
    KeyError,
    OSError,
)


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def clean_exif(val) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore").replace("\x00", "").strip()
    return str(val).replace("\x00", "").strip()


def format_device(make_raw, model_raw) -> str:
    make = " ".join(clean_exif(make_raw).split())
    model = " ".join(clean_exif(model_raw).split())
    if not make and not model:
        return "--"
    if make and model:
        if model.lower().startswith(make.lower()):
            return model
        return f"{make} {model}"
    return make or model


def phanso_to_float(val) -> float:
    if isinstance(val, tuple) and len(val) == 2:
        tuso, mauso = val
        return tuso / mauso if mauso else 0.0
    if hasattr(val, "numerator") and hasattr(val, "denominator"):
        return val.numerator / val.denominator if val.denominator else 0.0
    return float(val)


def dophutgiay_to_decimal(dms, ref: str) -> Optional[float]:
    if not dms or len(dms) < 3:
        return None
    ref_clean = (ref or "").upper()
    if ref_clean not in ("N", "S", "E", "W"):
        return None
    try:
        deg = phanso_to_float(dms[0])
        minute = phanso_to_float(dms[1])
        sec = phanso_to_float(dms[2])
    except (TypeError, ValueError, ZeroDivisionError):
        return None

    coord = abs(deg) + (minute / 60.0) + (sec / 3600.0)
    if ref_clean in ("S", "W"):
        coord = -coord
    return round(coord, 6)


def build_gps_result(lat_dms, lat_ref, lon_dms, lon_ref):
    lat_ref_clean = clean_exif(lat_ref).upper()
    lon_ref_clean = clean_exif(lon_ref).upper()
    lat_val = dophutgiay_to_decimal(lat_dms, lat_ref_clean)
    lon_val = dophutgiay_to_decimal(lon_dms, lon_ref_clean)

    if lat_val is None or lon_val is None:
        return False, "--", "--", None, None
    if not (-90.0 <= lat_val <= 90.0 and -180.0 <= lon_val <= 180.0):
        return False, "--", "--", None, None

    return (
        True,
        f"{lat_val}° ({lat_ref_clean})",
        f"{lon_val}° ({lon_ref_clean})",
        lat_val,
        lon_val,
    )


def _strip_gps_bytes_piexif(path: str) -> tuple[bool, Optional[bytes]]:
    """Trả về (has_gps_dict, exif_bytes_without_gps)."""
    exif_dict = piexif.load(path)
    gps = exif_dict.get("GPS")
    if not gps:
        return False, None
    exif_dict["GPS"] = {}
    return True, piexif.dump(exif_dict)


def gen_image_details(path: str) -> dict:
    info = {
        "has_gps": False,
        "vido": "--",
        "kinhdo": "--",
        "lat": None,
        "lon": None,
        "device": "--",
    }
    ext = os.path.splitext(path)[1].lower()
    need_pil_fallback = ext not in JPEG_EXTS

    if ext in JPEG_EXTS:
        try:
            exif_dict = piexif.load(path)
            zeroth = exif_dict.get("0th", {})
            gps = exif_dict.get("GPS", {})

            info["device"] = format_device(
                zeroth.get(piexif.ImageIFD.Make),
                zeroth.get(piexif.ImageIFD.Model),
            )

            has_gps, vido_str, kinhdo_str, lat_val, lon_val = build_gps_result(
                gps.get(piexif.GPSIFD.GPSLatitude),
                gps.get(piexif.GPSIFD.GPSLatitudeRef),
                gps.get(piexif.GPSIFD.GPSLongitude),
                gps.get(piexif.GPSIFD.GPSLongitudeRef),
            )
            if has_gps:
                info.update({
                    "has_gps": True,
                    "vido": vido_str,
                    "kinhdo": kinhdo_str,
                    "lat": lat_val,
                    "lon": lon_val,
                })
                return info
            if info["device"] != "--":
                return info
        except _PIEXIF_FALLBACK_ERRORS:
            need_pil_fallback = True

    if not need_pil_fallback:
        return info

    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if exif:
                if info["device"] == "--":
                    info["device"] = format_device(
                        exif.get(ExifTags.Base.Make),
                        exif.get(ExifTags.Base.Model),
                    )
                gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
                if gps_ifd:
                    has_gps, vido_str, kinhdo_str, lat_val, lon_val = build_gps_result(
                        gps_ifd.get(2),
                        gps_ifd.get(1),
                        gps_ifd.get(4),
                        gps_ifd.get(3),
                    )
                    if has_gps:
                        info.update({
                            "has_gps": True,
                            "vido": vido_str,
                            "kinhdo": kinhdo_str,
                            "lat": lat_val,
                            "lon": lon_val,
                        })
    except (OSError, ValueError):
        pass

    return info


def check_gps_status(path: str) -> str:
    try:
        if not os.path.exists(path):
            return "N/A"
        return "Yes" if gen_image_details(path)["has_gps"] else "No"
    except (OSError, ValueError):
        return "N/A"


def collect_image_paths(folder: str) -> list[str]:
    if not folder or not os.path.isdir(folder):
        return []
    found = []
    for root, _, files in os.walk(folder):
        for fname in files:
            if os.path.splitext(fname)[1].lower() in IMAGE_EXTS:
                found.append(os.path.normpath(os.path.join(root, fname)))
    return found


def filter_gps_entries(
    entries: list[tuple[int, str, str]],
    details_lookup: Optional[Callable[[str], Optional[dict]]] = None,
) -> tuple[list[tuple[int, str]], int]:
    targets: list[tuple[int, str]] = []
    skipped = 0

    for row, path, current_status in entries:
        if current_status in ("Skipped", "GPS Removed"):
            skipped += 1
            continue

        details = details_lookup(path) if details_lookup else gen_image_details(path)
        if not details or not details.get("has_gps"):
            skipped += 1
            continue

        targets.append((row, path))

    return targets, skipped


def _unique_dest_path(dest_dir: str, filename: str) -> str:
    candidate = os.path.join(dest_dir, filename)
    if not os.path.exists(candidate):
        return candidate
    stem, ext = os.path.splitext(filename)
    idx = 1
    while True:
        alt = os.path.join(dest_dir, f"{stem}_clean_{idx}{ext}")
        if not os.path.exists(alt):
            return alt
        idx += 1


def _atomic_replace_with_temp(target_path: str, work_fn: Callable[[str], None]) -> None:
    target_dir = os.path.dirname(target_path)
    fd, tmp_path = tempfile.mkstemp(prefix=".gps_tmp_", dir=target_dir)
    os.close(fd)
    try:
        shutil.copy2(target_path, tmp_path)
        work_fn(tmp_path)
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _strip_jpeg_lossless(src_abs: str, delete_gps_only: bool) -> None:
    def _apply_to_file(file_path: str) -> None:
        if not delete_gps_only:
            try:
                piexif.remove(file_path)
            except piexif.InvalidImageDataError:
                pass
            return

        has_gps, exif_bytes = _strip_gps_bytes_piexif(file_path)
        if has_gps and exif_bytes is not None:
            piexif.insert(exif_bytes, file_path)

    _atomic_replace_with_temp(src_abs, _apply_to_file)


def _save_pil_preserving_compression(
    src_abs: str,
    pil_fmt: str,
    delete_gps_only: bool,
) -> None:
    ext = os.path.splitext(src_abs)[1].lower()
    with Image.open(src_abs) as img:
        kwargs = {}

        if ext in WEBP_EXTS:
            if "lossless" in img.info:
                kwargs["lossless"] = bool(img.info["lossless"])
            if "quality" in img.info:
                kwargs["quality"] = img.info["quality"]
        elif ext in TIFF_EXTS:
            compression = img.info.get("compression")
            if compression:
                kwargs["compression"] = compression

        if delete_gps_only:
            exif = img.getexif()
            if exif:
                if ExifTags.IFD.GPSInfo in exif:
                    del exif[ExifTags.IFD.GPSInfo]
                exif_bytes = exif.tobytes()
                if exif_bytes:
                    kwargs["exif"] = exif_bytes

        target_dir = os.path.dirname(src_abs)
        fd, tmp_path = tempfile.mkstemp(prefix=".gps_tmp_", suffix=ext, dir=target_dir)
        os.close(fd)
        try:
            img.save(tmp_path, format=pil_fmt, **kwargs)
            os.replace(tmp_path, src_abs)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise


def strip_gps_from_image(
    src_path: str,
    delete_gps_only: bool = True,
    backup: bool = False,
    backup_dir: str = "",
) -> tuple[bool, str, bool]:
    if not os.path.exists(src_path):
        return False, "Error: Missing", False

    src_abs = os.path.abspath(src_path)
    src_dir = os.path.dirname(src_abs)
    fname = os.path.basename(src_abs)

    if backup:
        resolved_backup_dir = (
            os.path.abspath(backup_dir)
            if backup_dir.strip()
            else os.path.join(src_dir, "backup")
        )
        try:
            os.makedirs(resolved_backup_dir, exist_ok=True)
            shutil.copy2(src_abs, _unique_dest_path(resolved_backup_dir, fname))
        except Exception:
            return False, "Error: Backup folder failed", False


    ext = os.path.splitext(src_abs)[1].lower()

    try:
        if ext in JPEG_EXTS:
            _strip_jpeg_lossless(src_abs, delete_gps_only)
            return True, "GPS Removed", True

        pil_fmt = _PIL_FMT_MAP.get(ext)
        if not pil_fmt:
            return False, "Error: Format", False

        _save_pil_preserving_compression(src_abs, pil_fmt, delete_gps_only)
        return True, "GPS Removed", True
    except Exception as exc:
        return False, f"Error: {type(exc).__name__}", False
