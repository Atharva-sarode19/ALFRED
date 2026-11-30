import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, deleteImage, getImageLimits, uploadImage } from "../services/api";
import type { ImageAttachment, ImageLimits, SentImage } from "../types";
import { DEFAULT_IMAGE_LIMITS, checkImageFile, uploadErrorMessage } from "../utils/images";

let keyCounter = 0;
const nextKey = () => `image-${(keyCounter += 1)}`;

/**
 * Phase 6: images staged in the text composer. Each picked file is checked locally (type, size, count),
 * previewed from a local object URL and uploaded straight away, so the server's validation result shows
 * before sending. Removing an image deletes the server copy; `take()` hands ready images (and ownership
 * of their preview URLs) to the conversation.
 */
export function useImageAttachments() {
  const [items, setItems] = useState<ImageAttachment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [limits, setLimits] = useState<ImageLimits>(DEFAULT_IMAGE_LIMITS);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const removed = useRef(new Set<string>());

  useEffect(() => {
    const controller = new AbortController();
    getImageLimits(controller.signal)
      .then(setLimits)
      .catch(() => {
        /* older server or offline: keep the defaults; the server still checks every upload */
      });
    return () => controller.abort();
  }, []);

  // Preview URLs still owned by the composer are released if it ever unmounts.
  useEffect(() => () => itemsRef.current.forEach((item) => URL.revokeObjectURL(item.previewUrl)), []);

  const upload = useCallback((item: ImageAttachment, file: File) => {
    uploadImage(file)
      .then((info) => {
        if (removed.current.has(item.key)) {
          void deleteImage(info.id).catch(() => {});
          return;
        }
        setItems((prev) => prev.map((i) => (i.key === item.key ? { ...i, id: info.id, status: "ready" } : i)));
      })
      .catch((err) => {
        URL.revokeObjectURL(item.previewUrl);
        setItems((prev) => prev.filter((i) => i.key !== item.key));
        if (removed.current.has(item.key)) return;
        const reason = err instanceof ApiError ? uploadErrorMessage(err.status, err.message) : "the upload failed.";
        setError(`${item.name}: ${reason}`);
      });
  }, []);

  const add = useCallback(
    (files: File[]) => {
      if (files.length === 0) return;
      const problems: string[] = [];
      const accepted: [ImageAttachment, File][] = [];
      let count = itemsRef.current.length;
      for (const file of files) {
        const problem = checkImageFile(file, limits, count);
        if (problem) {
          if (!problems.includes(problem)) problems.push(problem);
          continue;
        }
        count += 1;
        accepted.push([
          { key: nextKey(), name: file.name || "image", previewUrl: URL.createObjectURL(file), status: "uploading" },
          file,
        ]);
      }
      setError(problems.length > 0 ? problems.join(" ") : null);
      if (accepted.length === 0) return;
      setItems((prev) => [...prev, ...accepted.map(([item]) => item)]);
      accepted.forEach(([item, file]) => upload(item, file));
    },
    [limits, upload]
  );

  const remove = useCallback((key: string) => {
    const item = itemsRef.current.find((i) => i.key === key);
    if (!item) return;
    removed.current.add(key);
    URL.revokeObjectURL(item.previewUrl);
    setItems((prev) => prev.filter((i) => i.key !== key));
    setError(null);
    if (item.id) void deleteImage(item.id).catch(() => {});
  }, []);

  /** Ready images for sending; the composer forgets them (their preview URLs now belong to the caller). */
  const take = useCallback((): SentImage[] => {
    const ready = itemsRef.current.filter((i) => i.status === "ready" && i.id);
    setItems([]);
    setError(null);
    return ready.map(({ id, name, previewUrl }) => ({ id: id as string, name, previewUrl }));
  }, []);

  return {
    items,
    error,
    limits,
    canAdd: items.length < limits.max_images_per_message,
    add,
    remove,
    take,
    clearError: useCallback(() => setError(null), []),
  };
}

export type ImageAttachments = ReturnType<typeof useImageAttachments>;
