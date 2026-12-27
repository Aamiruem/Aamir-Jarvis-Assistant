import { Fragment, useEffect, useState } from 'react';
import { api } from '../api.js';
import { Icon } from '../icons.jsx';
import { EmptyState, PageHeader, toast } from '../ui.jsx';
import { askAzarvis, reach } from '../artActions.js';
import DocumentViewer from './DocumentViewer.jsx';
import MarkdownView from './MarkdownView.jsx';
import './Workspace.css';

// Used until the AI service says what it reads (api.documentFormats).
const FORMATS = { extensions: ['.pdf', '.docx', '.pptx', '.xlsx', '.csv', '.txt', '.md', '.html', '.png', '.jpg', '.jpeg', '.webp'], max_mb: 20 };

/** Wraps every word of the query found in text in <mark>. */
function Highlight({ text, query }) {
  const words = query.toLowerCase().split(/\W+/).filter((w) => w.length > 2);
  if (!words.length) return text;
  const re = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi');
  return text.split(re).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : <Fragment key={i}>{part}</Fragment>));
}

// Spots on the page picture (brain, folders, documents, AI node): each runs that feature.
const SPOTS = [
  { x: 55, y: 52, label: 'Ask your documents', hint: 'Search inside everything you uploaded', run: () => reach('input[aria-label="Search documents"]') || toast('Upload a document first.') },
  { x: 14, y: 27, label: 'Upload', hint: 'PDF, Word, text and more', run: () => reach('.dropzone input[type="file"]', { click: true }) },
  { x: 86, y: 27, label: 'Add a web page', hint: 'Azarvis reads it for you', run: () => reach('input[placeholder^="Add a web page"]') },
  { x: 57, y: 14, label: 'Summarize all', hint: 'One line per document', run: () => askAzarvis('Summarize the documents in my knowledge base: one line on what each is about.', true) },
];

