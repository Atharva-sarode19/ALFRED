import { useCallback, useEffect, useState } from "react";
import type { ProactiveController } from "../hooks/useProactive";
import { answerWorkflowApproval, cancelWorkflow, getProactiveTask, getWorkflow, resumeWorkflow } from "../services/api";
import type { ProactiveExecution, ProactiveTask, Workflow } from "../types";
import { formatDuration } from "../utils/activity";
import {
  CONDITION_FIELDS,
  EXECUTION_LABEL,
  MODE_LABEL,
  TAB_LABEL,
  TRIGGER_LABEL,
  WEEKDAY_LABELS,
  buildBody,
  defaultParams,
  emptyForm,
  filterTasks,
  formFromTask,
  formatLocal,
  hasFailed,
  patchBody,
  summaryLine,
  taskStatusLabel,
  type FormType,
  type TaskForm,
  type TaskTab,
} from "../utils/proactive";
import { pendingTask } from "../utils/workflow";
import { WorkflowCard } from "./WorkflowCard";
import "./ProactivePanel.css";

interface ProactivePanelProps {
  proactive: ProactiveController;
  open?: boolean;
  onClose?: () => void;
  /** A task to open (from a notification's "View task"); cleared with `onFocusHandled`. */
  focusTaskId?: string | null;
  onFocusHandled?: () => void;
}

const TYPE_LABEL: Record<FormType, string> = {
  once: "One time",
  daily: "Every day",
  weekly: "Every week",
  interval: "Every N minutes",
  monitor: "When a condition is met",
};

