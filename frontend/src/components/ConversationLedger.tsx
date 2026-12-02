<<<<<<< HEAD
import { useEffect, useMemo, useRef, useState } from "react";
import type { LedgerEntry, LedgerImage } from "../types";
import ReactMarkdown from "react-markdown";
import { ImageViewer } from "./ImageViewer";
import {
  conversationSummary,
  countLabel,
  errorMessageOf,
  formatSubmittedAt,
  fullSubmittedAt,
  groupLedgerByDay,
  isLongEntry,
} from "../utils/history";
=======
import { useState } from "react";
import type { LedgerEntry, LedgerImage } from "../types";
import ReactMarkdown from "react-markdown";
import { ImageViewer } from "./ImageViewer";
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
import "./ConversationLedger.css";

interface ConversationLedgerProps {
  entries: LedgerEntry[];
<<<<<<< HEAD
  /** ALFRED is working on the newest message: a quiet placeholder shows where the answer will appear. */
  busy?: boolean;
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
}

const ROLE_LABEL: Record<LedgerEntry["role"], string> = {
  user: "You",
  alfred: "Alfred",
  system: "Note",
};

<<<<<<< HEAD
/** The message text; a long one is folded behind "Show more" so it cannot push the rest of the History away. */
function EntryText({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const long = isLongEntry(text);
  return (
    <>
      <div className={`ledger__text ${long && !expanded ? "ledger__text--clamped" : ""}`}>
        <ReactMarkdown>{text}</ReactMarkdown>
      </div>
      {long && (
        <button type="button" className="ledger__more" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
          {expanded ? "Show less" : "Show more"}
        </button>
      )}
    </>
  );
}

export function ConversationLedger({ entries, busy = false }: ConversationLedgerProps) {
  // Phase 6: the image opened from a thumbnail, if any.
  const [viewing, setViewing] = useState<LedgerImage | null>(null);
  const listRef = useRef<HTMLOListElement | null>(null);
  const stickRef = useRef(true);
  const [away, setAway] = useState(false);
  const rows = useMemo(() => groupLedgerByDay(entries), [entries]);
  const summary = useMemo(() => conversationSummary(entries), [entries]);

  // Stay at the newest message while the reader is at the bottom; leave them alone (and offer a way back) otherwise.
  useEffect(() => {
    const list = listRef.current;
    if (list && stickRef.current) list.scrollTop = list.scrollHeight;
  }, [entries.length, busy]);

  const onScroll = () => {
    const list = listRef.current;
    if (!list) return;
    const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 48;
    stickRef.current = atBottom;
    setAway((was) => (was === !atBottom ? was : !atBottom));
  };
  const jumpToLatest = () => {
    const list = listRef.current;
    if (list) list.scrollTo({ top: list.scrollHeight, behavior: "smooth" });
  };

  if (entries.length === 0) {
    return (
      <div className="ledger-panel ledger-panel--empty">
        <div className="ledger--empty" role="status">
          <svg className="ledger__empty-glyph" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">
            <path d="M4 5.5h16v10H12l-4 3.5v-3.5H4z" fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round" />
          </svg>
          <p className="ledger__empty-title">Nothing said yet</p>
          <p className="ledger__empty-hint">Press the dial and ask ALFRED something. The conversation appears here.</p>
        </div>
=======
export function ConversationLedger({ entries }: ConversationLedgerProps) {
  // Phase 6: the image opened from a thumbnail, if any.
  const [viewing, setViewing] = useState<LedgerImage | null>(null);

  if (entries.length === 0) {
    return (
      <div className="ledger ledger--empty">
        <p>Nothing said yet. Press the dial and ask ALFRED something.</p>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      </div>
    );
  }

<<<<<<< HEAD
  const started = summary?.startedAt ? formatSubmittedAt(summary.startedAt) : null;

  return (
    <div className="ledger-panel">
      {summary && (
        <header className="ledger__summary">
          <h3 className="ledger__title" title={summary.title}>
            {summary.title}
          </h3>
          <p className="ledger__subtitle">
            {countLabel(summary.messages)}
            {started && (
              <>
                <span aria-hidden="true"> · </span>
                <time dateTime={summary.startedAt ?? undefined} title={fullSubmittedAt(summary.startedAt) ?? undefined}>
                  started {started}
                </time>
              </>
            )}
          </p>
        </header>
      )}
      <ol className="ledger" ref={listRef} onScroll={onScroll} aria-label="Messages" aria-busy={busy}>
        {rows.map((row) => {
          if (row.type === "day") {
            return (
              <li key={`day-${row.key}`} className="ledger__day" aria-label={row.label}>
                <span>{row.label}</span>
              </li>
            );
          }
          const { entry } = row;
          const failure = errorMessageOf(entry);
          return (
            <li key={entry.id} className={`ledger__entry ledger__entry--${entry.role} ${failure !== null ? "ledger__entry--error" : ""}`}>
              <span className="ledger__index" aria-hidden="true">
                {String(row.number).padStart(3, "0")}
              </span>
              <div className="ledger__body">
                <span className="ledger__role">
                  {failure !== null ? "Error" : ROLE_LABEL[entry.role]}
                  {entry.at && (
                    // Phase 8: when the user submitted this message (local time), and the model that handled it.
                    <span className="ledger__meta">
                      {" · "}
                      <time dateTime={entry.at} title={fullSubmittedAt(entry.at) ?? undefined}>
                        {formatSubmittedAt(entry.at)}
                      </time>
                      {entry.model && <span className="ledger__model"> · {entry.model}</span>}
                    </span>
                  )}
                </span>
                {entry.images && entry.images.length > 0 && (
                  <div className="ledger__images">
                    {entry.images.map((image, i) => (
                      <button
                        key={`${entry.id}-${i}`}
                        type="button"
                        className="ledger__image"
                        onClick={() => setViewing(image)}
                        aria-label={`View ${image.name}`}
                        title={image.name}
                      >
                        <img src={image.url} alt={image.name} />
                      </button>
                    ))}
                  </div>
                )}
                {failure !== null ? <p className="ledger__error-text">{failure}</p> : <EntryText text={entry.text} />}
              </div>
            </li>
          );
        })}
        {busy && (
          <li className="ledger__entry ledger__entry--alfred ledger__entry--pending" aria-live="polite">
            <span className="ledger__index" aria-hidden="true" />
            <div className="ledger__body">
              <span className="ledger__role">Alfred</span>
              <span className="ledger__skeleton" aria-hidden="true" />
              <span className="ledger__sr">ALFRED is working on your request</span>
            </div>
          </li>
        )}
        {away && (
          <li className="ledger__jump" role="presentation">
            <button type="button" onClick={jumpToLatest}>
              Jump to latest
            </button>
          </li>
        )}
      </ol>
      {viewing && <ImageViewer image={viewing} onClose={() => setViewing(null)} />}
    </div>
=======
  return (
    <ol className="ledger">
      {entries.map((entry, index) => (
        <li key={entry.id} className={`ledger__entry ledger__entry--${entry.role}`}>
          <span className="ledger__index">{String(index + 1).padStart(3, "0")}</span>
          <div className="ledger__body">
            <span className="ledger__role">{ROLE_LABEL[entry.role]}</span>
            {entry.images && entry.images.length > 0 && (
              <div className="ledger__images">
                {entry.images.map((image, i) => (
                  <button
                    key={`${entry.id}-${i}`}
                    type="button"
                    className="ledger__image"
                    onClick={() => setViewing(image)}
                    aria-label={`View ${image.name}`}
                    title={image.name}
                  >
                    <img src={image.url} alt={image.name} />
                  </button>
                ))}
              </div>
            )}
            <div className="ledger__text">
              <ReactMarkdown>{entry.text}</ReactMarkdown>
            </div>
          </div>
        </li>
      ))}
      {viewing && <ImageViewer image={viewing} onClose={() => setViewing(null)} />}
    </ol>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  );
}