export default function KnowledgePanel() {
  const [docs, setDocs] = useState([]);
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState(null);
  const [answer, setAnswer] = useState(null); // { answer, sources } for the question in `searched`
  const [asking, setAsking] = useState(false);
  const [picked, setPicked] = useState([]); // doc_ids to ask; none = all
  const [open, setOpen] = useState(null); // document being viewed
  const [formats, setFormats] = useState(FORMATS);
  const [searched, setSearched] = useState('');
  const [progress, setProgress] = useState(null); // { done, total, name }
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [url, setUrl] = useState('');
  const [fetching, setFetching] = useState(false);

  const load = () =>
    api.documents()
      .then(setDocs)
      .catch((e) => setError(e.message))
      .finally(() => setLoaded(true));
  useEffect(() => {
    load();
    api.documentFormats().then((f) => f?.extensions?.length && setFormats(f)).catch(() => {});
  }, []);
  const okType = (f) => formats.extensions.some((ext) => f.name.toLowerCase().endsWith(ext));

  const upload = async (fileList) => {
    const files = [...fileList];
    const bad = files.filter((f) => !okType(f));
    const good = files.filter(okType);
    setError(bad.length ? `Skipped ${bad.map((f) => f.name).join(', ')}: this kind of file isn't supported.` : '');
    if (!good.length) return;
    // One file that can't be read doesn't stop the others.
    const failed = [];
    for (const [i, f] of good.entries()) {
      setProgress({ done: i, total: good.length, name: f.name });
      try {
        await api.uploadDocument(f);
      } catch (err) {
        failed.push(`${f.name}: ${err.message}`);
      }
    }
    setProgress(null);
    const read = good.length - failed.length;
    if (failed.length) setError((e) => [e, ...failed].filter(Boolean).join(' '));
    if (read) toast(read === 1 && good.length === 1 ? `Added ${good[0].name}` : `Added ${read} ${read === 1 ? 'document' : 'documents'}`);
    await load();
  };

  const onDrop = (e) => {
    e.preventDefault();
    setDragging(false);
    if (!progress) upload(e.dataTransfer.files);
  };

  /** Enter or "Ask": an answer written from the documents. "Find passages": the matching text only, no AI. */
  const search = async (e, withAi = true) => {
    e?.preventDefault();
    const q = query.trim();
    if (!q || asking) return;
    setAsking(true);
    setSearched(q);
    setHits(null);
    setAnswer(null);
    setError('');
    try {
      if (withAi) setAnswer(await api.askDocuments(q, picked));
      else setHits(await api.searchDocuments(q, picked));
    } catch (err) {
      setError(err.message);
      if (withAi) setHits(await api.searchDocuments(q, picked).catch(() => null)); // the passages still help
    } finally {
      setAsking(false);
    }
  };
  const pick = (id) => setPicked((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  // A public web page (your portfolio, an article, documentation) read into the knowledge base.
  const addPage = async (e) => {
    e.preventDefault();
    const link = url.trim();
    if (!link) return;
    setFetching(true);
    setError('');
    try {
      const page = await api.addWebPage(/^https?:\/\//i.test(link) ? link : `https://${link}`);
      toast(`Learned “${page.title}” (${page.chunks} passages)`);
      setUrl('');
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setFetching(false);
    }
  };
  const remove = (d) => api.deleteDocument(d.doc_id).then(() => { toast(`Removed ${d.source}`); setPicked((ids) => ids.filter((x) => x !== d.doc_id)); load(); }).catch((e) => setError(e.message));

  return (
    <div className="panel">
      <PageHeader icon="book" hue={205} title="Knowledge base" art="/art/memory.webp" spots={SPOTS} artAlt="A glowing brain connected to folders of documents" subtitle="Upload your documents and Azarvis answers questions from them in chat.">
        <span className="stat-pill"><strong>{docs.length}</strong> {docs.length === 1 ? 'document' : 'documents'}</span>
      </PageHeader>

      <label
        className={`dropzone ${dragging ? 'over' : ''} ${progress ? 'busy' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <input type="file" multiple accept={formats.extensions.join(',')} hidden disabled={Boolean(progress)} onChange={(e) => { upload(e.target.files); e.target.value = ''; }} />
        <span className="badge-icon lg" style={{ '--hue': 205 }}><Icon name="upload" /></span>
        {progress ? (
          <>
            <strong>Reading {progress.name}…</strong>
            <span className="muted">{progress.done + 1} of {progress.total}</span>
            <div className="progress"><i style={{ width: `${((progress.done + 0.5) / progress.total) * 100}%` }} /></div>
          </>
        ) : (
          <>
            <strong>Drop files here or click to upload</strong>
            <span className="muted">PDF, Word, PowerPoint, Excel, CSV, text, code or a photo of a page · up to {formats.max_mb} MB each</span>
          </>
        )}
      </label>
      <form className="composer-card web-page-form" onSubmit={addPage}>
        <Icon name="globe" className="accent-icon" />
        <input
          className="grow"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="Add a web page: your portfolio, an article, docs… (https://…)"
          aria-label="Web page address"
          inputMode="url"
        />
        <button className="btn primary" disabled={fetching || !url.trim()}>
          <Icon name="download" size="1em" /> {fetching ? 'Reading…' : 'Add page'}
        </button>
      </form>
      {error && <div className="error">{error}</div>}

      {loaded && docs.length === 0 ? (
        <EmptyState icon="file" title="No documents yet">Upload a policy, notes or a manual, then ask Azarvis about it.</EmptyState>
      ) : (
        <ul className="card-grid">
          {docs.map((d) => (
            <li key={d.doc_id} className="doc-card">
              <input type="checkbox" className="ws-check" checked={picked.includes(d.doc_id)} onChange={() => pick(d.doc_id)} aria-label={`Ask only ${d.source}`} title="Ask only the ticked documents" />
              <span className="badge-icon" style={{ '--hue': d.source.toLowerCase().endsWith('.pdf') ? 0 : 205 }}><Icon name="file" /></span>
              <div className="grow item-body">
                <button type="button" className="item-title as-button" title={`Open ${d.source}`} style={{ maxWidth: '100%' }} onClick={() => setOpen(d)}>{d.source}</button>
                <small className="muted">{d.chunks} {d.chunks === 1 ? 'passage' : 'passages'}{d.added_at ? ` · ${new Date(d.added_at * 1000).toLocaleDateString()}` : ''}</small>
              </div>
              <button className="icon-btn" title="Remove" aria-label={`Remove ${d.source}`} onClick={() => remove(d)}><Icon name="trash" size="1em" /></button>
            </li>
          ))}
        </ul>
      )}

      <h3 className="section-title"><Icon name="search" /> Ask your documents</h3>
      <form className="composer-card" onSubmit={search}>
        <Icon name="search" className="accent-icon" />
        <input className="grow" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. How many days of paid leave do I get?" aria-label="Search documents" />
        <button type="button" className="btn" disabled={asking || !query.trim()} onClick={() => search(null, false)}>Find passages</button>
        <button className="btn primary" disabled={asking || !query.trim()}>{asking ? 'Reading…' : 'Ask'}</button>
      </form>
      <p className="ws-row muted small">
        {picked.length ? `Asking ${picked.length} of ${docs.length} documents.` : 'Asking all your documents. Tick some above to ask only those.'}
        {picked.length > 0 && <button type="button" className="ws-filter" onClick={() => setPicked([])}>Ask all</button>}
      </p>
      {answer && (
        <section className="ws-card" aria-live="polite">
          <header><h3>{searched}</h3></header>
          <div className="ws-result"><MarkdownView source={answer.answer} /></div>
          {answer.sources.map((s) => (
            <details key={s.number} className="ws-source">
              <summary>[{s.number}] {s.source}</summary>
              <p className="ws-passage"><Highlight text={s.text} query={searched} /></p>
            </details>
          ))}
        </section>
      )}
      {hits && hits.length === 0 && <p className="muted">No matches for “{searched}”.</p>}
      {hits?.map((h, i) => (
        <article key={i} className="card hit">
          <div className="hit-head">
            <Icon name="file" size="1em" />
            <strong>{h.source}</strong>
            <span className="score" title="Relevance">{Math.round(Math.max(0, Math.min(1, h.score)) * 100)}% match</span>
          </div>
          <p><Highlight text={h.text.length > 500 ? h.text.slice(0, 500) + '…' : h.text} query={searched} /></p>
        </article>
      ))}
      {open && <DocumentViewer key={open.doc_id} doc={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
