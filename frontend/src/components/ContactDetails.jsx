import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { Icon } from '../icons.jsx';
import { inDays } from '../localTime.js';
import { toast } from '../ui.jsx';
import { useEscape } from '../useEscape.js';

const KINDS = { call: ['Call', 'phone'], email: ['Email', 'mail'], message: ['Message', 'chat'], meeting: ['Meeting', 'contacts'], note: ['Note', 'notes'] };
const day = (iso) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

/** One person: what happened with them, follow-ups, and a message written for them (never sent for you). */
export default function ContactDetails({ contact, onClose, onChanged }) {
  useEscape(onClose);
  const [data, setData] = useState(null);
  const [kind, setKind] = useState('call');
  const [note, setNote] = useState('');
  const [purpose, setPurpose] = useState('');
  const [channel, setChannel] = useState(contact.email ? 'email' : 'whatsapp');
  const [draft, setDraft] = useState(null);
  const [writing, setWriting] = useState(false);
  const [error, setError] = useState('');

  const load = () => api.contactHistory(contact.id).then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); }, [contact.id]);
  const run = async (fn, said) => {
    setError('');
    try {
      await fn();
      if (said) toast(said);
      await load();
      onChanged();
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    }
  };

  const log = async (e) => {
    e.preventDefault();
    if (await run(() => api.addContactEvent(contact.id, kind, note.trim()), 'Added to history')) setNote('');
  };
  const followUp = (days) =>
    run(() => api.addTask(`Follow up with ${contact.name}`, null, inDays(days), { contact_id: contact.id }), `Reminder set for ${day(inDays(days))}`);
  const write = async (e) => {
    e.preventDefault();
    setWriting(true);
    setError('');
    try {
      setDraft(await api.draftToContact(contact.id, purpose.trim(), channel));
    } catch (err) {
      setError(err.message);
    } finally {
      setWriting(false);
    }
  };
  const phone = (contact.phone || '').replace(/\D/g, '');
  const sendLink = draft && (channel === 'email'
    ? `mailto:${contact.email || ''}?subject=${encodeURIComponent(draft.subject)}&body=${encodeURIComponent(draft.body)}`
    : `https://wa.me/${phone}?text=${encodeURIComponent(draft.body)}`);

  return (
    <div className="palette-backdrop" onMouseDown={onClose}>
      <div className="modal ws-wide" role="dialog" aria-modal="true" aria-label={`${contact.name}: history and follow-ups`} onMouseDown={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <div className="grow">
            <h3>{contact.name}</h3>
            <span className="muted small">{data?.contact.last_contacted_at ? `Last in touch ${day(data.contact.last_contacted_at)}` : 'No contact logged yet'}</span>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close" autoFocus><Icon name="x" /></button>
        </header>
        {error && <div className="error" role="alert">{error}</div>}

        <div className="ws-row" role="group" aria-label="Follow up">
          <span className="muted small">Remind me to follow up</span>
          <button type="button" className="btn sm" onClick={() => followUp(1)}>Tomorrow</button>
          <button type="button" className="btn sm" onClick={() => followUp(3)}>In 3 days</button>
          <button type="button" className="btn sm" onClick={() => followUp(7)}>In a week</button>
        </div>
        {data?.follow_ups.length > 0 && (
          <ul className="ws-list" aria-label="Open follow-ups">
            {data.follow_ups.map((t) => (
              <li key={t.id}>
                <button type="button" className="check" aria-label={`Done: ${t.title}`} onClick={() => run(() => api.toggleTask(t.id, true), 'Done')} />
                <span className="grow">{t.title}{t.remind_at && <small className="muted"> · {day(t.remind_at)}</small>}</span>
              </li>
            ))}
          </ul>
        )}

        <form className="ws-row" onSubmit={write}>
          <input className="grow" value={purpose} onChange={(e) => setPurpose(e.target.value)} maxLength={1000} placeholder="Write a message about… e.g. moving our meeting to Friday" aria-label="What the message is about" />
          <select value={channel} onChange={(e) => { setChannel(e.target.value); setDraft(null); }} aria-label="Send with">
            <option value="email">Email</option>
            <option value="whatsapp" disabled={!phone}>WhatsApp</option>
          </select>
          <button className="btn" disabled={writing || purpose.trim().length < 2}>{writing ? 'Writing…' : 'Write it'}</button>
        </form>
        {draft && (
          <div className="ws-card" style={{ margin: 0 }}>
            {channel === 'email' && <label className="ws-field">Subject<input value={draft.subject} onChange={(e) => setDraft({ ...draft, subject: e.target.value })} /></label>}
            <label className="ws-field" style={{ margin: '8px 0' }}>Message<textarea rows={6} value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} /></label>
            <a className="btn primary sm" href={sendLink} target={channel === 'email' ? undefined : '_blank'} rel="noopener noreferrer">Open in {channel === 'email' ? 'my mail app' : 'WhatsApp'}</a>
          </div>
        )}

        <form className="ws-row" onSubmit={log}>
          <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="What happened">
            {Object.entries(KINDS).map(([id, [name]]) => <option key={id} value={id}>{name}</option>)}
          </select>
          <input className="grow" value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} placeholder="What was it about?" aria-label="History note" />
          <button className="btn" disabled={kind === 'note' && !note.trim()}>Add to history</button>
        </form>
        {data && (data.events.length ? (
          <ul className="ws-timeline" aria-label="History">
            {data.events.map((ev) => (
              <li key={ev.id}>
                <Icon name={KINDS[ev.kind]?.[1] || 'notes'} size="1em" />
                <div className="grow"><strong>{KINDS[ev.kind]?.[0] || ev.kind}</strong> <small className="muted">{day(ev.created_at)}</small>{ev.note && <div>{ev.note}</div>}</div>
                <button type="button" className="icon-btn" aria-label="Remove from history" onClick={() => run(() => api.deleteContactEvent(contact.id, ev.id))}><Icon name="trash" size="0.95em" /></button>
              </li>
            ))}
          </ul>
        ) : <p className="muted">Nothing logged yet. Add calls, emails and meetings to keep track.</p>)}
      </div>
    </div>
  );
}
