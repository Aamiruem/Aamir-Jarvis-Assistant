import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api.js';
import { downloadText } from '../download.js';
import { Icon } from '../icons.jsx';
import { EmptyState, PageHeader, toast } from '../ui.jsx';
import { askAzarvis, openTab, reach } from '../artActions.js';
import './Workspace.css';

const EXAMPLES = ["I'm vegetarian", 'I work from 10am to 7pm', 'My manager is Priya', 'Reply to me in short bullet points'];
export const CATEGORIES = { personal: 'Personal', preference: 'Preferences', work: 'Work', people: 'People', goal: 'Goals', health: 'Health', other: 'Other' };

// Spots on the page picture (brain, AI node, documents, folders): each runs that feature.
const SPOTS = [
  { x: 55, y: 52, label: 'Teach a fact', hint: 'Azarvis remembers it in every chat', run: () => reach('input[aria-label="New fact"]') },
  { x: 57, y: 14, label: 'What I know', hint: 'Azarvis lists what it remembers', run: () => askAzarvis('What do you remember about me? List it briefly.', true) },
  { x: 86, y: 27, label: 'Search', hint: 'Search your saved facts', run: () => reach('input[aria-label="Search memories"]') || toast('Nothing saved yet. Teach Azarvis a fact first.') },
  { x: 14, y: 27, label: 'Files', hint: 'Documents Azarvis can read', run: () => openTab('files') },
];

/** The facts in an imported file: this screen's own export (JSON), or plain text with one fact per line. */
export function readMemoryFile(text) {
  let rows;
  try {
    const data = JSON.parse(text);
    rows = Array.isArray(data) ? data : data.memories;
  } catch {
    rows = text.split(/\r?\n/);
  }
  if (!Array.isArray(rows)) return [];
  return rows
    .map((r) => (typeof r === 'string' ? { fact: r } : r || {}))
    .map((r) => ({ fact: String(r.fact || '').replace(/^\s*[-*•]\s+/, '').trim().slice(0, 500), category: r.category in CATEGORIES ? r.category : null, pinned: r.pinned === true }))
    .filter((r) => r.fact);
}

