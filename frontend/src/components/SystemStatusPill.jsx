import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { aiProblemOf } from './AiNotice.jsx';

// Top bar: is Azarvis able to answer right now? From GET /api/health (gateway + AI service +
// Claude key), re-checked every minute and whenever the window comes back into focus.
const LABELS = {
  ok: ['Online', 'All systems online: Azarvis can answer.'],
  ai_down: ['AI offline', 'The AI service is not running. Start Azarvis on this PC (npm run dev).'],
  no_key: ['No AI key', 'No AI key is set, so Azarvis can not answer yet.'],
  invalid_key: ['Key rejected', 'The AI key was rejected. Add a new one in Settings.'],
  no_credits: ['No credits', 'The AI account is out of credits.'],
  unreachable: ['AI unreachable', 'Azarvis can not reach the AI provider (internet?).'],
  offline: ['Offline', 'This device is offline.'],
  checking: ['Checking…', 'Checking the AI service.'],
};

export default function SystemStatusPill({ onOpen }) {
  const [state, setState] = useState('checking');
  useEffect(() => {
    let alive = true;
    const check = () =>
      api
        .health()
        .then((h) => alive && setState(aiProblemOf(h) || 'ok'))
        .catch(() => alive && setState(navigator.onLine === false ? 'offline' : 'ai_down'));
    check();
    const id = setInterval(check, 60_000);
    window.addEventListener('focus', check);
    return () => {
      alive = false;
      clearInterval(id);
      window.removeEventListener('focus', check);
    };
  }, []);
  const [label, detail] = LABELS[state] || LABELS.ai_down;
  const tone = state === 'ok' ? 'ok' : state === 'checking' ? 'muted' : 'bad';
  return (
    <button type="button" className={`status-pill status-pill--${tone}`} onClick={onOpen} title={`${detail} Click for Settings.`} aria-label={`System status: ${label}. Open Settings`}>
      <i aria-hidden="true" />
      <span>{label}</span>
    </button>
  );
}
