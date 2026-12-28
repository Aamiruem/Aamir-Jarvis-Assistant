import { memo, useCallback, useMemo, useState } from 'react';
import { api } from '../api.js';
import { useNow, useVisibleInterval } from '../hooks.js';
import { Icon } from '../icons.jsx';
import { buildInsights } from '../homeInsights.js';
import { LIVE_APPS } from '../siteLinks.js';
import { speechSupported } from '../useSpeech.js';
import { AI_PROBLEMS, AiNotice, aiProblemOf } from './AiNotice.jsx';
import AiOffline from './AiOffline.jsx';
import './HomePanel.css';

// Home: ask anything, then today at a glance. Every number is live data from the Express API and
// the AI service. Its classes start with "hm": other screens' stylesheets can't change them.
const SHORTCUTS = [
  { icon: 'sun', label: 'Plan my day', prompt: 'Plan my day from my tasks and reminders: what to do first, what to follow up on and what can wait.', send: true },
  { icon: 'alarm', label: 'Set a reminder', prompt: 'Remind me to ', send: false },
  { icon: 'mail', label: 'Write an email', prompt: 'Write an email to ', send: false },
  { icon: 'folder', label: 'Ask my files', tab: 'files' },
  { icon: 'camera', label: 'Read a picture', tab: 'vision' },
  { icon: 'agents', label: 'Run agents', tab: 'agents' },
];

const fmtTime = (d) => d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
const fmtWhen = (iso) => {
  const d = new Date(iso);
  return d.toDateString() === new Date().toDateString() ? fmtTime(d) : `${d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })}, ${fmtTime(d)}`;
};
const greeting = (h) => (h < 5 ? 'Working late' : h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening');

const Greeting = memo(function Greeting({ name }) {
  const now = useNow(30_000);
  return (
    <>
      <p className="hm-date">{now.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })} · {fmtTime(now)}</p>
      <h2 className="hm-hello">{greeting(now.getHours())}, {name.split(' ')[0]}</h2>
    </>
  );
});

function Stat({ icon, hue, value, label, onClick }) {
  return (
    <button type="button" className="hm-stat" style={{ '--hue': hue }} onClick={onClick} aria-label={`${value} ${label}: open`}>
      <span className="hm-ico"><Icon name={icon} size="1.2em" /></span>
      <strong>{value}</strong>
      <span>{label}</span>
    </button>
  );
}

function Card({ title, link, onLink, children, className = '' }) {
  return (
    <section className={`hm-card ${className}`}>
      <header>
        <h3>{title}</h3>
        {link && <button type="button" className="hm-link" onClick={onLink}>{link}</button>}
      </header>
      {children}
    </section>
  );
}

