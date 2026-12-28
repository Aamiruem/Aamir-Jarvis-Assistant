import { useEffect, useMemo, useState } from 'react';
import { fromLocalInput, inDays, toLocalInput } from '../localTime.js';
import { api } from '../api.js';
import { Icon } from '../icons.jsx';
import { EmptyState, PageHeader, toast } from '../ui.jsx';
import { askAzarvis, reach } from '../artActions.js';
import './Workspace.css';

const REPEATS = { '': 'Never', daily: 'Every day', weekdays: 'Every weekday', weekly: 'Every week', monthly: 'Every month' };
const PRIORITIES = { high: 'High', normal: 'Normal', low: 'Low' };
const RANK = { high: 0, normal: 1, low: 2 };
const Options = ({ of }) => Object.entries(of).map(([id, name]) => <option key={id} value={id}>{name}</option>);

/** Everything about one task, under its row: text, time, priority, repetition, steps and notes. */
function TaskDetails({ t, onPatch }) {
  const [title, setTitle] = useState(t.title);
  const [notes, setNotes] = useState(t.notes || '');
  const [when, setWhen] = useState(toLocalInput(t.remind_at));
  useEffect(() => setWhen(toLocalInput(t.remind_at)), [t.remind_at]); // snoozed with a button
  const [step, setStep] = useState('');
  const [thinking, setThinking] = useState(false);
  const steps = t.subtasks || [];
  const setSteps = (subtasks) => onPatch({ subtasks });
  const addStep = (e) => {
    e.preventDefault();
    if (!step.trim()) return;
    setSteps([...steps, { title: step.trim(), done: false }]);
    setStep('');
  };
  const breakDown = async () => {
    setThinking(true);
    try {
      const { steps: found } = await api.breakdownTask(title, notes);
      if (found.length) await setSteps([...steps, ...found.map((x) => ({ title: x, done: false }))].slice(0, 30));
      else toast('No steps suggested for this one');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setThinking(false);
    }
  };
  return (
    <div className="ws-details">
      <div className="ws-options">
        <label className="grow">Task<input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} onBlur={() => title.trim() && title.trim() !== t.title && onPatch({ title: title.trim() })} /></label>
        <label>Remind me<input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} onBlur={() => when !== toLocalInput(t.remind_at) && onPatch({ remind_at: fromLocalInput(when), ...(when ? {} : { repeat: '' }) })} /></label>
        <label>Priority<select value={t.priority} onChange={(e) => onPatch({ priority: e.target.value })}><Options of={PRIORITIES} /></select></label>
        <label>Repeat<select value={t.repeat || ''} disabled={!t.remind_at} title={t.remind_at ? undefined : 'Set a reminder time first'} onChange={(e) => onPatch({ repeat: e.target.value })}><Options of={REPEATS} /></select></label>
      </div>
      <div className="ws-row" role="group" aria-label="Snooze">
        <span className="muted small">Move to</span>
        <button type="button" className="btn sm" onClick={() => onPatch({ remind_at: new Date(Date.now() + 3_600_000).toISOString() })}>In 1 hour</button>
        <button type="button" className="btn sm" onClick={() => onPatch({ remind_at: inDays(1) })}>Tomorrow 9:00</button>
        <button type="button" className="btn sm" onClick={() => onPatch({ remind_at: inDays(7) })}>Next week</button>
      </div>
      <div>
        <ul className="ws-steps" aria-label="Steps">
          {steps.map((s, i) => (
            <li key={`${i}-${s.title}`} className={s.done ? 'done' : ''}>
              <input type="checkbox" checked={s.done} aria-label={s.title} onChange={() => setSteps(steps.map((x, j) => (j === i ? { ...x, done: !x.done } : x)))} />
              <span className="grow">{s.title}</span>
              <button type="button" className="icon-btn" aria-label={`Remove step: ${s.title}`} onClick={() => setSteps(steps.filter((_, j) => j !== i))}><Icon name="x" size="0.9em" /></button>
            </li>
          ))}
        </ul>
        <form className="ws-row" onSubmit={addStep} style={{ marginTop: 8 }}>
          <input className="grow" value={step} maxLength={200} onChange={(e) => setStep(e.target.value)} placeholder="Add a step" aria-label="New step" />
          <button className="btn sm" disabled={!step.trim()}>Add step</button>
          <button type="button" className="btn sm" onClick={breakDown} disabled={thinking}>{thinking ? 'Thinking…' : 'Suggest steps'}</button>
        </form>
      </div>
      <label className="ws-field">Notes<textarea value={notes} maxLength={2000} onChange={(e) => setNotes(e.target.value)} onBlur={() => notes !== (t.notes || '') && onPatch({ notes })} /></label>
    </div>
  );
}

