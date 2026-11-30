"""
Temporary, in-memory storage for uploaded images (Phase 6).

Images are never written to disk or to a database. An uploaded image waits here (addressable by its
random id) until a message uses it; from then on the conversation holds the same bytes so follow-up
questions can still see it, and the id no longer resolves. Either way the bytes are released when the
retention period ends (IMAGE_RETENTION_MINUTES, counted from the upload), when the user removes the
image, or, oldest first, when the store's size caps are reached. A released image is replaced in the
conversation by a short note, so the model is told it can no longer see it.

Workspace images (uploaded in the Workspace panel) live here too, under the same retention and caps. The
only difference: using one in a message does not consume it -- it stays addressable, listable and
selectable until it expires or the user removes it, so it can be referred to in many turns.
"""

from __future__ import annotations

import asyncio
import itertools
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.services.llm import ImagePart
from app.vision.images import ProcessedImage

DEFAULT_MAX_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_ITEMS = 200


@dataclass(eq=False)
class StoredImage:
    id: str
    name: str
    part: ImagePart
    width: int
    height: int
    expires_at: float
    # Workspace images only: original format, wall-clock upload time (display) and selection order.
    source_format: str = ""
    uploaded_at: float = 0.0
    selected_seq: int | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.part.data)

    @property
    def selected(self) -> bool:
        return self.selected_seq is not None


class ImageStore:
    def __init__(
        self,
        *,
        retention_seconds: float,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_items: int = DEFAULT_MAX_ITEMS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.retention_seconds = retention_seconds
        self._max_bytes = max_bytes
        self._max_items = max_items
        self._clock = clock
        self._waiting: dict[str, StoredImage] = {}  # uploaded, not yet used by a message
        self._workspace: dict[str, StoredImage] = {}  # uploaded to the Workspace, in upload order
        self._held: list[StoredImage] = []  # every image whose bytes are still in memory, oldest first
        self._selection = itertools.count(1)
        self._lock = threading.Lock()

    # ---- public API -----------------------------------------------------------------
    def add(self, image: ProcessedImage, *, workspace: bool = False) -> StoredImage:
        record = StoredImage(
            id=uuid.uuid4().hex,
            name=image.name,
            part=ImagePart(mime_type=image.mime_type, data=image.data),
            width=image.width,
            height=image.height,
            expires_at=self._clock() + self.retention_seconds,
            source_format=image.source_format,
            uploaded_at=time.time(),
        )
        with self._lock:
            self._sweep_locked()
            (self._workspace if workspace else self._waiting)[record.id] = record
            self._held.append(record)
            self._enforce_caps_locked()
        self._schedule_sweep()
        return record

    def get(self, image_id: str) -> StoredImage | None:
        """A waiting (uploaded, not yet used) image, or None if unknown, used or expired."""
        with self._lock:
            self._sweep_locked()
            return self._waiting.get(image_id)

    def consume(self, image_ids: Iterable[str]) -> None:
        """The images now belong to a conversation: the ids stop resolving; the bytes stay until they expire."""
        with self._lock:
            for image_id in image_ids:
                self._waiting.pop(image_id, None)

    def delete(self, image_id: str) -> bool:
        """The user removed a waiting image: release it now."""
        with self._lock:
            record = self._waiting.get(image_id)
            if record is None:
                return False
            self._release_locked(record)
            return True

    def sweep(self) -> int:
        """Release every expired image. Returns how many were released."""
        with self._lock:
            return self._sweep_locked()

    # ---- Workspace images ---------------------------------------------------------------
    def workspace_images(self) -> list[StoredImage]:
        """The Workspace images still held, oldest upload first."""
        with self._lock:
            self._sweep_locked()
            return list(self._workspace.values())

    def workspace_image(self, image_id: str) -> StoredImage | None:
        with self._lock:
            self._sweep_locked()
            return self._workspace.get(image_id)

    def select(self, image_id: str, selected: bool, *, exclusive: bool = False) -> StoredImage | None:
        """Mark a Workspace image as selected (or not). `exclusive` clears every other selection."""
        with self._lock:
            self._sweep_locked()
            record = self._workspace.get(image_id)
            if record is None:
                return None
            if exclusive:
                for other in self._workspace.values():
                    other.selected_seq = None
            record.selected_seq = next(self._selection) if selected else None
            return record

    def remove_workspace(self, image_id: str) -> bool:
        """The user removed a Workspace image: release it now (conversations that used it lose it too)."""
        with self._lock:
            record = self._workspace.get(image_id)
            if record is None:
                return False
            self._release_locked(record)
            return True

    def remaining_seconds(self, record: StoredImage) -> int:
        return max(0, round(record.expires_at - self._clock()))

    @property
    def held_bytes(self) -> int:
        with self._lock:
            return sum(r.size_bytes for r in self._held)

    def __len__(self) -> int:
        with self._lock:
            return len(self._waiting)

    # ---- internals ------------------------------------------------------------------
    def _sweep_locked(self) -> int:
        now = self._clock()
        expired = [r for r in self._held if r.expires_at <= now]
        for record in expired:
            self._release_locked(record)
        return len(expired)

    def _enforce_caps_locked(self) -> None:
        # Oldest first, but never the image that was just added.
        while len(self._held) > 1 and (
            len(self._held) > self._max_items or sum(r.size_bytes for r in self._held) > self._max_bytes
        ):
            self._release_locked(self._held[0])

    def _release_locked(self, record: StoredImage) -> None:
        record.part.release()
        self._waiting.pop(record.id, None)
        self._workspace.pop(record.id, None)
        try:
            self._held.remove(record)
        except ValueError:
            pass

    def _schedule_sweep(self) -> None:
        """Release the bytes on time even if no further request arrives."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.call_later(self.retention_seconds + 1, self.sweep)
