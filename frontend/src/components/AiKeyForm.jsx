import { useState } from 'react';
import { api } from '../api.js';
import { Icon } from '../icons.jsx';
import { toast } from '../ui.jsx';
import './Workspace.css';

const PROVIDERS = {
  gateway: { name: 'AI gateway', hint: 'Any service that works like OpenAI: its address ends in /v1.', url: 'https://api.cantrustai.xyz/v1', model: 'anthropic/claude-opus-5.5' },
  anthropic: { name: 'Claude', hint: 'Create a key at', link: 'https://console.anthropic.com/settings/keys' },
  gemini: { name: 'Gemini', hint: 'Create a free key at', link: 'https://aistudio.google.com/apikey' },
  openai: { name: 'OpenAI', hint: 'Create a key at', link: 'https://platform.openai.com/api-keys' },
};

// Models the gateway answers with, for the suggestions; any other name can be typed.
const MODELS = [['anthropic/claude-haiku-5.5', 'Fastest, far cheaper'], ['anthropic/claude-sonnet-5.5', 'In between'], ['anthropic/claude-opus-5.5', 'Most capable, uses many credits']];

/** Paste a key: it is tested with the provider and saved on this PC only when it works. */
export default function AiKeyForm({ onConnected, saved = false }) {
  const [provider, setProvider] = useState('gateway');
  const [url, setUrl] = useState(PROVIDERS.gateway.url);
  const [model, setModel] = useState(PROVIDERS.gateway.model);
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const p = PROVIDERS[provider];
  const keep = saved && provider === 'gateway' && !key.trim(); // only the model changes

  const connect = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const saved = await api.connectAiKey({ provider, key: key.trim(), ...(provider === 'gateway' ? { url: url.trim(), model: model.trim() } : {}) });
      setKey('');
      toast(`${PROVIDERS[saved.provider].name} is connected`);
      onConnected?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="ai-key" onSubmit={connect}>
      <div className="ws-filters" role="group" aria-label="AI service">
        {Object.entries(PROVIDERS).map(([id, x]) => (
          <button key={id} type="button" className="ws-filter" aria-pressed={provider === id} onClick={() => { setProvider(id); setError(''); }}>{x.name}</button>
        ))}
      </div>
      <p className="muted small">{p.hint}{p.link && <> <a href={p.link} target="_blank" rel="noopener noreferrer">{new URL(p.link).hostname}</a></>}</p>
      {provider === 'gateway' && (
        <div className="ai-key-row">
          <label className="ws-field">Address<input value={url} onChange={(e) => setUrl(e.target.value)} inputMode="url" required /></label>
          <label className="ws-field">Model<input value={model} onChange={(e) => setModel(e.target.value)} list="ai-models" required /></label>
          <datalist id="ai-models">{MODELS.map(([id, note]) => <option key={id} value={id}>{note}</option>)}</datalist>
        </div>
      )}
      <div className="ws-row">
        <input className="grow" type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder={saved && provider === 'gateway' ? 'Leave empty to keep your saved key' : `Paste your ${p.name} API key`} aria-label={`${p.name} API key`} autoComplete="off" spellCheck={false} />
        <button className="btn primary" disabled={busy || (!keep && key.trim().length < 8)}><Icon name="key" size="1em" /> {busy ? 'Testing…' : 'Test and connect'}</button>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      <p className="muted small">The key is saved on this PC only. Your chats, and the files and pictures you ask about, are sent to the service you connect.</p>
    </form>
  );
}
