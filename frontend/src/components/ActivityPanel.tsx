<<<<<<< HEAD
import { useEffect, useMemo, useRef, useState } from "react";
import type { ActivityEvent, ActivityStatus, PendingConfirmation, ProactiveNotification } from "../types";
import type { WorkflowsController } from "../hooks/useWorkflows";
import { formatClock, formatDuration, groupActivity, isLongDetail, summarizeGroup } from "../utils/activity";
import { NotificationList } from "./NotificationList";
=======
import { useEffect, useRef } from "react";
import type { ActivityEvent, ActivityStatus, PendingConfirmation } from "../types";
import type { WorkflowsController } from "../hooks/useWorkflows";
import { formatDuration } from "../utils/activity";
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
import { WorkflowCard } from "./WorkflowCard";
import "./ActivityPanel.css";

interface ActivityPanelProps {
  open: boolean;
  events: ActivityEvent[];
  /** True while a request is in flight (the backend does not stream per-tool progress). */
  busy: boolean;
<<<<<<< HEAD
  pending?: PendingConfirmation | null;
  onApprove?: () => void;
  onReject?: () => void;
  onClose: () => void;
  /** Phase 5: workflows to show above the activity list (omit for the original panel). */
  workflows?: WorkflowsController;
  /** Phase 8: unread proactive notifications, shown above the workflows (omit for the original panel). */
  notifications?: {
    items: ProactiveNotification[];
    onAcknowledge: (id: number) => void;
    onAcknowledgeAll: () => void;
    onOpenTask?: (taskId: string) => void;
  };
=======
  pending: PendingConfirmation | null;
  onApprove: () => void;
  onReject: () => void;
  onClose: () => void;
  /** Phase 5: workflows to show above the activity list (omit for the original panel). */
  workflows?: WorkflowsController;
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
}

const STATUS_LABEL: Record<ActivityStatus, string> = {
  pending: "Pending",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  waiting: "Waiting for approval",
};

const APPROVAL_LABEL = { required: "Approval required", approved: "Approved", declined: "Declined" } as const;

<<<<<<< HEAD
const KIND_LABEL: Record<ActivityEvent["kind"], string> = {
  tool: "Tool",
  memory: "Memory",
  vision: "Vision",
  error: "Error",
  schedule: "Schedule",
};

/** One small monochrome glyph per kind of activity (12x12, stroke only), so types read at a glance. */
const KIND_GLYPH: Record<ActivityEvent["kind"], string> = {
  tool: "M2.5 3.5 5 6 2.5 8.5M6.5 9h3",
  memory: "M2 3h8M2 6h8M2 9h5",
  vision: "M1 6s2-3.5 5-3.5S11 6 11 6s-2 3.5-5 3.5S1 6 1 6zM6 4.8a1.2 1.2 0 1 0 0 2.4 1.2 1.2 0 0 0 0-2.4z",
  error: "M6 2 11 10H1zM6 5v2.4M6 8.7v.1",
  schedule: "M6 1.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM6 3.5V6l1.8 1.2",
};

