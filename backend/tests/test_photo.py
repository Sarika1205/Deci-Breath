import io

import pytest
from PIL import Image

from decibreath.services.complaints import PhotoError, process_photo


def _jpeg_with_gps() -> bytes:
    img = Image.new("RGB", (40, 30), "red")
    exif = Image.Exif()
    exif[0x8825] = {2: (13.0, 5.0, 0.0)}  # GPSInfo
    exif[0x010F] = "PhoneMaker"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_reencode_strips_exif() -> None:
    raw = _jpeg_with_gps()
    assert Image.open(io.BytesIO(raw)).getexif()
    clean, digest = process_photo(raw)
    assert len(digest) == 64
    assert not Image.open(io.BytesIO(clean)).getexif()


@pytest.mark.parametrize("data", [b"<?php system($_GET['x']); ?>", b"GIF89a" + b"\x00" * 50])
def test_non_images_and_disallowed_formats_rejected(data: bytes) -> None:
    with pytest.raises(PhotoError):
        process_photo(data)


def test_oversized_rejected() -> None:
    with pytest.raises(PhotoError, match="6 MB"):
        process_photo(b"\xff" * (7 * 1024 * 1024))
