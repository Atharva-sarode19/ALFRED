"""Phase 6: the temporary in-memory image store (app/vision/store.py)."""

import asyncio

from app.vision.images import ProcessedImage
from app.vision.store import ImageStore


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def processed(size: int = 100, name: str = "a.png") -> ProcessedImage:
    return ProcessedImage(data=b"x" * size, mime_type="image/png", width=10, height=10, name=name, source_format="PNG", source_bytes=size)


def test_add_get_and_metadata():
    clock = Clock()
    store = ImageStore(retention_seconds=60, clock=clock)
    record = store.add(processed(50))
    assert len(record.id) == 32 and store.get(record.id) is record
    assert record.size_bytes == 50 and store.remaining_seconds(record) == 60 and len(store) == 1


def test_consumed_images_stop_resolving_but_keep_their_bytes_until_expiry():
    clock = Clock()
    store = ImageStore(retention_seconds=60, clock=clock)
    record = store.add(processed())
    store.consume([record.id])
    assert store.get(record.id) is None and record.part.available  # the conversation still holds it
    clock.now += 61
    assert store.sweep() == 1 and not record.part.available and store.held_bytes == 0


def test_waiting_images_expire():
    clock = Clock()
    store = ImageStore(retention_seconds=60, clock=clock)
    record = store.add(processed())
    clock.now += 60
    assert store.get(record.id) is None and not record.part.available


def test_delete_releases_immediately_and_only_waiting_images():
    store = ImageStore(retention_seconds=60, clock=Clock())
    record = store.add(processed())
    assert store.delete(record.id) and not record.part.available
    assert not store.delete(record.id) and not store.delete("0" * 32)
    used = store.add(processed())
    store.consume([used.id])
    assert not store.delete(used.id) and used.part.available  # a sent image belongs to its conversation


def test_caps_release_the_oldest_but_never_the_newest():
    store = ImageStore(retention_seconds=60, max_items=2, clock=Clock())
    first, second, third = (store.add(processed()) for _ in range(3))
    assert not first.part.available and second.part.available and third.part.available
    small = ImageStore(retention_seconds=60, max_bytes=150, clock=Clock())
    a, b = small.add(processed(100)), small.add(processed(100))
    assert not a.part.available and b.part.available
    huge = small.add(processed(1000))
    assert huge.part.available and small.get(huge.id) is huge


async def test_bytes_are_released_on_time_without_further_requests():
    store = ImageStore(retention_seconds=0.0)
    record = store.add(processed())
    await asyncio.sleep(1.1)
    assert not record.part.available
