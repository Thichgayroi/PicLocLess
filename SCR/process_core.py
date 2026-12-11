import os
import piexif
from PIL import ExifTags, Image

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
EXIF_EXTS = {".jpg", ".jpeg", ".webp", ".tif", ".tiff"}


def format_size(size_bytes):
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _decode_exif_str(val):
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore").strip().rstrip("\x00")
    return str(val).strip().rstrip("\x00")


def _rational_to_float(val):
    if isinstance(val, tuple) and len(val) == 2:
        num, den = val
        return num / den if den else 0.0
    if hasattr(val, "numerator") and hasattr(val, "denominator"):
        return val.numerator / val.denominator if val.denominator else 0.0
    return float(val)


def _dms_to_decimal(dms, ref):
    if not dms or len(dms) < 3:
        return None
    deg = _rational_to_float(dms[0])
    minute = _rational_to_float(dms[1])
    sec = _rational_to_float(dms[2])
    coord = deg + (minute / 60.0) + (sec / 3600.0)
    if ref in ("S", "W"):
        coord = -coord
    return round(coord, 6)


def gen_image_details(path):
    info = {
        "has_gps": False,
        "lat": "--",
        "lon": "--",
        "device": "--",
    }
    ext = os.path.splitext(path)[1].lower()

    if ext in EXIF_EXTS:
        try:
            exif_dict = piexif.load(path)
            zeroth = exif_dict.get("0th", {})
            gps = exif_dict.get("GPS", {})

            make_str = _decode_exif_str(zeroth.get(piexif.ImageIFD.Make))
            model_str = _decode_exif_str(zeroth.get(piexif.ImageIFD.Model))
            device_parts = []
            if make_str:
                device_parts.append(make_str)
            if model_str and model_str.lower() not in make_str.lower():
                device_parts.append(model_str)
            if device_parts:
                info["device"] = " ".join(device_parts)

            lat_dms = gps.get(piexif.GPSIFD.GPSLatitude)
            lat_ref_str = _decode_exif_str(gps.get(piexif.GPSIFD.GPSLatitudeRef, b"N")) or "N"
            lon_dms = gps.get(piexif.GPSIFD.GPSLongitude)
            lon_ref_str = _decode_exif_str(gps.get(piexif.GPSIFD.GPSLongitudeRef, b"E")) or "E"

            lat_val = _dms_to_decimal(lat_dms, lat_ref_str)
            lon_val = _dms_to_decimal(lon_dms, lon_ref_str)

            if lat_val is not None or lon_val is not None:
                info["has_gps"] = True
                info["lat"] = f"{lat_val}° ({lat_ref_str})" if lat_val is not None else "--"
                info["lon"] = f"{lon_val}° ({lon_ref_str})" if lon_val is not None else "--"
            elif gps and (piexif.GPSIFD.GPSLatitude in gps or piexif.GPSIFD.GPSLongitude in gps):
                info["has_gps"] = True
            return info
        except Exception:
            pass

    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if exif:
                make_str = _decode_exif_str(exif.get(ExifTags.Base.Make))
                model_str = _decode_exif_str(exif.get(ExifTags.Base.Model))
                parts = [p for p in (make_str, model_str) if p]
                if parts:
                    info["device"] = " ".join(dict.fromkeys(parts))

                gps_info = exif.get_ifd(ExifTags.IFD.GPSInfo)
                if gps_info:
                    info["has_gps"] = True
    except Exception:
        pass

    return info

def check_gps_status(path):
    try:
        if not os.path.exists(path):
            return "N/A"
        return "Yes" if gen_image_details(path)["has_gps"] else "No"
    except Exception:
        return "N/A"