const FILTERS = [
  ['all', 'All'],
  ['today', 'Today'],
  ['overdue', 'Overdue'],
  ['done', 'Done'],
];

const isToday = (d) => d.toDateString() === new Date().toDateString();
const isOverdue = (t) => !t.done && t.remind_at && new Date(t.remind_at) < new Date();

/** "in 2h", "5 min ago", "tomorrow 10:00", "12 Nov 09:30" */
function relative(iso) {
  const d = new Date(iso);
  const mins = Math.round((d - Date.now()) / 60000);
  const time = d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  if (Math.abs(mins) < 60) return mins >= 0 ? `in ${mins} min` : `${-mins} min ago`;
  if (isToday(d)) return mins > 0 ? `in ${Math.round(mins / 60)}h · ${time}` : `today ${time}`;
  const tomorrow = new Date(Date.now() + 86_400_000);
  if (d.toDateString() === tomorrow.toDateString()) return `tomorrow ${time}`;
  return `${d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })} ${time}`;
}

// Spots on the page picture (calendar, to-do list, alarm, mail, bell, rings): each runs that feature.
const SPOTS = [
  { x: 38, y: 40, label: 'Due today', hint: 'Show tasks due today', run: () => reach('[role=tab]', { click: true, text: 'Today' }) },
  { x: 66, y: 53, label: 'Add a task', hint: 'Type a new task', run: () => reach('input[aria-label="New task"]') },
  { x: 14, y: 48, label: 'Reminder', hint: 'Pick when Azarvis reminds you', run: () => reach('input[aria-label="Remind me at"]') },
  { x: 14, y: 67, label: 'Email my tasks', hint: 'Draft an email listing your open tasks', run: () => askAzarvis('Write an email summarizing my open tasks and their due dates to ', false) },
  { x: 14, y: 80, label: 'Overdue', hint: 'Show overdue tasks', run: () => reach('[role=tab]', { click: true, text: 'Overdue' }) },
  { x: 61, y: 77, label: 'Completed', hint: 'Show finished tasks', run: () => reach('[role=tab]', { click: true, text: 'Done' }) },
  { x: 84, y: 28, label: 'Plan my day', hint: 'Azarvis orders your day', run: () => askAzarvis('Plan my day from my open tasks and reminders, in time order.', true) },
];