function KindGlyph({ kind }: { kind: ActivityEvent["kind"] }) {
  return (
    <svg className="activity__glyph" viewBox="0 0 12 12" width="11" height="11" aria-hidden="true" focusable="false">
      <path d={KIND_GLYPH[kind]} fill="none" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** A step's detail: short text inline; a long one (or a multi-line error) folded behind "Show more". */
function Detail({ text, failed }: { text: string; failed: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const long = isLongDetail(text);
  return (
    <div className={`activity__detail-wrap ${failed ? "activity__detail-wrap--error" : ""}`}>
      <p className={`activity__detail ${long && !expanded ? "activity__detail--clamped" : ""} ${expanded ? "activity__detail--full" : ""}`}>{text}</p>
      {long && (
        <button type="button" className="activity__more" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
          {expanded ? "Show less" : "Show more"}
        </button>
      )}
    </div>
  );
}

function Row({ event, pending, onApprove, onReject }: { event: ActivityEvent; pending: PendingConfirmation | null } & Pick<ActivityPanelProps, "onApprove" | "onReject">) {
  const awaiting = event.status === "waiting" && pending !== null && pending.tool_name === event.name;
  const time = formatClock(event.at);
  return (
    <li className={`activity__item activity__item--${event.status}`}>
      <span className={`activity__mark activity__mark--${event.status}`} aria-hidden="true" />
      <div className="activity__body">
        <p className="activity__line">
          <span className="activity__name" title={event.name}>
            {event.name}
          </span>
          <span className={`activity__status activity__status--${event.status}`}>{STATUS_LABEL[event.status]}</span>
        </p>
        <p className="activity__meta">
          <span className="activity__kind">
            <KindGlyph kind={event.kind} />
            {KIND_LABEL[event.kind]}
          </span>
          {time && (
            <>
              <span aria-hidden="true"> · </span>
              <time dateTime={event.at}>{time}</time>
            </>
          )}
          {event.durationMs !== undefined && (
            <>
              <span aria-hidden="true"> · </span>
              <span className="activity__duration">{formatDuration(event.durationMs)}</span>
            </>
          )}
        </p>
        {event.approval && <p className="activity__approval">{APPROVAL_LABEL[event.approval]}</p>}
        {event.detail && <Detail text={event.detail} failed={event.status === "failed"} />}
=======
function Row({ event, pending, onApprove, onReject }: { event: ActivityEvent; pending: PendingConfirmation | null } & Pick<ActivityPanelProps, "onApprove" | "onReject">) {
  const awaiting = event.status === "waiting" && pending !== null && pending.tool_name === event.name;
  return (
    <li className="activity__item">
      <span className={`activity__mark activity__mark--${event.status}`} aria-hidden="true" />
      <div className="activity__body">
        <p className="activity__line">
          <span className="activity__name">{event.name}</span>
          <span className="activity__status">
            {STATUS_LABEL[event.status]}
            {event.durationMs !== undefined && <span className="activity__duration"> · {formatDuration(event.durationMs)}</span>}
          </span>
        </p>
        {event.approval && <p className="activity__detail">{APPROVAL_LABEL[event.approval]}</p>}
        {event.detail && <p className="activity__detail">{event.detail}</p>}
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
        {awaiting && (
          <div className="activity__actions">
            <button type="button" onClick={onApprove}>
              Approve
            </button>
            <button type="button" onClick={onReject}>
              Reject
            </button>
          </div>
        )}
      </div>
    </li>
  );
}

<<<<<<< HEAD
export function ActivityPanel({ open, events, busy, pending = null, onApprove, onReject, onClose, workflows, notifications }: ActivityPanelProps) {
  const hasNotes = Boolean(notifications && notifications.items.length > 0);
  const hasWorkflows = Boolean(workflows && workflows.workflows.length > 0);
  const listRef = useRef<HTMLOListElement | null>(null);
  const groups = groupActivity(events);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const selected = useMemo(() => groups.find((group) => group.key === selectedKey) ?? groups[groups.length - 1] ?? null, [groups, selectedKey]);
  useEffect(() => { if (groups.length && !groups.some((group) => group.key === selectedKey)) setSelectedKey(groups[groups.length - 1].key); }, [groups, selectedKey]);

  useEffect(() => {
    const list = listRef.current;
    if (open && list) list.scrollTop = 0;
=======
export function ActivityPanel({ open, events, busy, pending, onApprove, onReject, onClose, workflows }: ActivityPanelProps) {
  const listRef = useRef<HTMLOListElement | null>(null);

  useEffect(() => {
    const list = listRef.current;
    if (open && list) list.scrollTop = list.scrollHeight;
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  }, [open, events.length, busy]);

  return (
    <aside id="activity-panel" className={`activity ${open ? "activity--open" : ""}`} aria-hidden={!open} aria-label="Agent activity">
      <header className="activity__header">
<<<<<<< HEAD
        <div className="activity__heading"><h2>Agent Activity</h2><span>{groups.length} {groups.length === 1 ? "run" : "runs"}</span></div>
=======
        <h2>Agent activity</h2>
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
        <button type="button" onClick={onClose} aria-label="Close activity" tabIndex={open ? 0 : -1}>
          <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true" focusable="false">
            <path d="M3 3l10 10M13 3L3 13" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        </button>
      </header>
<<<<<<< HEAD
      <div className="activity__layout">
        <div className="activity__rail">
          <div className="activity__rail-label"><span>RECENT RUNS</span><span>{groups.length}</span></div>
          <ol className="activity__list" ref={listRef} role="listbox" aria-busy={busy} aria-label="Agent runs">
            {events.length === 0 && !busy && !hasWorkflows && !hasNotes && <li className="activity__empty"><KindGlyph kind="tool"/><span className="activity__empty-title">No activity yet</span><span className="activity__empty-hint">Tool calls, approvals and results appear here as ALFRED works.</span></li>}
            {[...groups].reverse().map((group) => (
              <li key={group.key} className="activity__run-wrap">
                <button type="button" role="option" aria-selected={selected?.key === group.key} className={`activity__run ${selected?.key === group.key ? "activity__run--selected" : ""}`} onClick={() => setSelectedKey(group.key)}>
                  <span className={`activity__run-mark ${group.open ? "activity__run-mark--running" : group.failed ? "activity__run-mark--failed" : ""}`} />
                  <span className="activity__run-copy"><strong>{group.label}</strong><span>{group.events[group.events.length - 1]?.name ?? "Agent request"}</span></span>
                  <span className="activity__run-meta"><span>{formatClock(group.at) ?? "—"}</span><span>{summarizeGroup(group)}</span></span>
                </button>
              </li>
            ))}
            {busy && <li className="activity__run activity__run--busy"><span className="activity__run-mark activity__run-mark--running"/><span className="activity__run-copy"><strong>Current request</strong><span>In progress</span></span></li>}
          </ol>
        </div>
        <section className="activity__detail" aria-label={selected ? `${selected.label} details` : "Activity details"} aria-busy={busy}>
          {selected ? <>
            <div className="activity__detail-head"><div><h3>{selected.label}</h3><p>{selected.events.length} steps{selected.durationMs ? ` · ${formatDuration(selected.durationMs)}` : ""}{selected.at ? ` · ${formatClock(selected.at)}` : ""}</p></div><span className={`activity__detail-status ${selected.open ? "is-running" : selected.failed ? "is-failed" : ""}`}>{selected.open ? "Running" : selected.failed ? "Failed" : "Completed"}</span></div>
            <ol className="activity__trace" aria-label="Execution trace">
              {selected.events.map((event) => <Row key={event.id} event={event} pending={pending} onApprove={onApprove} onReject={onReject} />)}
            </ol>
          </> : <div className="activity__empty"><KindGlyph kind="tool"/><span className="activity__empty-title">{busy ? "Request in progress" : "No run selected"}</span><span className="activity__empty-hint">Execution details will appear here.</span></div>}
          {notifications && hasNotes && <div className="activity__extras"><NotificationList notifications={notifications.items} onAcknowledge={notifications.onAcknowledge} onAcknowledgeAll={notifications.onAcknowledgeAll} onOpenTask={notifications.onOpenTask}/></div>}
          {workflows && workflows.workflows.length > 0 && <div className="activity__extras">{workflows.workflows.map((workflow) => <WorkflowCard key={workflow.id} workflow={workflow} onApprove={() => workflows.answerApproval(workflow, true)} onReject={() => workflows.answerApproval(workflow, false)} onCancel={() => workflows.cancel(workflow)} onResume={(retryFailed) => workflows.resume(workflow, retryFailed)} onDismiss={() => workflows.dismiss(workflow.id)}/>)}{workflows.actionError && <p className="activity__alert" role="alert"><KindGlyph kind="error"/><span>{workflows.actionError}</span></p>}</div>}
        </section>
      </div>
      {/* Keep the complete event list represented in the selected run trace. */}
      <ol className="activity__legacy-source" aria-hidden="true">
        {groups.map((group) => (
          <li key={`trace-${group.key}`} className="activity__group">
            <header className="activity__group-head">
              <span className="activity__group-label">{group.label}</span>
              <span className="activity__group-summary">
                {formatClock(group.at) && <time dateTime={group.at}>{formatClock(group.at)}</time>}
                {formatClock(group.at) && " · "}
                {summarizeGroup(group)}
              </span>
            </header>
            <ol className="activity__steps">
              {group.events.map((event) => (
                <Row key={event.id} event={event} pending={pending} onApprove={onApprove} onReject={onReject} />
              ))}
            </ol>
          </li>
        ))}
=======
      {workflows && workflows.workflows.length > 0 && (
        <div className="activity__workflows">
          {workflows.workflows.map((workflow) => (
            <WorkflowCard
              key={workflow.id}
              workflow={workflow}
              onApprove={() => workflows.answerApproval(workflow, true)}
              onReject={() => workflows.answerApproval(workflow, false)}
              onCancel={() => workflows.cancel(workflow)}
              onResume={(retryFailed) => workflows.resume(workflow, retryFailed)}
              onDismiss={() => workflows.dismiss(workflow.id)}
            />
          ))}
          {workflows.actionError && <p className="activity__detail activity__workflow-error">{workflows.actionError}</p>}
        </div>
      )}
      <ol className="activity__list" ref={listRef}>
        {events.length === 0 && !busy && !(workflows && workflows.workflows.length > 0) && <li className="activity__empty">No activity yet.</li>}
        {events.map((event) => (
          <Row key={event.id} event={event} pending={pending} onApprove={onApprove} onReject={onReject} />
        ))}
        {busy && (
          <li className="activity__item">
            <span className="activity__mark activity__mark--running" aria-hidden="true" />
            <div className="activity__body">
              <p className="activity__line">
                <span className="activity__name">Request</span>
                <span className="activity__status">{STATUS_LABEL.running}</span>
              </p>
            </div>
          </li>
        )}
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      </ol>
    </aside>
  );
}
