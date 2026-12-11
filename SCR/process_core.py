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


def clean_exif(val):
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore").strip().rstrip("\x00")
    return str(val).strip().rstrip("\x00")


def phanso_to_float(val):
    if isinstance(val, tuple) and len(val) == 2:
        tuso,mauso= val[0],val[1]
        return tuso / mauso if mauso else 0.0
    if hasattr(val, "numerator") and hasattr(val, "denominator"):
        return val.numerator / val.denominator if val.denominator else 0.0
    return float(val)


def dophutgiay_to_decimal(dophutgiay, huong):
    if not dophutgiay or len(dophutgiay) < 3:
        return None
    do = phanso_to_float(dophutgiay[0])
    phut = phanso_to_float(dophutgiay[1])
    giay = phanso_to_float(dophutgiay[2])
    toado = do + (phut / 60.0) + (giay / 3600.0)
    if huong in ("S", "W"):
        toado = -toado
    return round(toado, 6)


def gen_image_details(path):
    info = {
        "has_gps": False,
        "vido": "--",
        "kinhdo": "--",
        "device": "--",
    }
    ext = os.path.splitext(path)[1].lower()

    if ext in EXIF_EXTS:
        try:
            exif_dict = piexif.load(path)
            zeroth = exif_dict.get("0th", {})
            gps = exif_dict.get("GPS", {})

            make_str = clean_exif(zeroth.get(piexif.ImageIFD.Make))
            model_str = clean_exif(zeroth.get(piexif.ImageIFD.Model))
            device_parts = []
            if make_str:
                device_parts.append(make_str)
            if model_str and model_str.lower() not in make_str.lower():
                device_parts.append(model_str)
            if device_parts:
                info["device"] = " ".join(device_parts)

            vido_dophutgiay = gps.get(piexif.GPSIFD.GPSlatitude)
            vido_huong_str = clean_exif(gps.get(piexif.GPSIFD.GPSlatitudeRef, b"N")) or "N"
            kinhdo_dophutgiay = gps.get(piexif.GPSIFD.GPSLongitude)
            kinhdo_huong_str = clean_exif(gps.get(piexif.GPSIFD.GPSLongitudeRef, b"E")) or "E"

            vido_val = dophutgiay_to_decimal(vido_dophutgiay, vido_huong_str)
            kinhdo_val = dophutgiay_to_decimal(kinhdo_dophutgiay, kinhdo_huong_str)

            if vido_val is not None or kinhdo_val is not None:
                info["has_gps"] = True
                info["vido"] = f"{vido_val}° ({vido_huong_str})" if vido_val is not None else "--"
                info["kinhdo"] = f"{kinhdo_val}° ({kinhdo_huong_str})" if kinhdo_val is not None else "--"
            elif gps and (piexif.GPSIFD.GPSlatitude in gps or piexif.GPSIFD.GPSLongitude in gps):
                info["has_gps"] = True
            return info
        except Exception:
            pass
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if exif:
                make_str = clean_exif(exif.get(ExifTags.Base.Make))
                model_str = clean_exif(exif.get(ExifTags.Base.Model))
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