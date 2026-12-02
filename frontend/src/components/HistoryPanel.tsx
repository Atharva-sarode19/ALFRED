import { useMemo, useState } from "react";
import type { LedgerEntry } from "../types";
import { conversationSummary, formatSubmittedAt, fullSubmittedAt } from "../utils/history";
import { ConversationLedger } from "./ConversationLedger";
import "./HistoryPanel.css";

interface Props {
  open: boolean;
  entries: LedgerEntry[];
  busy: boolean;
  onClose: () => void;
  onResume: () => void;
}

/** A focused history browser for the conversation data the current session actually owns. */
export function HistoryPanel({ open, entries, busy, onClose, onResume }: Props) {
  const [query, setQuery] = useState("");
  const summary = useMemo(() => conversationSummary(entries), [entries]);
  const first = entries.find((entry) => entry.role === "user");
  const matches = !query.trim() || entries.some((entry) => entry.text.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const preview = entries.find((entry) => entry.role === "alfred")?.text ?? first?.text ?? "No messages yet";
  const messageCount = entries.filter((entry) => entry.role !== "system").length;
  const start = first?.at ? formatSubmittedAt(first.at) : null;

  return (
    <section id="history-sheet" className={`history-panel ${open ? "history-panel--open" : ""}`} aria-hidden={!open} aria-label="Conversation history">
      <header className="history-panel__head">
        <div className="history-panel__heading"><h2>History</h2><span>{summary ? "1 conversation" : "0 conversations"}</span></div>
        <button type="button" className="history-panel__close" onClick={onClose} aria-label="Close history" tabIndex={open ? 0 : -1}>×</button>
      </header>
      {!summary ? (
        <div className="history-panel__empty" role="status">
          <span className="history-panel__empty-icon" aria-hidden="true">▤</span>
          <h3>No conversations yet</h3>
          <p>Speak to ALFRED or switch to Type below to start your first thread. Past sessions will appear here chronologically.</p>
        </div>
      ) : (
        <div className="history-panel__layout">
          <aside className="history-panel__rail" aria-label="Conversation list">
            <label className="history-panel__search"><span aria-hidden="true">⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search conversations…" aria-label="Search conversations" /></label>
            <div className="history-panel__list-scroll">
              <div className="history-panel__group-label"><span>{start ? new Date(first!.at!).toLocaleDateString(undefined, { month: "short", day: "numeric" }).toUpperCase() : "CURRENT"}</span><span>1</span></div>
              {matches ? <button type="button" className="history-panel__item" aria-current="true">
                <span className="history-panel__item-copy"><strong>{summary.title}</strong><span>{preview}</span></span>
                <span className="history-panel__item-meta"><time dateTime={first?.at} title={fullSubmittedAt(first?.at) ?? undefined}>{start ? new Date(first!.at!).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }) : "Now"}</time><span>{messageCount} msg</span></span>
              </button> : <div className="history-panel__no-results" role="status"><strong>No matching conversations</strong><span>Try another keyword or clear your search filter.</span></div>}
            </div>
          </aside>
          <div className="history-panel__detail">
            <div className="history-panel__detail-head"><div><h3>{summary.title}</h3><p>{messageCount} messages{start && <> · started <time dateTime={first?.at} title={fullSubmittedAt(first?.at) ?? undefined}>{start}</time></>}</p></div><button type="button" onClick={onResume}>Resume</button></div>
            <div className="history-panel__transcript"><ConversationLedger entries={entries} busy={busy} /></div>
          </div>
        </div>
      )}
    </section>
  );
}
