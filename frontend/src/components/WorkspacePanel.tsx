import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  ApiError,
  deleteFile,
  deleteWorkspaceImage,
  getImageLimits,
  listFiles,
  listReminders,
  listWorkspaceImages,
  selectWorkspaceImage,
  uploadFile,
  uploadWorkspaceImage,
  workspaceImageUrl,
} from "../services/api";
import type { FileInfo, ImageLimits, LedgerImage, MemoryStatus, Reminder, WorkspaceImage } from "../types";
import { DEFAULT_IMAGE_LIMITS, IMAGE_ACCEPT, checkWorkspaceImageFile, expiryLabel, uploadErrorMessage } from "../utils/images";
import { ImageViewer } from "./ImageViewer";
import "./WorkspacePanel.css";

interface WorkspacePanelProps {
<<<<<<< HEAD
  open?: boolean;
  onClose?: () => void;
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  /** Changes whenever the agent finishes a turn, so the lists reload. */
  refreshKey: number;
  /** Persistent memory status as reported by the backend (null until loaded). */
  memory?: MemoryStatus | null;
  /** Ask ALFRED about a Workspace image (it describes it; follow-ups by voice or text keep it in view). */
  onAskImage?: (image: { id: string; name: string; url: string }) => void;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function memorySummary(memory: MemoryStatus | null | undefined): string {
  if (!memory) return "Checking…";
  if (!memory.enabled) return "Off — no database configured";
  if (!memory.connected) return "Offline — database unreachable";
  const active = memory.memories?.active;
  return active === undefined ? "Ready" : `Ready · ${plural(active, "saved item")}`;
}

<<<<<<< HEAD
export function WorkspacePanel({ open = false, refreshKey, memory, onAskImage, onClose }: WorkspacePanelProps) {
  const [selected, setSelected] = useState<{ type: "file" | "image" | "reminder"; id: string } | null>(null);
=======
export function WorkspacePanel({ refreshKey, memory, onAskImage }: WorkspacePanelProps) {
  const [open, setOpen] = useState(false);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  const [files, setFiles] = useState<FileInfo[]>([]);
  const [reminders, setReminders] = useState<Reminder[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Workspace images: held in server memory (same checks and retention as composer images).
  const [images, setImages] = useState<WorkspaceImage[]>([]);
  const [imageBusy, setImageBusy] = useState(false);
  const [imageLimits, setImageLimits] = useState<ImageLimits>(DEFAULT_IMAGE_LIMITS);
  const [unavailable, setUnavailable] = useState<Set<string>>(() => new Set());
  const [viewing, setViewing] = useState<LedgerImage | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    try {
      const [loadedFiles, loadedReminders] = await Promise.all([listFiles(), listReminders()]);
      setFiles(loadedFiles);
      setReminders(loadedReminders);
    } catch {
      setStatus("Couldn't reach the server to load your documents and reminders.");
    }
  }, []);

  // Separate from `load` so an older server without Workspace images still lists documents and reminders.
  const loadImages = useCallback(async () => {
    try {
      setImages(await listWorkspaceImages());
    } catch {
      /* keep what is shown; actions report their own errors */
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  useEffect(() => {
    void loadImages();
  }, [loadImages, refreshKey]);

  useEffect(() => {
    const controller = new AbortController();
    getImageLimits(controller.signal)
      .then(setImageLimits)
      .catch(() => {
        /* keep the defaults; the server checks every upload */
      });
    return () => controller.abort();
  }, []);

  // Images expire on the server: refresh the list (and its "expires in") while the panel is open.
  useEffect(() => {
    if (!open || images.length === 0) return;
    const id = setInterval(() => void loadImages(), 60_000);
    return () => clearInterval(id);
  }, [open, images.length, loadImages]);

  const imageProblem = (err: unknown, fallback: string) => {
    if (err instanceof ApiError && err.status === 404) void loadImages();
    return err instanceof Error && err.message ? err.message : fallback;
  };

  const handlePickImages = async (event: ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (picked.length === 0) return;

    setImageBusy(true);
    setStatus(null);
    const added: string[] = [];
    const problems: string[] = [];
    let held = images.length;
    for (const file of picked) {
      const problem = checkWorkspaceImageFile(file, imageLimits, held);
      if (problem) {
        problems.push(problem);
        continue;
      }
      try {
        await uploadWorkspaceImage(file);
        added.push(file.name || "image");
        held += 1;
      } catch (err) {
        const reason = err instanceof ApiError ? uploadErrorMessage(err.status, err.message) : "the upload failed.";
        problems.push(`${file.name || "The image"}: ${reason}`);
      }
    }
    const done = added.length > 0 ? `Added ${added.join(", ")}. Ask Alfred about ${added.length === 1 ? "it" : "them"} by voice or text.` : "";
    setStatus([done, ...problems].filter(Boolean).join(" ") || null);
    await loadImages();
    setImageBusy(false);
  };

  const handleSelectImage = async (image: WorkspaceImage) => {
    setStatus(null);
    try {
      const updated = await selectWorkspaceImage(image.id, !image.selected);
      setImages((prev) => prev.map((i) => (i.id === updated.id ? updated : i)));
    } catch (err) {
      setStatus(`Couldn't select ${image.name}: ${imageProblem(err, "the server could not be reached.")}`);
    }
  };

  const handleRemoveImage = async (image: WorkspaceImage) => {
    setRemovingId(image.id);
    setStatus(null);
    try {
      await deleteWorkspaceImage(image.id);
      setConfirmingId(null);
      setStatus(`Removed ${image.name}.`);
      await loadImages();
    } catch (err) {
      setStatus(`Couldn't remove ${image.name}: ${imageProblem(err, "the server could not be reached.")}`);
    } finally {
      setRemovingId(null);
    }
  };

  const markUnavailable = (id: string) => setUnavailable((prev) => (prev.has(id) ? prev : new Set(prev).add(id)));

<<<<<<< HEAD
  useEffect(() => {
    if (selected?.type === "file" && files.some((file) => file.id === selected.id)) return;
    if (selected?.type === "image" && images.some((image) => image.id === selected.id)) return;
    if (selected?.type === "reminder" && reminders.some((reminder) => String(reminder.id) === selected.id)) return;
    const file = files[0];
    const image = images[0];
    const reminder = reminders[0];
    setSelected(file ? { type: "file", id: file.id } : image ? { type: "image", id: image.id } : reminder ? { type: "reminder", id: String(reminder.id) } : null);
  }, [files, images, reminders, selected]);

=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  const handlePick = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    setBusy(true);
    setStatus(null);
    try {
      await uploadFile(file);
      setStatus(`Uploaded ${file.name}. Ask Alfred about it.`);
      await load();
    } catch (err) {
      setStatus(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  };

  // The list only changes after the backend confirms the deletion, then it is re-read from the server.
  const handleRemove = async (file: FileInfo) => {
    setRemovingId(file.id);
    setStatus(null);
    try {
      await deleteFile(file.id);
      setConfirmingId(null);
      setStatus(`Removed ${file.name}.`);
      await load();
    } catch (err) {
      setStatus(err instanceof Error ? `Couldn't remove ${file.name}: ${err.message}` : `Couldn't remove ${file.name}.`);
    } finally {
      setRemovingId(null);
    }
  };

<<<<<<< HEAD
  const selectedFile = selected?.type === "file" ? files.find((file) => file.id === selected.id) : undefined;
  const selectedImage = selected?.type === "image" ? images.find((image) => image.id === selected.id) : undefined;
  const selectedReminder = selected?.type === "reminder" ? reminders.find((reminder) => String(reminder.id) === selected.id) : undefined;
  return (
    <section className={`workspace workspace--panel ${open ? "workspace--open" : ""}`} aria-hidden={!open} aria-label="Workspace">
      <header className="workspace__panel-head"><div><h2>Workspace</h2><span>{plural(files.length, "document")} · {plural(images.length, "image")} · {plural(reminders.length, "reminder")}</span></div><button type="button" onClick={onClose} aria-label="Close Workspace">×</button></header>
      <div className="workspace__body">
          <div className="workspace__column">
            <div className="workspace__heading">
              <h2>Files and images</h2>
=======
  return (
    <section className="workspace">
      <button
        type="button"
        className="workspace__toggle"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <span>Workspace</span>
        <span className="workspace__summary">
          {plural(files.length, "document")}, {images.length > 0 && `${plural(images.length, "image")}, `}
          {plural(reminders.length, "reminder")}
        </span>
      </button>

      {open && (
        <div className="workspace__body">
          <div className="workspace__column">
            <div className="workspace__heading">
              <h2>Documents</h2>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
              <button type="button" onClick={() => inputRef.current?.click()} disabled={busy}>
                {busy ? "Uploading" : "Upload"}
              </button>
              <input
                ref={inputRef}
                type="file"
                accept=".pdf,.docx,.txt"
                onChange={handlePick}
                hidden
                aria-label="Upload a PDF, DOCX or TXT document"
              />
            </div>
            {files.length === 0 ? (
              <p className="workspace__empty">Upload a PDF, DOCX or TXT file, then ask Alfred about it.</p>
            ) : (
              <ul className="workspace__list">
                {files.map((file) => (
                  <li key={file.id}>
<<<<<<< HEAD
                    <button type="button" className="workspace__select" aria-current={selectedFile?.id === file.id} onClick={() => setSelected({ type: "file", id: file.id })}><span className="workspace__name">{file.name}</span></button>
=======
                    <span className="workspace__name">{file.name}</span>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
                    <span className="workspace__meta">{formatSize(file.size_bytes)}</span>
                    {confirmingId === file.id ? (
                      <span className="workspace__remove-confirm" role="group" aria-label={`Remove ${file.name}?`}>
                        <button type="button" onClick={() => void handleRemove(file)} disabled={removingId === file.id}>
                          {removingId === file.id ? "Removing" : "Remove"}
                        </button>
                        <button type="button" onClick={() => setConfirmingId(null)} disabled={removingId === file.id}>
                          Keep
                        </button>
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="workspace__remove"
                        onClick={() => setConfirmingId(file.id)}
                        aria-label={`Remove ${file.name}`}
                        title="Remove document"
                      >
                        <svg viewBox="0 0 16 16" width="10" height="10" aria-hidden="true" focusable="false">
                          <path d="M3 3l10 10M13 3L3 13" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                        </svg>
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}

            <div className="workspace__heading workspace__heading--images">
              <h3>Images</h3>
              <button type="button" onClick={() => imageInputRef.current?.click()} disabled={imageBusy}>
                {imageBusy ? "Uploading" : "Add image"}
              </button>
              <input
                ref={imageInputRef}
                type="file"
                accept={IMAGE_ACCEPT}
                multiple
                onChange={handlePickImages}
                hidden
                aria-label="Add PNG, JPEG, WebP or GIF images to the Workspace"
              />
            </div>
            {images.length === 0 ? (
              <p className="workspace__empty">Add a PNG, JPEG, WebP or GIF image, then ask Alfred about it by voice or text.</p>
            ) : (
              <ul className="workspace__list workspace__images" aria-label="Workspace images">
                {images.map((image) => {
                  const url = workspaceImageUrl(image.id);
                  const missing = unavailable.has(image.id);
                  return (
<<<<<<< HEAD
                    <li key={image.id} className={`${image.selected ? "workspace__image--selected" : ""} ${selectedImage?.id === image.id ? "workspace__item--active" : ""}`}>
=======
                    <li key={image.id} className={image.selected ? "workspace__image--selected" : undefined}>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
                      <button
                        type="button"
                        className="workspace__thumb"
                        onClick={() => !missing && setViewing({ url, name: image.name })}
                        aria-label={missing ? `${image.name} is no longer available` : `View ${image.name}`}
                        title={missing ? "No longer available" : image.name}
                      >
                        {missing ? <span aria-hidden="true">—</span> : <img src={url} alt="" onError={() => markUnavailable(image.id)} />}
                      </button>
                      <span className="workspace__image-info">
<<<<<<< HEAD
                        <button type="button" className="workspace__select" aria-current={selectedImage?.id === image.id} onClick={() => setSelected({ type: "image", id: image.id })}><span className="workspace__name">{image.name}</span></button>
=======
                        <span className="workspace__name">{image.name}</span>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
                        <span className="workspace__meta">
                          {missing
                            ? "no longer available"
                            : `${image.source_type} · ${image.width}×${image.height} · ${formatSize(image.size_bytes)} · ${expiryLabel(image.expires_in_seconds)}`}
                        </span>
                      </span>
                      {confirmingId === image.id ? (
                        <span className="workspace__remove-confirm" role="group" aria-label={`Remove ${image.name}?`}>
                          <button type="button" onClick={() => void handleRemoveImage(image)} disabled={removingId === image.id}>
                            {removingId === image.id ? "Removing" : "Remove"}
                          </button>
                          <button type="button" onClick={() => setConfirmingId(null)} disabled={removingId === image.id}>
                            Keep
                          </button>
                        </span>
                      ) : (
                        <span className="workspace__image-actions">
                          <button
                            type="button"
                            onClick={() => void handleSelectImage(image)}
                            aria-pressed={image.selected}
                            disabled={missing}
                            title="Selected images are the ones Alfred uses when you say “the image I selected”"
                          >
                            {image.selected ? "Selected" : "Select"}
                          </button>
                          {onAskImage && (
                            <button
                              type="button"
                              onClick={() => onAskImage({ id: image.id, name: image.name, url })}
                              disabled={missing}
                              title="Ask Alfred to describe this image"
                            >
                              Ask
                            </button>
                          )}
                          <button
                            type="button"
                            className="workspace__remove"
                            onClick={() => setConfirmingId(image.id)}
                            aria-label={`Remove ${image.name}`}
                            title="Remove image"
                          >
                            <svg viewBox="0 0 16 16" width="10" height="10" aria-hidden="true" focusable="false">
                              <path d="M3 3l10 10M13 3L3 13" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                            </svg>
                          </button>
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

<<<<<<< HEAD
          <div className="workspace__column workspace__detail">
            <div className="workspace__heading"><h2>Selected item</h2></div>
            {selectedFile ? <div className="workspace__selected-content"><span className="workspace__file-glyph" aria-hidden="true">DOC</span><h3>{selectedFile.name}</h3><p>{formatSize(selectedFile.size_bytes)} · Added {new Date(selectedFile.uploaded_at).toLocaleString()}</p><p>Ask ALFRED about this document to search its contents.</p></div> : selectedImage ? <div className="workspace__selected-content"><button className="workspace__preview" type="button" onClick={() => !unavailable.has(selectedImage.id) && setViewing({ url: workspaceImageUrl(selectedImage.id), name: selectedImage.name })}><img src={workspaceImageUrl(selectedImage.id)} alt={selectedImage.name} onError={() => markUnavailable(selectedImage.id)} /></button><h3>{selectedImage.name}</h3><p>{selectedImage.source_type} · {selectedImage.width} × {selectedImage.height} · {formatSize(selectedImage.size_bytes)} · {expiryLabel(selectedImage.expires_in_seconds)}</p><div className="workspace__detail-actions"><button type="button" onClick={() => void handleSelectImage(selectedImage)}>{selectedImage.selected ? "Unselect" : "Select"}</button><button type="button" onClick={() => onAskImage?.({ id: selectedImage.id, name: selectedImage.name, url: workspaceImageUrl(selectedImage.id) })}>Ask ALFRED</button></div></div> : selectedReminder ? <div className="workspace__selected-content"><h3>{selectedReminder.title}</h3><p>Due {new Date(selectedReminder.due_utc).toLocaleString()}</p></div> : <p className="workspace__empty">Select a document or image to see its details.</p>}
=======
          <div className="workspace__column">
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
            <div className="workspace__heading">
              <h2>Reminders</h2>
            </div>
            {reminders.length === 0 ? (
              <p className="workspace__empty">No upcoming reminders. Ask Alfred to set one.</p>
            ) : (
              <ul className="workspace__list">
                {reminders.map((reminder) => (
<<<<<<< HEAD
                  <li key={reminder.id} className={selected?.type === "reminder" && selected.id === String(reminder.id) ? "workspace__item--active" : undefined}>
                    <button type="button" className="workspace__select" aria-current={selected?.type === "reminder" && selected.id === String(reminder.id)} onClick={() => setSelected({ type: "reminder", id: String(reminder.id) })}>
                    <span className="workspace__name">{reminder.title}</span>
                    <span className="workspace__meta">{new Date(reminder.due_utc).toLocaleString()}</span>
                    </button>
=======
                  <li key={reminder.id}>
                    <span className="workspace__name">{reminder.title}</span>
                    <span className="workspace__meta">{new Date(reminder.due_utc).toLocaleString()}</span>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
                  </li>
                ))}
              </ul>
            )}
          </div>

          <p className="workspace__memory">
            <span>Memory</span>
            <span>{memorySummary(memory)}</span>
          </p>

          {status && <p className="workspace__status">{status}</p>}
        </div>
<<<<<<< HEAD
=======
      )}
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      {viewing && <ImageViewer image={viewing} onClose={() => setViewing(null)} />}
    </section>
  );
}