/** Phase 8: create and manage proactive tasks, inside the History sheet beside the Workspace. */
export function ProactivePanel({ open = false, proactive, focusTaskId, onFocusHandled, onClose }: ProactivePanelProps) {
  const [tab, setTab] = useState<TaskTab>("all");
  const [editing, setEditing] = useState<{ id: string | null; form: TaskForm } | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [history, setHistory] = useState<ProactiveExecution[]>([]);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [workflowError, setWorkflowError] = useState<string | null>(null);
  const { status, tasks, changeKey } = proactive;

  useEffect(() => {
    if (!focusTaskId) return;
    setTab("all");
    setExpanded(focusTaskId);
    setSelectedId(focusTaskId);
    onFocusHandled?.();
  }, [focusTaskId, onFocusHandled]);

  // Execution history of the expanded task, re-read whenever the backend reports a change.
  useEffect(() => {
    if (!expanded) return;
    const controller = new AbortController();
    getProactiveTask(expanded, controller.signal)
      .then((task) => setHistory(task.executions ?? []))
      .catch(() => setHistory([]));
    return () => controller.abort();
  }, [expanded, changeKey]);

  const showWorkflow = useCallback(async (id: string) => {
    setWorkflowError(null);
    try {
      setWorkflow(await getWorkflow(id));
    } catch (err) {
      setWorkflowError(err instanceof Error ? err.message : "Could not load the workflow.");
    }
  }, []);

  const workflowAction = useCallback(
    async (action: () => Promise<Workflow>) => {
      setWorkflowError(null);
      try {
        setWorkflow(await action());
      } catch (err) {
        setWorkflowError(err instanceof Error ? err.message : "That action failed.");
      }
      void proactive.refresh();
    },
    [proactive]
  );

  const startEdit = (task: ProactiveTask | null) => {
    setFormError(null);
    setEditing({ id: task?.id ?? null, form: task ? formFromTask(task) : emptyForm() });
  };

  const save = async () => {
    if (!editing) return;
    const built = buildBody(editing.form);
    if ("error" in built) {
      setFormError(built.error);
      return;
    }
    setSaving(true);
    const ok = editing.id ? await proactive.update(editing.id, patchBody(built.body)) : await proactive.create(built.body);
    setSaving(false);
    if (ok) setEditing(null);
  };

  const enabled = status?.enabled ?? false;
  const shown = filterTasks(tasks, tab);
  const selectedTask = shown.find((task) => task.id === selectedId) ?? shown[0] ?? null;
  const summary = !status ? "Checking…" : !enabled ? "Off — needs PostgreSQL" : summaryLine(tasks);

  return (
    <section className={`proactive proactive--panel ${open ? "proactive--open" : ""}`} aria-hidden={!open} aria-label="Proactive tasks">
      <header className="proactive__panel-head"><div><h2>Proactive Tasks</h2><span>{summary}</span></div><button type="button" onClick={onClose} aria-label="Close proactive tasks">×</button></header>

      <div className="proactive__body">
          {!enabled ? (
            <p className="proactive__empty">{status?.detail ?? "Proactive tasks are not available on this server."}</p>
          ) : (
            <>
              <div className="proactive__heading">
                <div className="proactive__tabs" role="tablist" aria-label="Filter tasks">
                  {(Object.keys(TAB_LABEL) as TaskTab[]).map((key) => (
                    <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>
                      {TAB_LABEL[key]}
                    </button>
                  ))}
                </div>
                {!editing && (
                  <button type="button" className="proactive__primary" onClick={() => startEdit(null)}>
                    New task
                  </button>
                )}
              </div>

              {editing && (
                <TaskEditor
                  form={editing.form}
                  isNew={editing.id === null}
                  computerEnabled={Boolean(status?.computer_enabled)}
                  conditionTypes={(status?.conditions ?? []).filter((c) => c.type in CONDITION_FIELDS).map((c) => ({ type: c.type, label: c.label }))}
                  error={formError}
                  saving={saving}
                  onChange={(form) => setEditing({ ...editing, form })}
                  onSave={() => void save()}
                  onCancel={() => setEditing(null)}
                />
              )}

              {shown.length === 0 ? (
                <p className="proactive__empty">
                  {tasks.length === 0
                    ? "No proactive tasks yet. Create one, or ask Alfred: “every weekday at 8, tell me the weather”."
                    : "Nothing in this view."}
                </p>
              ) : (
                <div className="proactive__split">
                <ul className="proactive__list proactive__browse" role="listbox" aria-label="Tasks">
                  {shown.map((task) => <li key={task.id}><button type="button" role="option" aria-selected={(selectedTask?.id ?? shown[0]?.id) === task.id} className={(selectedTask?.id ?? shown[0]?.id) === task.id ? "is-selected" : ""} onClick={() => setSelectedId(task.id)}><strong>{task.name}</strong><span>{taskStatusLabel(task)}</span><small>{task.description}</small></button></li>)}
                </ul>
                <ul className="proactive__list proactive__detail-list">
                  {shown.filter((task) => task.id === (selectedTask?.id ?? shown[0]?.id)).map((task) => {
                    const active = task.active_execution;
                    const isOpen = expanded === task.id;
                    return (
                      <li key={task.id} className={`proactive__task ${hasFailed(task) ? "proactive__task--failed" : ""}`}>
                        <div className="proactive__line">
                          <span className="proactive__name">{task.name}</span>
                          <span className={`proactive__status proactive__status--${active?.status ?? (task.enabled ? task.state : "disabled")}`}>
                            {taskStatusLabel(task)}
                          </span>
                        </div>
                        <p className="proactive__meta">
                          {task.description} · {MODE_LABEL[task.mode]}
                          {!task.permissions.read_only && " · may change things (asks first)"}
                        </p>
                        <p className="proactive__meta">
                          Next: {task.enabled && task.state === "active" ? formatLocal(task.next_run_at) : "—"} · Last:{" "}
                          {formatLocal(task.last_run_at)}
                          {task.last_status && ` (${EXECUTION_LABEL[task.last_status as keyof typeof EXECUTION_LABEL] ?? task.last_status.replace(/_/g, " ")})`}
                        </p>
                        {task.last_error && <p className="proactive__error">{task.last_error}</p>}
                        <div className="proactive__actions">
                          <button type="button" onClick={() => void proactive.setEnabled(task.id, !task.enabled)}>
                            {task.enabled ? "Disable" : "Enable"}
                          </button>
                          {active ? (
                            <button type="button" onClick={() => void proactive.cancelRun(task.id)}>
                              Cancel run
                            </button>
                          ) : (
                            <button type="button" onClick={() => void proactive.runNow(task.id)}>
                              {task.kind === "monitor" ? "Check now" : "Run now"}
                            </button>
                          )}
                          <button type="button" onClick={() => startEdit(task)}>
                            Edit
                          </button>
                          <button type="button" onClick={() => setExpanded(isOpen ? null : task.id)} aria-expanded={isOpen}>
                            History
                          </button>
                          {confirmDelete === task.id ? (
                            <span className="proactive__confirm" role="group" aria-label={`Delete ${task.name}?`}>
                              <button type="button" onClick={() => void proactive.remove(task.id).then(() => setConfirmDelete(null))}>
                                Delete
                              </button>
                              <button type="button" onClick={() => setConfirmDelete(null)}>
                                Keep
                              </button>
                            </span>
                          ) : (
                            <button type="button" onClick={() => setConfirmDelete(task.id)}>
                              Delete
                            </button>
                          )}
                        </div>
                        {isOpen && (
                          <ExecutionHistory executions={history} onShowWorkflow={(id) => void showWorkflow(id)} />
                        )}
                      </li>
                    );
                  })}
                </ul>
                </div>
              )}

              {workflow && (
                <div className="proactive__workflow">
                  <WorkflowCard
                    workflow={workflow}
                    onApprove={() => {
                      const waiting = pendingTask(workflow);
                      if (waiting?.pending_approval)
                        void workflowAction(() => answerWorkflowApproval(workflow.id, true, waiting.id, waiting.pending_approval!.call_id));
                    }}
                    onReject={() => {
                      const waiting = pendingTask(workflow);
                      if (waiting?.pending_approval)
                        void workflowAction(() => answerWorkflowApproval(workflow.id, false, waiting.id, waiting.pending_approval!.call_id));
                    }}
                    onCancel={() => void workflowAction(() => cancelWorkflow(workflow.id))}
                    onResume={(retryFailed) => void workflowAction(() => resumeWorkflow(workflow.id, retryFailed))}
                    onDismiss={() => setWorkflow(null)}
                  />
                </div>
              )}
              {workflowError && <p className="proactive__error">{workflowError}</p>}
              {proactive.actionError && <p className="proactive__error">{proactive.actionError}</p>}
            </>
          )}
      </div>
    </section>
  );
}

