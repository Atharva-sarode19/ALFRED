"""Shared helpers for the Phase 6 vision tests: generated images and a recording fake LLM (no key, no network)."""

from __future__ import annotations

import io
import os
import struct
import zlib

from PIL import Image

from app.services.llm import GenerationResult, ImagePart, LLMProvider


def image_bytes(fmt: str = "PNG", size: tuple[int, int] = (64, 48), color=(200, 30, 30), mode: str = "RGB", **save) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, fmt, **save)
    return buffer.getvalue()


def noise_png(size: tuple[int, int] = (96, 96)) -> bytes:
    """A PNG that does not compress (random pixels), so its data spans most of the file."""
    buffer = io.BytesIO()
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(buffer, "PNG")
    return buffer.getvalue()


def png_claiming(width: int, height: int) -> bytes:
    """A valid 1x1 PNG whose header claims `width` x `height` (decompression-bomb checks)."""
    data = image_bytes("PNG", (1, 1))
    chunk = b"IHDR" + struct.pack(">II", width, height) + data[24:29]
    return data[:12] + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF) + data[33:]


def decode(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def part(data: bytes | None = None, mime: str = "image/png") -> ImagePart:
    return ImagePart(mime_type=mime, data=data if data is not None else image_bytes())


class RecordingLLM(LLMProvider):
    """Returns scripted results (or "ok"), recording each call's messages, tools and system instruction."""

    def __init__(self, script: list | None = None):
        self.script = list(script or [])
        self.calls: list[dict] = []

    async def generate(self, messages, *, system_instruction=None):
        return self._next("generate", messages, None, system_instruction)

    async def generate_with_tools(self, messages, tools, *, system_instruction=None):
        return self._next("generate_with_tools", messages, tools, system_instruction)

    def _next(self, kind, messages, tools, system_instruction):
        self.calls.append({"kind": kind, "messages": list(messages), "tools": tools, "system": system_instruction})
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return GenerationResult(text="ok")

    @property
    def last(self) -> dict:
        return self.calls[-1]
