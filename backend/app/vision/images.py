"""
Validation and normalisation of uploaded images (Phase 6).

Every image is untrusted input:

* the size is checked before anything is decoded;
* the format comes from the file's content signature, never from its name or declared type;
* only the PNG, JPEG, WebP and GIF decoders are used (Pillow is restricted to them explicitly, so no
  other decoder, and nothing that calls external programs, can be reached);
* the pixel count is checked from the header before decoding (decompression bombs), then the image is
  fully decoded, so truncated or malformed files are rejected;
* the result is re-encoded from its pixels: EXIF orientation is applied, all metadata (EXIF and GPS, text
  chunks, ICC profiles) is dropped, large images are scaled down, and animations keep their first frame.

Only the re-encoded bytes are kept. Nothing in this module writes to disk.
"""

from __future__ import annotations

import io
import math
import warnings
from dataclasses import dataclass

from app.services.documents import sanitize_filename

SUPPORTED_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")
ACCEPTED_MIME_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
MAX_PIXELS = 60_000_000
MAX_SIDE = 30_000
#: Largest processed image. Keeps one message's images within a single model request.
MAX_ENCODED_BYTES = 3_500_000
JPEG_QUALITY = 90
FALLBACK_JPEG_QUALITY = 85

UNSUPPORTED_MESSAGE = "Unsupported image type. Use a PNG, JPEG, WebP or GIF image."
DAMAGED_MESSAGE = "The image could not be read; the file may be damaged or incomplete."


class ImageValidationError(ValueError):
    """The upload is not an acceptable image. `status_code` is the HTTP status to answer with."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ProcessedImage:
    data: bytes
    mime_type: str
    width: int
    height: int
    name: str
    source_format: str
    source_bytes: int


def sniff_format(data: bytes) -> str | None:
    """The image format from the file's content signature, or None if it is not a supported image."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    return None


def display_name(filename: str | None) -> str:
    return sanitize_filename(filename) if (filename or "").strip(" .") else "image"


def prepare_image(
    data: bytes,
    filename: str | None,
    *,
    max_bytes: int,
    max_dimension: int,
    max_encoded_bytes: int = MAX_ENCODED_BYTES,
) -> ProcessedImage:
    """Validate an uploaded image and return a clean, re-encoded copy. Raises ImageValidationError."""
    if not data:
        raise ImageValidationError("The image is empty.")
    if len(data) > max_bytes:
        raise ImageValidationError(f"The image is larger than {max_bytes // (1024 * 1024)} MB.", 413)
    source_format = sniff_format(data)
    if source_format is None:
        raise ImageValidationError(UNSUPPORTED_MESSAGE, 415)

    image = _decode(data, source_format, max_dimension)
    try:
        encoded, mime_type, image = _encode_within(image, source_format, max_dimension, max_encoded_bytes)
    except ImageValidationError:
        raise
    except Exception as exc:  # noqa: BLE001 - unusual pixel formats; never a stack trace to the client
        raise ImageValidationError(DAMAGED_MESSAGE) from exc
    return ProcessedImage(
        data=encoded,
        mime_type=mime_type,
        width=image.width,
        height=image.height,
        name=display_name(filename),
        source_format=source_format,
        source_bytes=len(data),
    )


def _decode(data: bytes, source_format: str, max_dimension: int):
    from PIL import Image, ImageOps

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data), formats=[source_format])
            width, height = image.size
            if width < 1 or height < 1:
                raise ImageValidationError("The image has no pixels.")
            if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
                raise ImageValidationError(
                    f"The image is too large ({width} x {height} pixels); the limit is "
                    f"{MAX_PIXELS // 1_000_000} megapixels.",
                    413,
                )
            if source_format == "JPEG":
                # Decode big photos at a reduced scale straight away (never below the target size).
                image.draft("RGB", _draft_size(width, height, max_dimension))
            image.load()  # full decode of the first frame: truncated or corrupt data fails here
            return ImageOps.exif_transpose(image)
    except ImageValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageValidationError("The image has too many pixels to process safely.", 413) from exc
    except Exception as exc:  # noqa: BLE001 - Pillow raises many types for malformed input
        raise ImageValidationError(DAMAGED_MESSAGE) from exc


def _draft_size(width: int, height: int, max_dimension: int) -> tuple[int, int]:
    scale = min(1.0, max_dimension / max(width, height))
    return max(1, math.ceil(width * scale)), max(1, math.ceil(height * scale))


def _has_alpha(image) -> bool:
    return image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)


def _encode_within(image, source_format: str, max_dimension: int, max_encoded_bytes: int):
    from PIL import Image

    alpha = _has_alpha(image)
    if image.mode not in ("RGB", "RGBA", "L", "LA"):
        image = image.convert("RGBA" if alpha else "RGB")
    if max(image.size) > max_dimension:
        image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

    # Lossless sources (screenshots, diagrams) stay PNG so small text stays sharp; photos become JPEG.
    out_format = "PNG" if source_format in ("PNG", "GIF") or alpha else "JPEG"
    quality = JPEG_QUALITY
    encoded = _encode(image, out_format, quality)
    for _ in range(4):
        if len(encoded) <= max_encoded_bytes:
            break
        if out_format == "PNG":
            image, out_format = _flatten(image), "JPEG"
        else:
            image = image.resize((max(1, image.width * 3 // 4), max(1, image.height * 3 // 4)), Image.Resampling.LANCZOS)
        quality = FALLBACK_JPEG_QUALITY
        encoded = _encode(image, out_format, quality)
    if len(encoded) > max_encoded_bytes:
        raise ImageValidationError("The image could not be reduced to a usable size.", 413)
    return encoded, "image/png" if out_format == "PNG" else "image/jpeg", image


def _flatten(image):
    """Composite transparency onto white (JPEG has no alpha channel)."""
    from PIL import Image

    if image.mode in ("RGBA", "LA"):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image if image.mode in ("RGB", "L") else image.convert("RGB")


def _encode(image, out_format: str, quality: int) -> bytes:
    buffer = io.BytesIO()
    if out_format == "JPEG":
        _flatten(image).save(buffer, "JPEG", quality=quality, optimize=True)
    else:
        image.save(buffer, "PNG")
    return buffer.getvalue()