function ExecutionHistory({ executions, onShowWorkflow }: { executions: ProactiveExecution[]; onShowWorkflow: (id: string) => void }) {
  if (executions.length === 0) return <p className="proactive__empty">No runs yet.</p>;
  return (
    <ol className="proactive__history" aria-label="Execution history">
      {executions.map((e) => (
        <li key={e.id} className={`proactive__run proactive__run--${e.status}`}>
          <p className="proactive__line">
            <span>
              {formatLocal(e.started_at ?? e.created_at)} · {TRIGGER_LABEL[e.trigger] ?? e.trigger}
            </span>
            <span className="proactive__status">
              {EXECUTION_LABEL[e.status]}
              {e.duration_ms !== null && e.status !== "skipped" && ` · ${formatDuration(e.duration_ms)}`}
            </span>
          </p>
          {(e.error || e.detail) && <p className="proactive__meta">{e.error ?? e.detail}</p>}
          {e.result && e.status === "completed" && <p className="proactive__result">{e.result}</p>}
          {e.workflow_id && (
            <button type="button" className="proactive__link" onClick={() => onShowWorkflow(e.workflow_id!)}>
              Workflow details
            </button>
          )}
        </li>
      ))}
    </ol>
  );
}

interface TaskEditorProps {
  form: TaskForm;
  isNew: boolean;
  computerEnabled: boolean;
  conditionTypes: { type: string; label: string }[];
  error: string | null;
  saving: boolean;
  onChange: (form: TaskForm) => void;
  onSave: () => void;
  onCancel: () => void;
}