function CategorySelect({ value, onChange, auto = false, label }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
      {auto && <option value="">Auto category</option>}
      {Object.entries(CATEGORIES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select>
  );
}

function MemoryCard({ m, onPatch, onForget }) {
  const [draft, setDraft] = useState(null); // text while editing
  const save = async (e) => {
    e.preventDefault();
    if (await onPatch(m, { fact: draft.trim() })) setDraft(null);
  };
  return (
    <li className={`mem-card ${m.pinned ? 'ws-pinned' : ''}`}>
      {draft === null ? <p className="grow">{m.fact}</p> : (
        <form className="grow" onSubmit={save}>
          <textarea value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={500} rows={3} aria-label="Edit fact" autoFocus style={{ width: '100%' }} />
          <div className="ws-row">
            <button className="btn primary sm" disabled={!draft.trim()}>Save</button>
            <button type="button" className="btn sm" onClick={() => setDraft(null)}>Cancel</button>
          </div>
        </form>
      )}
      <div className="mem-foot">
        <CategorySelect value={m.category} onChange={(category) => onPatch(m, { category })} label={`Category of: ${m.fact}`} />
        <span className="grow" />
        <button className={`icon-btn ${m.pinned ? 'ws-on' : ''}`} aria-pressed={m.pinned} title={m.pinned ? 'Unpin' : 'Pin: always used in every chat'} aria-label={m.pinned ? 'Unpin' : 'Pin'} onClick={() => onPatch(m, { pinned: !m.pinned })}><Icon name="pin" size="1em" /></button>
        <button className="icon-btn" title="Edit" aria-label="Edit" onClick={() => setDraft(m.fact)}><Icon name="edit" size="1em" /></button>
        <button className="icon-btn" title="Forget" aria-label="Forget" onClick={() => onForget(m)}><Icon name="trash" size="1em" /></button>
      </div>
      {m.created_at && <small className="muted">Saved {new Date(m.created_at).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}</small>}
    </li>
  );
}

export default function MemoryPanel() {
  const [memories, setMemories] = useState([]);
  const [fact, setFact] = useState('');
  const [category, setCategory] = useState('');
  const [query, setQuery] = useState('');
  const [show, setShow] = useState('all');
  const [suggestions, setSuggestions] = useState(null);
  const [finding, setFinding] = useState(false);
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const fileRef = useRef(null);

  const load = () =>
    api.memories()
      .then(setMemories)
      .catch((e) => setError(e.message))
      .finally(() => setLoaded(true));
  useEffect(() => { load(); }, []);

  const remember = async (text, kind = category) => {
    if (!text.trim()) return false;
    setError('');
    try {
      const saved = await api.addMemory(text.trim(), kind ? { category: kind } : undefined);
      toast(saved?.existing ? 'Azarvis already knew that' : 'Azarvis will remember that');
      load();
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  };
  const teach = async (e) => {
    e.preventDefault();
    if (await remember(fact)) setFact('');
  };
  const patch = async (m, change) => {
    setError('');
    try {
      await api.updateMemory(m.id, change);
      await load();
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  };
  const forget = (m) => api.deleteMemory(m.id).then(() => { toast('Forgotten'); load(); }).catch((e) => setError(e.message));

  const suggest = async () => {
    setFinding(true);
    setError('');
    try {
      setSuggestions((await api.suggestMemories()).suggestions);
    } catch (err) {
      setError(err.message);
    } finally {
      setFinding(false);
    }
  };
  const settle = (s) => setSuggestions((all) => all.filter((x) => x !== s));

  const exportAll = () =>
    downloadText('azarvis-memories.json', JSON.stringify({ memories: memories.map(({ fact, category, pinned, created_at }) => ({ fact, category, pinned, created_at })) }, null, 2), 'application/json');
  const importFile = async (file) => {
    if (!file) return;
    setError('');
    try {
      const rows = readMemoryFile(await file.text()).slice(0, 200);
      if (!rows.length) throw new Error('No facts found in that file. Use an exported file, or a text file with one fact per line.');
      const r = await api.importMemories(rows);
      toast(`${r.added} added${r.skipped ? `, ${r.skipped} skipped` : ''}`);
      if (r.problems.length) setError(r.problems.join(' '));
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const counts = useMemo(() => {
    const out = { all: memories.length, pinned: memories.filter((m) => m.pinned).length };
    for (const m of memories) out[m.category] = (out[m.category] || 0) + 1;
    return out;
  }, [memories]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return memories
      .filter((m) => show === 'all' || (show === 'pinned' ? m.pinned : m.category === show))
      .filter((m) => !q || m.fact.toLowerCase().includes(q));
  }, [memories, query, show]);

  return (
    <div className="panel">
      <PageHeader
        icon="brain"
        hue={330}
        title="Long-term memory"
        art="/art/memory.webp" spots={SPOTS}
        artAlt="A glowing brain connected to folders of saved knowledge"
        subtitle="Facts Azarvis remembers about you in every conversation. Azarvis adds them itself when you share something worth keeping."
      >
        <span className="stat-pill"><strong>{memories.length}</strong> {memories.length === 1 ? 'fact' : 'facts'}</span>
      </PageHeader>

      <form className="composer-card" onSubmit={teach}>
        <input className="grow" value={fact} onChange={(e) => setFact(e.target.value)} placeholder="Teach Azarvis something… e.g. I'm vegetarian" maxLength={500} aria-label="New fact" />
        <CategorySelect value={category} onChange={setCategory} auto label="Category" />
        <button className="btn primary" disabled={!fact.trim()}>Remember</button>
      </form>
      <div className="ws-row" style={{ marginBottom: 12 }}>
        <button type="button" className="btn sm" onClick={suggest} disabled={finding}><Icon name="search" size="1em" /> {finding ? 'Reading recent chats…' : 'Find facts in my chats'}</button>
        <button type="button" className="btn sm" onClick={() => fileRef.current?.click()}><Icon name="upload" size="1em" /> Import</button>
        {memories.length > 0 && <button type="button" className="btn sm" onClick={exportAll}><Icon name="download" size="1em" /> Export</button>}
        <input ref={fileRef} type="file" accept=".json,.txt,.md" hidden aria-label="Import memories" onChange={(e) => { importFile(e.target.files?.[0]); e.target.value = ''; }} />
      </div>
      {error && <div className="error" role="alert">{error}</div>}

      {suggestions && (
        <section className="ws-card" aria-label="Suggested facts">
          <header>
            <h3 className="grow">{suggestions.length ? 'Should I remember these?' : 'Nothing new to remember'}</h3>
            <button type="button" className="icon-btn" aria-label="Close suggestions" onClick={() => setSuggestions(null)}><Icon name="x" size="1em" /></button>
          </header>
          {suggestions.length === 0 && <p className="muted">Your recent chats have no lasting facts that aren't saved already.</p>}
          <ul className="ws-list">
            {suggestions.map((s) => (
              <li key={s.fact}>
                <span className="grow">{s.fact} <span className="tag">{CATEGORIES[s.category]}</span></span>
                <button type="button" className="btn primary sm" onClick={async () => { if (await remember(s.fact, s.category)) settle(s); }}>Remember</button>
                <button type="button" className="btn sm" onClick={() => settle(s)}>Skip</button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {memories.length > 3 && (
        <div className="toolbar">
          <div className="ws-filters" role="group" aria-label="Show">
            {[['all', 'All'], ['pinned', 'Pinned'], ...Object.entries(CATEGORIES)].filter(([id]) => id === 'all' || counts[id]).map(([id, name]) => (
              <button key={id} type="button" className="ws-filter" aria-pressed={show === id} onClick={() => setShow(id)}>{name} <span>{counts[id]}</span></button>
            ))}
          </div>
          <label className="search-box">
            <Icon name="search" size="1em" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search memories" aria-label="Search memories" />
          </label>
        </div>
      )}

      {loaded && memories.length === 0 ? (
        <EmptyState icon="brain" title="Nothing remembered yet">
          Try one of these, or just tell Azarvis in chat “Remember that…”.
          <span className="chips left">
            {EXAMPLES.map((x) => <button key={x} className="chip" onClick={() => remember(x)}>+ {x}</button>)}
          </span>
        </EmptyState>
      ) : (
        <ul className="card-grid">
          {shown.map((m) => <MemoryCard key={m.id} m={m} onPatch={patch} onForget={forget} />)}
          {loaded && shown.length === 0 && <li className="muted">{query ? `No memories match “${query}”.` : 'Nothing here yet.'}</li>}
        </ul>
      )}
    </div>
  );
}
