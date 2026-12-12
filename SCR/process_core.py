#lat:latitute
#lon:longtitude
#dms:degree,minute,second
#ref:reference

#format_size: đổi kích thước file từ byte sang đơn vị B, KB hoặc MB.
#clean_exif: Làm sạch dữ liệu EXIF
#phanso_to_float: Chuyển giá trị phân số trong EXIF(tuple;num/deno) thành số thực, an toàn khi mẫu = 0
#dophutgiay_to_decimal: Chuyển tọa độ từ dạng Độ–Phút–Giây (dms) sang độ thập phân
#format_device: Ghép tên hãng (Make) cùng tên dòng máy (Model) thành tên thiết bị gọn gàng
#build_gps_result: Giải mã và kiểm tra tính hợp lệ của cặp tọa độ vĩ độ/kinh độ.
#gen_image_detail: Hàm chính trích xuất thông tin thiết bị và GPS của một ảnh
#check_gps_status: Kiểm tra nhanh trạng thái GPS của file ảnh

import os
import piexif
from PIL import ExifTags, Image

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
EXIF_EXTS = {".jpg", ".jpeg", ".webp", ".tif", ".tiff"}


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

def check_gps_status(path: str) -> str:
    try:
        if not os.path.exists(path):
            return "N/A"
        return "Yes" if gen_image_details(path)["has_gps"] else "No"
    except Exception:
        return "N/A"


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

def phanso_to_float(val) -> float:
    if isinstance(val, tuple) and len(val) == 2:
        tuso, mauso = val
        return tuso / mauso if mauso else 0.0
    if hasattr(val, "numerator") and hasattr(val, "denominator"):
        return val.numerator / val.denominator if val.denominator else 0.0
    return float(val)


def dophutgiay_to_decimal(dms, ref: str) -> float | None:
    if not dms or len(dms) < 3:
        return None
    ref = (ref or "").upper()
    if ref not in ("N", "S", "E", "W"):
        return None
    try:
        deg = phanso_to_float(dms[0])
        minute = phanso_to_float(dms[1])
        sec = phanso_to_float(dms[2])
    except (TypeError, ValueError, ZeroDivisionError):
        return None

    coord = deg + (minute / 60.0) + (sec / 3600.0)
    if ref in ("S", "W"):
        coord = -coord
    return round(coord, 6)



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

    if ext in EXIF_EXTS:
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
        except Exception:
            pass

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
                        gps_ifd.get(2),   # GPSLatitude
                        gps_ifd.get(1),   # GPSLatitudeRef
                        gps_ifd.get(4),   # GPSLongitude
                        gps_ifd.get(3),   # GPSLongitudeRef
                    )
                    if has_gps:
                        info.update({
                            "has_gps": True,
                            "vido": vido_str,
                            "kinhdo": kinhdo_str,
                            "lat": lat_val,
                            "lon": lon_val,
                        })
    except Exception:
        pass

    return info


