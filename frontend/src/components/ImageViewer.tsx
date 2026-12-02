import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import type { LedgerImage } from "../types";
import "./ImageViewer.css";

interface ImageViewerProps {
  image: LedgerImage;
  onClose: () => void;
}

/**
 * Phase 6: a larger look at an attached image. It only exists while open (from a thumbnail) and is rendered
 * into <body> so it covers the whole screen whatever panel it was opened from.
 */
export function ImageViewer({ image, onClose }: ImageViewerProps) {
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    // Capture phase on window runs before the app's own key handlers: Escape closes only the viewer,
    // it does not also close the panel underneath or cancel what ALFRED is doing.
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      event.preventDefault();
      onCloseRef.current();
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.removeEventListener("keydown", onKeyDown, true);
      previous?.focus?.();
    };
  }, []);

  return createPortal(
    <div className="image-viewer" role="dialog" aria-modal="true" aria-label={image.name} onClick={onClose}>
      <button ref={closeRef} type="button" className="image-viewer__close" onClick={onClose} aria-label="Close image">
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
          <path d="M3 3l10 10M13 3L3 13" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <figure className="image-viewer__figure" onClick={(event) => event.stopPropagation()}>
        <img src={image.url} alt={image.name} />
        <figcaption>{image.name}</figcaption>
      </figure>
    </div>,
    document.body
  );
}