function TaskEditor({ form, isNew, computerEnabled, conditionTypes, error, saving, onChange, onSave, onCancel }: TaskEditorProps) {
  const set = <K extends keyof TaskForm>(key: K, value: TaskForm[K]) => onChange({ ...form, [key]: value });
  const fields = CONDITION_FIELDS[form.conditionType] ?? [];

  return (
    <form
      className="proactive__form"
      onSubmit={(event) => {
        event.preventDefault();
        onSave();
      }}
    >
      <label>
        <span>Name</span>
        <input value={form.name} maxLength={120} onChange={(e) => set("name", e.target.value)} placeholder="Morning briefing" />
      </label>
      <label>
        <span>What should Alfred do?</span>
        <textarea
          value={form.instructions}
          maxLength={4000}
          rows={2}
          onChange={(e) => set("instructions", e.target.value)}
          placeholder="Tell me today's weather in Pune and anything important in my reminders"
        />
      </label>

      <div className="proactive__row">
        <label>
          <span>When</span>
          <select value={form.type} onChange={(e) => set("type", e.target.value as FormType)}>
            {(Object.keys(TYPE_LABEL) as FormType[])
              .filter((t) => isNew || (t === "monitor") === (form.type === "monitor"))
              .map((t) => (
                <option key={t} value={t}>
                  {TYPE_LABEL[t]}
                </option>
              ))}
          </select>
        </label>
        {form.type === "once" && (
          <label>
            <span>Date and time</span>
            <input type="datetime-local" value={form.at} onChange={(e) => set("at", e.target.value)} />
          </label>
        )}
        {(form.type === "daily" || form.type === "weekly") && (
          <label>
            <span>Time</span>
            <input type="time" value={form.time} onChange={(e) => set("time", e.target.value)} />
          </label>
        )}
        {form.type === "interval" && (
          <label>
            <span>Every (minutes)</span>
            <input type="number" min={1} value={form.everyMinutes} onChange={(e) => set("everyMinutes", e.target.value)} />
          </label>
        )}
        {form.type !== "monitor" && (
          <label>
            <span>Timezone</span>
            <input value={form.timezone} onChange={(e) => set("timezone", e.target.value)} placeholder="Europe/London" />
          </label>
        )}
      </div>

      {form.type === "weekly" && (
        <div className="proactive__days" role="group" aria-label="Days">
          {WEEKDAY_LABELS.map((label, day) => (
            <button
              key={label}
              type="button"
              aria-pressed={form.days.includes(day)}
              onClick={() => set("days", form.days.includes(day) ? form.days.filter((d) => d !== day) : [...form.days, day])}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      {form.type === "monitor" && (
        <>
          <div className="proactive__row">
            <label>
              <span>Watch</span>
              <select
                value={form.conditionType}
                onChange={(e) => onChange({ ...form, conditionType: e.target.value, conditionParams: defaultParams(e.target.value) })}
              >
                {conditionTypes.map((c) => (
                  <option key={c.type} value={c.type}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>Check every (min)</span>
              <input type="number" min={1} value={form.checkMinutes} onChange={(e) => set("checkMinutes", e.target.value)} />
            </label>
            <label>
              <span>Cooldown (min)</span>
              <input type="number" min={0} value={form.cooldownMinutes} onChange={(e) => set("cooldownMinutes", e.target.value)} />
            </label>
          </div>
          {fields.length > 0 && (
            <div className="proactive__row">
              {fields.map((field) => (
                <label key={field.key}>
                  <span>{field.label}</span>
                  {field.kind === "select" ? (
                    <select
                      value={form.conditionParams[field.key] ?? ""}
                      onChange={(e) => set("conditionParams", { ...form.conditionParams, [field.key]: e.target.value })}
                    >
                      {field.options?.map((o) => (
                        <option key={o} value={o}>
                          {o.replace(/_/g, " ")}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type={field.kind === "number" ? "number" : "text"}
                      value={form.conditionParams[field.key] ?? ""}
                      placeholder={field.kind === "multi" ? field.options?.join(",") : undefined}
                      onChange={(e) => set("conditionParams", { ...form.conditionParams, [field.key]: e.target.value })}
                    />
                  )}
                </label>
              ))}
            </div>
          )}
        </>
      )}

      <div className="proactive__row">
        <label>
          <span>Then</span>
          <select value={form.mode} onChange={(e) => set("mode", e.target.value as TaskForm["mode"])}>
            {(Object.keys(MODE_LABEL) as TaskForm["mode"][]).map((m) => (
              <option key={m} value={m}>
                {MODE_LABEL[m]}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Max runs (optional)</span>
          <input type="number" min={1} value={form.maxRuns} onChange={(e) => set("maxRuns", e.target.value)} />
        </label>
      </div>

      <label className="proactive__check">
        <input type="checkbox" checked={form.readOnly} onChange={(e) => onChange({ ...form, readOnly: e.target.checked, allowComputer: e.target.checked ? false : form.allowComputer })} />
        <span>Read-only: look things up and report, never change anything</span>
      </label>
      <label className="proactive__check">
        <input
          type="checkbox"
          checked={form.allowComputer}
          disabled={form.readOnly || !computerEnabled}
          onChange={(e) => set("allowComputer", e.target.checked)}
        />
        <span>Allow computer interaction{computerEnabled ? "" : " (COMPUTER_ENABLED is off)"}</span>
      </label>
      <p className="proactive__note">Whatever is allowed, anything that changes something waits for your approval in Activity.</p>

      {error && <p className="proactive__error">{error}</p>}
      <div className="proactive__actions">
        <button type="submit" className="proactive__primary" disabled={saving}>
          {saving ? "Saving" : isNew ? "Create task" : "Save changes"}
        </button>
        <button type="button" onClick={onCancel} disabled={saving}>
          Cancel
        </button>
      </div>
    </form>
  );
}
