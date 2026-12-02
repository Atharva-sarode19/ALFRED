import { useEffect, useRef, useState, type ChangeEvent, type ClipboardEvent, type DragEvent, type FormEvent } from "react";
import { useImageAttachments } from "../hooks/useImageAttachments";
import type { LedgerImage, SentImage } from "../types";
import { IMAGE_ACCEPT, canSend, imageFilesFrom } from "../utils/images";
import { ImageViewer } from "./ImageViewer";
import "./TextComposer.css";

interface TextComposerProps {
  open: boolean;
  /** Goes through the same agent flow as a spoken request. Phase 6: plus any attached (already uploaded) images. */
  onSend: (message: string, images?: SentImage[]) => Promise<void> | void;
  onClose: () => void;
}

export function TextComposer({ open, onSend, onClose }: TextComposerProps) {
  const [value, setValue] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Phase 6: images attached to the next message (picked, pasted or dropped onto the composer).
  const fileRef = useRef<HTMLInputElement | null>(null);
  const attachments = useImageAttachments();
  const [viewing, setViewing] = useState<LedgerImage | null>(null);
  const [dropping, setDropping] = useState(false);
  const items = attachments.items;

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const message = value.trim();
    if (!canSend(message, items)) return;
    const images = attachments.take();
    setValue("");
    onClose();
    void onSend(message, images);
  };

  const pick = (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    attachments.add(files);
    inputRef.current?.focus();
  };

  const paste = (event: ClipboardEvent<HTMLInputElement>) => {
    const files = imageFilesFrom(event.clipboardData);
    if (files.length === 0) return; // ordinary text paste
    event.preventDefault();
    attachments.add(files);
  };

  const dragOver = (event: DragEvent<HTMLFormElement>) => {
    if (!Array.from(event.dataTransfer.types).includes("Files")) return;
    event.preventDefault();
    setDropping(true);
  };

  const dragLeave = (event: DragEvent<HTMLFormElement>) => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDropping(false);
  };

  const drop = (event: DragEvent<HTMLFormElement>) => {
    setDropping(false);
    if (event.dataTransfer.files.length === 0) return;
    event.preventDefault();
    attachments.add(Array.from(event.dataTransfer.files));
  };

  return (
    <form
      id="text-composer"
      className={`text-composer ${open ? "text-composer--open" : ""} ${dropping ? "text-composer--drop" : ""}`}
      onSubmit={submit}
      onDragOver={dragOver}
      onDragLeave={dragLeave}
      onDrop={drop}
      aria-hidden={!open}
    >
      {items.length > 0 && (
        <ul className="text-composer__images" aria-label="Attached images">
          {items.map((item) => (
            <li
              key={item.key}
              className={`text-composer__image ${item.status === "uploading" ? "text-composer__image--uploading" : ""}`}
            >
              <button
                type="button"
                className="text-composer__thumb"
                onClick={() => setViewing({ url: item.previewUrl, name: item.name })}
                tabIndex={open ? 0 : -1}
                aria-label={`Preview ${item.name}`}
                title={item.status === "uploading" ? `${item.name} (uploading…)` : item.name}
              >
                <img src={item.previewUrl} alt="" />
              </button>
              <button
                type="button"
                className="text-composer__remove"
                onClick={() => attachments.remove(item.key)}
                tabIndex={open ? 0 : -1}
                aria-label={`Remove ${item.name}`}
                title="Remove image"
              >
                <svg viewBox="0 0 16 16" width="8" height="8" aria-hidden="true" focusable="false">
                  <path d="M3 3l10 10M13 3L3 13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                </svg>
              </button>
            </li>
          ))}
        </ul>
      )}
      {attachments.error && (
        <p className="text-composer__error" role="alert">
          {attachments.error}
        </p>
      )}
      <button
        type="button"
        className="text-composer__attach"
        onClick={() => fileRef.current?.click()}
        tabIndex={open ? 0 : -1}
        disabled={!attachments.canAdd}
        aria-label="Attach an image"
        title="Attach an image (PNG, JPEG, WebP or GIF). You can also paste or drop one here."
      >
        <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true" focusable="false">
          <rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
          <circle cx="5.5" cy="6.25" r="1.25" fill="currentColor" />
          <path
            d="M2.5 12l3.75-3.75 2.5 2.5 2-2 2.75 2.75"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.25"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>
      <input ref={fileRef} type="file" accept={IMAGE_ACCEPT} multiple hidden onChange={pick} tabIndex={-1} aria-hidden="true" />
      <input
        ref={inputRef}
        type="text"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onPaste={paste}
        placeholder="Type to ALFRED…"
        aria-label="Type a message to ALFRED"
        tabIndex={open ? 0 : -1}
        autoComplete="off"
      />
      <button type="submit" tabIndex={open ? 0 : -1} disabled={!canSend(value, items)}>
        Send
      </button>
      {viewing && <ImageViewer image={viewing} onClose={() => setViewing(null)} />}
    </form>
  );
}
