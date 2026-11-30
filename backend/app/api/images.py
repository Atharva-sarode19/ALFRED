"""
Image input (Phase 6).

GET    /api/images/limits  -- what the server accepts (types, size, images per message, retention)
POST   /api/images         -- upload one image: validated, cleaned and held in memory; returns its id
DELETE /api/images/{id}    -- remove an uploaded image before it is sent

An image is attached to a message by passing its id in `image_ids` to POST /api/chat (or POST
/api/workflows). ALFRED never stores images on disk or in a database: see `app/vision/store.py` for retention.
(Like every multipart upload here, the framework buffers a large upload in a temporary file while receiving it.)

Workspace images (same validation, same in-memory retention; usable in many turns until removed or expired):

GET    /api/images/workspace               -- the Workspace images, oldest upload first
POST   /api/images/workspace               -- upload one image to the Workspace
GET    /api/images/workspace/{id}/content  -- its cleaned bytes (for the thumbnail and viewer)
POST   /api/images/workspace/{id}/select   -- select or deselect it ({"selected": bool, "exclusive": bool})
DELETE /api/images/workspace/{id}          -- remove it (conversations that used it can no longer see it)

POST /api/chat finds the Workspace images a message refers to by itself (see `app/vision/workspace.py`), or
takes them explicitly in `workspace_image_ids`.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Path, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.deps import get_image_store
from app.config.settings import get_settings
from app.services.llm import ImagePart
from app.vision.context import MAX_CONTEXT_IMAGE_BYTES
from app.vision.images import ACCEPTED_MIME_TYPES, ImageValidationError, ProcessedImage, prepare_image
from app.vision.store import ImageStore, StoredImage
from app.vision.workspace import MAX_WORKSPACE_IMAGES

logger = logging.getLogger("alfred.api.images")

router = APIRouter(prefix="/api/images", tags=["images"])

IMAGE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ImageId = Path(..., pattern=IMAGE_ID_PATTERN.pattern, description="Image id.")


class ImageInfo(BaseModel):
    id: str
    name: str
    media_type: str
    width: int
    height: int
    size_bytes: int
    expires_in_seconds: int


class ImageLimits(BaseModel):
    accepted_types: list[str]
    max_upload_bytes: int
    max_images_per_message: int
    retention_seconds: int


@router.get("/limits", response_model=ImageLimits)
async def image_limits() -> ImageLimits:
    settings = get_settings()
    return ImageLimits(
        accepted_types=list(ACCEPTED_MIME_TYPES),
        max_upload_bytes=settings.max_image_upload_bytes,
        max_images_per_message=settings.max_images_per_message,
        retention_seconds=settings.image_retention_seconds,
    )


async def _process_upload(image: UploadFile) -> ProcessedImage:
    """Validate and clean one uploaded image (Phase 6 pipeline). Raises HTTPException with a clear message."""
    settings = get_settings()
    limit = settings.max_image_upload_bytes
    data = await image.read(limit + 1)
    try:
        return await asyncio.to_thread(
            prepare_image, data, image.filename, max_bytes=limit, max_dimension=settings.image_max_dimension
        )
    except ImageValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - never leak internals to the client
        logger.exception("Unexpected error while processing an uploaded image")
        raise HTTPException(status_code=500, detail="The image could not be processed.") from exc


@router.post("", response_model=ImageInfo, status_code=201)
async def upload_image(image: UploadFile, store: ImageStore = Depends(get_image_store)) -> ImageInfo:
    processed = await _process_upload(image)
    record = store.add(processed)
    logger.info(
        "Image %s accepted: %s %dx%d, %d bytes (from %s, %d bytes)",
        record.id, processed.mime_type, processed.width, processed.height, len(processed.data),
        processed.source_format, processed.source_bytes,
    )
    return ImageInfo(
        id=record.id,
        name=record.name,
        media_type=record.part.mime_type,
        width=record.width,
        height=record.height,
        size_bytes=record.size_bytes,
        expires_in_seconds=store.remaining_seconds(record),
    )


@router.delete("/{image_id}", status_code=204)
async def delete_image(image_id: str = ImageId, store: ImageStore = Depends(get_image_store)) -> None:
    if not store.delete(image_id):
        raise HTTPException(status_code=404, detail="No such image (it may already have been sent, or it expired).")


def resolve_images(image_ids: list[str], store: ImageStore) -> list[ImagePart]:
    """The uploaded images a request refers to, checked. Raises HTTPException with a clear message."""
    if not image_ids:
        return []
    settings = get_settings()
    ids = list(dict.fromkeys(image_ids))
    if len(ids) > settings.max_images_per_message:
        raise HTTPException(
            status_code=422, detail=f"At most {settings.max_images_per_message} images can be sent with one message."
        )
    parts: list[ImagePart] = []
    for image_id in ids:
        if not IMAGE_ID_PATTERN.match(image_id):
            raise HTTPException(status_code=422, detail="Invalid image id.")
        record = store.get(image_id)
        if record is None:
            minutes = max(1, round(store.retention_seconds / 60))
            raise HTTPException(
                status_code=404,
                detail=f"An attached image is no longer available (uploaded images are kept for {minutes} minutes). "
                "Please attach it again.",
            )
        parts.append(record.part)
    if sum(len(part.data) for part in parts) > MAX_CONTEXT_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="These images are too large to send together. Please send fewer at once.")
    return parts


# ---------------------------------------------------------------- Workspace images
class WorkspaceImageInfo(ImageInfo):
    source_type: str
    uploaded_at: str
    selected: bool


class SelectImageRequest(BaseModel):
    selected: bool = True
    exclusive: bool = False


def _workspace_info(record: StoredImage, store: ImageStore) -> WorkspaceImageInfo:
    return WorkspaceImageInfo(
        id=record.id,
        name=record.name,
        media_type=record.part.mime_type,
        width=record.width,
        height=record.height,
        size_bytes=record.size_bytes,
        expires_in_seconds=store.remaining_seconds(record),
        source_type=record.source_format,
        uploaded_at=datetime.fromtimestamp(record.uploaded_at, timezone.utc).isoformat(),
        selected=record.selected,
    )


def _unavailable(store: ImageStore) -> HTTPException:
    minutes = max(1, round(store.retention_seconds / 60))
    return HTTPException(
        status_code=404,
        detail=f"That Workspace image is no longer available (Workspace images are kept for {minutes} minutes). "
        "Please upload it again.",
    )


@router.get("/workspace", response_model=list[WorkspaceImageInfo])
async def list_workspace_images(store: ImageStore = Depends(get_image_store)) -> list[WorkspaceImageInfo]:
    return [_workspace_info(record, store) for record in store.workspace_images()]


@router.post("/workspace", response_model=WorkspaceImageInfo, status_code=201)
async def upload_workspace_image(image: UploadFile, store: ImageStore = Depends(get_image_store)) -> WorkspaceImageInfo:
    if len(store.workspace_images()) >= MAX_WORKSPACE_IMAGES:
        raise HTTPException(
            status_code=409, detail=f"The Workspace holds up to {MAX_WORKSPACE_IMAGES} images. Remove one to add another."
        )
    processed = await _process_upload(image)
    record = store.add(processed, workspace=True)
    logger.info(
        "Workspace image %s accepted: %s %dx%d, %d bytes (from %s, %d bytes)",
        record.id, processed.mime_type, processed.width, processed.height, len(processed.data),
        processed.source_format, processed.source_bytes,
    )
    return _workspace_info(record, store)


@router.get("/workspace/{image_id}/content")
async def workspace_image_content(image_id: str = ImageId, store: ImageStore = Depends(get_image_store)) -> Response:
    record = store.workspace_image(image_id)
    data = record.part.data if record is not None else b""
    if not data:
        raise _unavailable(store)
    return Response(
        content=data,
        media_type=record.part.mime_type,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/workspace/{image_id}/select", response_model=WorkspaceImageInfo)
async def select_workspace_image(
    image_id: str = ImageId,
    payload: SelectImageRequest = Body(default_factory=SelectImageRequest),
    store: ImageStore = Depends(get_image_store),
) -> WorkspaceImageInfo:
    record = store.select(image_id, payload.selected, exclusive=payload.exclusive)
    if record is None:
        raise _unavailable(store)
    return _workspace_info(record, store)


@router.delete("/workspace/{image_id}", status_code=204)
async def remove_workspace_image(image_id: str = ImageId, store: ImageStore = Depends(get_image_store)) -> None:
    if not store.remove_workspace(image_id):
        raise _unavailable(store)


def resolve_workspace_images(image_ids: list[str], store: ImageStore, *, attached: list[ImagePart]) -> list[StoredImage]:
    """Workspace images a request names explicitly, checked together with its attached images."""
    if not image_ids:
        return []
    settings = get_settings()
    ids = list(dict.fromkeys(image_ids))
    if len(ids) + len(attached) > settings.max_images_per_message:
        raise HTTPException(
            status_code=422, detail=f"At most {settings.max_images_per_message} images can be sent with one message."
        )
    records: list[StoredImage] = []
    for image_id in ids:
        if not IMAGE_ID_PATTERN.match(image_id):
            raise HTTPException(status_code=422, detail="Invalid image id.")
        record = store.workspace_image(image_id)
        if record is None:
            raise _unavailable(store)
        records.append(record)
    if sum(r.size_bytes for r in records) + sum(len(p.data) for p in attached) > MAX_CONTEXT_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="These images are too large to send together. Please send fewer at once.")
    return records
