import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { Icon } from '../icons.jsx';
import MarkdownView from './MarkdownView.jsx';
import { useEscape } from '../useEscape.js';

/** What Azarvis read out of one document, with an AI summary on request. */
export default function DocumentViewer({ doc, onClose }) {
  useEscape(onClose);
  const [data, setData] = useState(null);
  const [summary, setSummary] = useState(null); // { summary, partial }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    api.document(doc.doc_id).then(setData).catch((e) => setError(e.message));
  }, [doc.doc_id]);
  const summarize = async () => {
    setBusy(true);
    setError('');
    try {
      setSummary(await api.summarizeDocument(doc.doc_id));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="palette-backdrop" onMouseDown={onClose}>
      <div className="modal ws-wide" role="dialog" aria-modal="true" aria-label={doc.source} onMouseDown={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <h3 className="grow" style={{ overflowWrap: 'anywhere' }}>{doc.source}</h3>
          <button type="button" className="btn sm" onClick={summarize} disabled={busy || !data}><Icon name="sparkles" size="1em" /> {busy ? 'Summarizing…' : 'Summarize'}</button>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close" autoFocus><Icon name="x" /></button>
        </header>
        {error && <div className="error" role="alert">{error}</div>}
        {summary && (
          <section className="ws-card ws-result" style={{ margin: 0 }} aria-label="Summary">
            <MarkdownView source={summary.summary} />
            {summary.partial && <p className="muted small">This document is long, so the summary covers only its first part.</p>}
          </section>
        )}
        {!data && !error && <p className="muted">Opening…</p>}
        {data?.passages.map((p, i) => <p key={i} className="ws-passage">{p}</p>)}
      </div>
    </div>
  );
}
