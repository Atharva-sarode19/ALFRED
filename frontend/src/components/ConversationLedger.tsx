import { useState } from "react";
import type { LedgerEntry, LedgerImage } from "../types";
import ReactMarkdown from "react-markdown";
import { ImageViewer } from "./ImageViewer";
import "./ConversationLedger.css";

interface ConversationLedgerProps {
  entries: LedgerEntry[];
}

const ROLE_LABEL: Record<LedgerEntry["role"], string> = {
  user: "You",
  alfred: "Alfred",
  system: "Note",
};

export function ConversationLedger({ entries }: ConversationLedgerProps) {
  // Phase 6: the image opened from a thumbnail, if any.
  const [viewing, setViewing] = useState<LedgerImage | null>(null);

  if (entries.length === 0) {
    return (
      <div className="ledger ledger--empty">
        <p>Nothing said yet. Press the dial and ask ALFRED something.</p>
      </div>
    );
  }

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
  );
}