export default function TasksPanel() {
  const [tasks, setTasks] = useState([]);
  const [title, setTitle] = useState('');
  const [due, setDue] = useState('');
  const [remindAt, setRemindAt] = useState('');
  const [priority, setPriority] = useState('normal');
  const [repeat, setRepeat] = useState('');
  const [openId, setOpenId] = useState(null);
  const [plan, setPlan] = useState(null); // the suggested order, until applied or closed
  const [planning, setPlanning] = useState(false);
  const [filter, setFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);

  const load = () =>
    api.tasks(true)
      .then(setTasks)
      .catch((e) => setError(e.message))
      .finally(() => setLoaded(true));
  useEffect(() => { load(); }, []);

  const add = async (e) => {
    e.preventDefault();
    if (!title.trim()) return;
    if (repeat && !remindAt) return setError('A repeating task needs a reminder time.');
    // datetime-local has no timezone; toISOString() converts the browser's local time to UTC.
    const remind = remindAt ? new Date(remindAt).toISOString() : null;
    try {
      setError('');
      // No date picked? The time may be in the text: "Call the bank tomorrow 11am".
      const added = await api.addTask(title.trim(), due, remind, { priority, repeat, read_time: true });
      toast(added?.remind_at ? `Reminder set: ${relative(added.remind_at)}` : 'Task added');
      setTitle('');
      setDue('');
      setRemindAt('');
      setPriority('normal');
      setRepeat('');
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const toggle = (t) =>
    api.toggleTask(t.id, !t.done).then((r) => {
      if (!t.done) toast(r?.next ? `Done. Next one: ${relative(r.next.remind_at)}` : `Done: ${t.title}`);
      load();
    }).catch((e) => setError(e.message));
  const patch = (t, change) =>
    api.updateTask(t.id, change).then(() => { setError(''); return load(); }).catch((e) => setError(e.message));
  const prioritize = async () => {
    setPlanning(true);
    setError('');
    try {
      setPlan(await api.prioritizeTasks());
    } catch (err) {
      setError(err.message);
    } finally {
      setPlanning(false);
    }
  };
  const applyPlan = async () => {
    const now = new Map(tasks.map((t) => [t.id, t]));
    const changes = plan.order.filter((x) => now.has(x.id) && now.get(x.id).priority !== x.priority);
    try {
      await Promise.all(changes.map((x) => api.updateTask(x.id, { priority: x.priority })));
      toast(changes.length ? `Updated ${changes.length} ${changes.length === 1 ? 'priority' : 'priorities'}` : 'Priorities were already right');
      setPlan(null);
    } catch (err) {
      setError(err.message);
    }
    load();
  };
  const remove = (t) => api.deleteTask(t.id).then(() => { toast('Task deleted'); load(); });
  const clearDone = async () => {
    const done = tasks.filter((t) => t.done);
    if (!done.length || !window.confirm(`Delete ${done.length} completed task(s)?`)) return;
    await Promise.all(done.map((t) => api.deleteTask(t.id)));
    toast(`Cleared ${done.length} completed task(s)`);
    load();
  };

  const counts = useMemo(() => ({
    all: tasks.filter((t) => !t.done).length,
    today: tasks.filter((t) => !t.done && t.remind_at && isToday(new Date(t.remind_at))).length,
    overdue: tasks.filter(isOverdue).length,
    done: tasks.filter((t) => t.done).length,
  }), [tasks]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return tasks
      .filter((t) =>
        filter === 'done' ? t.done
          : filter === 'overdue' ? isOverdue(t)
            : filter === 'today' ? !t.done && t.remind_at && isToday(new Date(t.remind_at))
              : !t.done)
      .filter((t) => !q || `${t.title} ${t.notes || ''}`.toLowerCase().includes(q))
      .sort((a, b) => (isOverdue(b) - isOverdue(a)) || ((RANK[a.priority] ?? 1) - (RANK[b.priority] ?? 1)) || (a.remind_at && b.remind_at ? new Date(a.remind_at) - new Date(b.remind_at) : a.remind_at ? -1 : b.remind_at ? 1 : b.id - a.id));
  }, [tasks, filter, query]);

  const pct = tasks.length ? Math.round((counts.done / tasks.length) * 100) : 0;

  return (
    <div className="panel">
      <PageHeader icon="tasks" hue={265} title="Tasks & reminders" art="/art/tasks.webp" spots={SPOTS} artAlt="A schedule calendar beside a to-do list with progress rings" subtitle="Azarvis can add and complete these for you from chat or voice.">
        {counts.all > 1 && <button className="btn" onClick={prioritize} disabled={planning}><Icon name="flag" /> {planning ? 'Working out the order…' : 'What should I do first?'}</button>}
        {counts.done > 0 && <button className="btn ghost" onClick={clearDone}><Icon name="trash" /> Clear completed</button>}
      </PageHeader>

      <div className="progress-card">
        <div className="row">
          <strong>{counts.done} of {tasks.length} done</strong>
          <span className="muted grow">{counts.overdue > 0 ? `${counts.overdue} overdue` : 'Nothing overdue'}</span>
          <span className="progress-pct">{pct}%</span>
        </div>
        <div className="progress"><i style={{ width: `${pct}%` }} /></div>
      </div>

      <form className="composer-card" onSubmit={add}>
        <Icon name="plus" className="accent-icon" />
        <input className="grow" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Add a task… e.g. Call the bank tomorrow 11am" aria-label="New task" />
        <input className="narrow" value={due} onChange={(e) => setDue(e.target.value)} placeholder="Due (optional)" aria-label="Due" />
        <input type="datetime-local" value={remindAt} onChange={(e) => setRemindAt(e.target.value)} title="Remind me at" aria-label="Remind me at" />
        <button className="btn primary" disabled={!title.trim()}>Add</button>
      </form>
      <div className="ws-options">
        <label>Priority<select value={priority} onChange={(e) => setPriority(e.target.value)}><Options of={PRIORITIES} /></select></label>
        <label>Repeat<select value={repeat} onChange={(e) => setRepeat(e.target.value)}><Options of={REPEATS} /></select></label>
      </div>
      {error && <div className="error" role="alert">{error}</div>}

      {plan && (
        <section className="ws-card" aria-label="Suggested order">
          <header>
            <h3 className="grow">Do them in this order</h3>
            <button type="button" className="btn primary sm" onClick={applyPlan}>Apply these priorities</button>
            <button type="button" className="icon-btn" aria-label="Close" onClick={() => setPlan(null)}><Icon name="x" size="1em" /></button>
          </header>
          {plan.advice && <p>{plan.advice}</p>}
          {plan.source === 'rules' && <p className="muted small">Ordered by deadline and priority only, because the AI isn't available right now.</p>}
          <ol className="ws-list">
            {plan.order.map((x, i) => {
              const t = tasks.find((y) => y.id === x.id);
              return t && <li key={x.id}><strong>{i + 1}.</strong><span className="grow">{t.title} <small className="muted">{x.reason}</small></span><span className={`tag ${x.priority}`}>{PRIORITIES[x.priority]}</span></li>;
            })}
          </ol>
        </section>
      )}

      <div className="toolbar">
        <div className="segmented" role="tablist">
          {FILTERS.map(([id, label]) => (
            <button key={id} role="tab" aria-selected={filter === id} className={filter === id ? 'active' : ''} onClick={() => setFilter(id)}>
              {label} <span className={`count ${id === 'overdue' && counts.overdue ? 'warn' : ''}`}>{counts[id]}</span>
            </button>
          ))}
        </div>
        <label className="search-box">
          <Icon name="search" size="1em" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search tasks" aria-label="Search tasks" />
        </label>
      </div>

      {loaded && shown.length === 0 ? (
        <EmptyState icon={filter === 'done' ? 'tasks' : 'check'} title={query ? 'No tasks match your search' : filter === 'done' ? 'Nothing completed yet' : 'All clear'}>
          {filter === 'all' && !query ? 'Add a task above, or say “Remind me to call mom at 6pm”.' : null}
        </EmptyState>
      ) : (
        <ul className="item-list">
          {shown.map((t) => (
            <li key={t.id} className={`item ${t.done ? 'done' : ''} ${isOverdue(t) ? 'overdue' : ''} ${openId === t.id ? 'ws-open' : ''}`}>
              <button className={`check ${t.done ? 'on' : ''}`} onClick={() => toggle(t)} aria-label={t.done ? 'Mark not done' : 'Mark done'}>
                {t.done && <Icon name="check" size="0.9em" />}
              </button>
              <div className="grow item-body">
                <button type="button" className="item-title as-button" aria-expanded={openId === t.id} onClick={() => setOpenId((id) => (id === t.id ? null : t.id))} title="Show details">{t.title}</button>
                <span className="item-meta">
                  {t.priority === 'high' && <span className="tag high"><Icon name="flag" size="1em" /> High</span>}
                  {t.priority === 'low' && <span className="tag">Low priority</span>}
                  {t.subtasks?.length > 0 && <span className="tag"><Icon name="tasks" size="1em" /> {t.subtasks.filter((s) => s.done).length} of {t.subtasks.length} steps</span>}
                  {t.repeat && <span className="tag"><Icon name="repeat" size="1em" /> {REPEATS[t.repeat]}</span>}
                  {t.remind_at && <span className="tag"><Icon name="alarm" size="1em" /> {relative(t.remind_at)}</span>}
                  {t.due && <span className="tag"><Icon name="calendar" size="1em" /> {t.due}</span>}
                  {isOverdue(t) && <span className="tag warn">Overdue</span>}
                </span>
              </div>
              <button className="icon-btn" onClick={() => remove(t)} title="Delete" aria-label="Delete"><Icon name="trash" size="1em" /></button>
              {openId === t.id && <TaskDetails t={t} onPatch={(change) => patch(t, change)} />}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