export default function HomePanel({ user, conversations, tools = [], onOpenTab, onAsk, onOpenConversation, onStartSession }) {
  const now = useNow(60_000);
  const [health, setHealth] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [notes, setNotes] = useState([]);
  const [memories, setMemories] = useState([]);
  const [pc, setPc] = useState(null);
  const [problem, setProblem] = useState('');
  const [ask, setAsk] = useState('');

  const loadHealth = useCallback(() => api.health().then(setHealth).catch(() => setHealth({ server: 'down' })), []);
  const loadTasks = useCallback(() => api.tasks(true).then(setTasks), []);
  const loadData = useCallback(async () => {
    const results = await Promise.allSettled([loadTasks(), api.notifications(false).then(setNotes), api.memories().then(setMemories)]);
    setProblem(results.find((r) => r.status === 'rejected')?.reason.message || '');
  }, [loadTasks]);
  // Polling stops while the browser tab is hidden and refreshes the moment you come back.
  useVisibleInterval(loadHealth, 30_000);
  useVisibleInterval(() => api.systemStatus().then(setPc).catch(() => setPc(null)), 60_000);
  useVisibleInterval(loadData, 60_000);
  const refresh = () => { loadHealth(); loadData(); };

  const aiProblem = health?.server === 'up' ? aiProblemOf(health) : null;
  const { open, dueToday, unread } = useMemo(() => {
    const open = tasks.filter((t) => !t.done).sort((a, b) => {
      if (a.remind_at && b.remind_at) return new Date(a.remind_at) - new Date(b.remind_at);
      return a.remind_at ? -1 : b.remind_at ? 1 : a.id - b.id;
    });
    return {
      open,
      dueToday: open.filter((t) => t.remind_at && new Date(t.remind_at).toDateString() === now.toDateString()).length,
      unread: notes.filter((n) => !n.read),
    };
  }, [tasks, notes, now]);
  const insights = useMemo(() => buildInsights({ tasks, memories, notes, pc, conversations, now }, 2), [tasks, memories, notes, pc, conversations, now]);

  const complete = (t) => api.toggleTask(t.id, true).then(loadTasks).catch((e) => setProblem(e.message));
  const run = (a) => (a.tab ? onOpenTab(a.tab) : onAsk(a.prompt, Boolean(a.send)));
  const submit = (e) => {
    e.preventDefault();
    if (ask.trim()) onAsk(ask.trim(), true);
  };

  return (
    <div className="hm">
      <header className="hm-top">
        <Greeting name={user.name} />
        <form className="hm-ask" onSubmit={submit}>
          <Icon name="search" size="1.2em" />
          <input value={ask} onChange={(e) => setAsk(e.target.value)} placeholder="Ask Azarvis, or tell it what to do" aria-label="Command for Azarvis" />
          {speechSupported && (
            <button type="button" className="icon-btn" onClick={() => onStartSession()} aria-label="Talk to Azarvis" title="Talk to Azarvis"><Icon name="mic" size="1.1em" /></button>
          )}
          <button className="icon-btn hm-go" disabled={!ask.trim()} aria-label="Ask Azarvis" title="Ask"><Icon name="send" size="1.05em" /></button>
        </form>
        <div className="hm-chips">
          {SHORTCUTS.map((s) => <button key={s.label} type="button" onClick={() => run(s)}><Icon name={s.icon} size="1.1em" /> {s.label}</button>)}
        </div>
      </header>

      {aiProblem === 'ai_down' ? (
        <AiOffline what="Chat, tasks and files" message={AI_PROBLEMS.ai_down.body} onReady={refresh} />
      ) : aiProblem ? (
        <AiNotice problem={aiProblem} onFixed={refresh} />
      ) : problem || health?.server === 'down' ? (
        <div className="notice danger" role="status">
          <span className="notice-icon"><Icon name="alert" /></span>
          <div className="notice-body"><strong>Some of your data couldn't load</strong><p>{problem || "Azarvis's server isn't answering."}</p></div>
        </div>
      ) : null}

      <div className="hm-stats">
        <Stat icon="tasks" hue={215} value={open.length} label="Open tasks" onClick={() => onOpenTab('tasks')} />
        <Stat icon="alarm" hue={30} value={dueToday} label="Due today" onClick={() => onOpenTab('tasks')} />
        <Stat icon="bell" hue={0} value={unread.length} label="Unread alerts" onClick={() => onOpenTab('tasks')} />
        <Stat icon="brain" hue={140} value={memories.length} label="Memories" onClick={() => onOpenTab('memory')} />
      </div>

      <div className="hm-grid">
        <Card title="Your tasks" link="View all" onLink={() => onOpenTab('tasks')}>
          <ul className="hm-list">
            {open.slice(0, 5).map((t) => (
              <li key={t.id}>
                <label>
                  <input type="checkbox" checked={false} onChange={() => complete(t)} title="Mark done" />
                  <span>{t.title}</span>
                </label>
                {t.remind_at && <time className={new Date(t.remind_at) < now ? 'late' : ''} dateTime={t.remind_at}>{fmtWhen(t.remind_at)}</time>}
              </li>
            ))}
            {!open.length && <li className="hm-none">Nothing to do right now.</li>}
          </ul>
        </Card>
        <Card title="Recent chats" link="New chat" onLink={() => onOpenTab('chat')}>
          <ul className="hm-list">
            {conversations.slice(0, 5).map((c) => (
              <li key={c._id}><button type="button" onClick={() => onOpenConversation(c._id)}><Icon name="chat" size="1.1em" /><span>{c.title}</span></button></li>
            ))}
            {!conversations.length && <li className="hm-none">Your chats will appear here.</li>}
          </ul>
        </Card>
        <Card title="Suggestions">
          <ul className="hm-list">
            {insights.map((i) => (
              <li key={i.id} className="hm-tip">
                <Icon name={i.icon} size="1.2em" />
                <div><strong>{i.title}</strong><p>{i.text}</p>{i.action && <button type="button" className="hm-link" onClick={() => run(i.action)}>{i.action.label}</button>}</div>
              </li>
            ))}
            {!insights.length && <li className="hm-none">You're all caught up.</li>}
          </ul>
        </Card>
      </div>

      {tools.length > 0 && (
        <Card title="All tools">
          <ul className="hm-apps">
            {tools.map((t) => (
              <li key={t.id}>
                <button type="button" onClick={() => onOpenTab(t.id)} style={{ '--hue': t.hue }}>
                  <span className="hm-ico"><Icon name={t.icon} size="1.35em" /></span>
                  <strong>{t.label}</strong>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card title="My projects" link="Check their health" onLink={() => onOpenTab('hq')}>
        <ul className="hm-apps">
          {LIVE_APPS.map((a) => (
            <li key={a.href}>
              <a href={a.href} target="_blank" rel="noopener noreferrer" style={{ '--hue': a.hue }}>
                <span className="hm-ico"><Icon name={a.icon} size="1.35em" /></span>
                <strong>{a.label}</strong>
                <small>{a.short}</small>
              </a>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
