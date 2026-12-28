import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import AiKeyForm from './AiKeyForm.jsx';

const STATUS = { ok: 'Working', invalid_key: 'Key rejected', no_credits: 'Out of credits', unreachable: "Can't be reached", unknown: 'Not checked yet' };

/** Settings → AI connection: which AI services have a key, whether each works, and adding one. */
export default function AiConnection() {
  const [models, setModels] = useState(null);
  const [canSet, setCanSet] = useState(false);
  const [problem, setProblem] = useState('');
  const load = useCallback(() => {
    api.health().then((h) => setCanSet(Boolean(h?.canSetKey))).catch(() => {});
    api.chatModels().then((m) => { setModels(m); setProblem(''); }).catch((e) => setProblem(e.message));
  }, []);
  useEffect(() => { load(); }, [load]);
  // The first answer can come before a new key has been checked: look once more.
  useEffect(() => {
    if (!models?.some((m) => m.status === 'unknown')) return undefined;
    const t = setTimeout(load, 3000);
    return () => clearTimeout(t);
  }, [models, load]);

  return (
    <section className="ws-card" aria-label="AI connection">
      {problem && <div className="error" role="alert">{problem}</div>}
      {models?.length === 0 && <p>No AI key yet.</p>}
      {models?.length > 0 && (
        <ul className="ws-list" style={{ marginBottom: 12 }}>
          {models.map((m) => (
            <li key={m.id}>
              <span className="grow"><strong>{m.name}</strong> <span className="muted small">{m.model}</span></span>
              <span className={`ai-state ${m.status}`}>{STATUS[m.status] || m.status}{m.active && m.status === 'ok' ? ' · in use' : ''}</span>
            </li>
          ))}
        </ul>
      )}
      {canSet ? <AiKeyForm onConnected={load} saved={models?.some((m) => m.id === 'gateway')} /> : <p className="muted small">Keys can only be added on the computer Azarvis runs on.</p>}
    </section>
  );
}
