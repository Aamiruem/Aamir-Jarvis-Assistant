// Contacts in and out as files: vCard (.vcf, from phones and Google/Outlook) and CSV (spreadsheets).

const clean = (v, max) => (v || '').trim().slice(0, max) || null;

/** One contact in the shape the API takes, or null when it has no name. */
function contact(c) {
  const name = clean(c.name || c.email || c.phone, 120);
  if (!name) return null;
  const m = /^(?:(\d{4})-?|--)?(\d{2})-?(\d{2})$/.exec((c.birthday || '').trim().slice(0, 10));
  return {
    name, phone: clean(c.phone, 40), email: clean(c.email, 254), company: clean(c.company, 120), notes: clean(c.notes, 500),
    favorite: false, tags: (c.tags || []).map((t) => t.trim()).filter(Boolean).slice(0, 12),
    birthday: m && Number(m[2]) <= 12 && Number(m[3]) <= 31 ? `${m[1] ? `${m[1]}-` : ''}${m[2]}-${m[3]}` : null,
  };
}

function quotedPrintable(value) {
  const bytes = [];
  for (let i = 0; i < value.length; i += 1) {
    const hex = value[i] === '=' && /^[0-9a-f]{2}$/i.test(value.slice(i + 1, i + 3));
    if (hex) {
      bytes.push(parseInt(value.slice(i + 1, i + 3), 16));
      i += 2;
    } else bytes.push(...new TextEncoder().encode(value[i]));
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}

export function parseVcf(text) {
  const lines = text.replace(/=\r?\n/g, '').replace(/\r?\n[ \t]/g, '').split(/\r?\n/); // unfold long lines
  const out = [];
  let c = null;
  for (const line of lines) {
    if (/^BEGIN:VCARD/i.test(line)) c = {};
    else if (/^END:VCARD/i.test(line)) {
      const done = c && contact(c);
      if (done) out.push(done);
      c = null;
    } else if (c) {
      const at = line.indexOf(':');
      if (at < 0) continue;
      const [key, ...params] = line.slice(0, at).split(';');
      let raw = line.slice(at + 1);
      if (params.some((p) => /QUOTED-PRINTABLE/i.test(p))) raw = quotedPrintable(raw);
      const parts = raw.split(/(?<!\\);/).map((v) => v.replace(/\\n/gi, ' ').replace(/\\(.)/g, '$1').trim());
      const whole = parts.filter(Boolean).join(' ');
      switch (key.replace(/^.*\./, '').toUpperCase()) {
        case 'FN': c.name = whole; break;
        case 'N': c.name ||= [parts[1], parts[2], parts[0]].filter(Boolean).join(' '); break;
        case 'TEL': c.phone ||= whole.replace(/^tel:/i, ''); break;
        case 'EMAIL': c.email ||= whole; break;
        case 'ORG': c.company ||= parts.filter(Boolean).join(', '); break;
        case 'NOTE': c.notes ||= whole; break;
        case 'BDAY': c.birthday ||= whole; break;
        case 'CATEGORIES': c.tags = raw.split(','); break;
        default:
      }
    }
  }
  return out;
}

/** CSV text → rows of cells ("a, b" and "" inside quotes are handled). */
export function parseCsvRows(text) {
  const src = text.replace(/^\ufeff/, '');
  const first = src.split(/\r?\n/, 1)[0];
  const sep = [',', ';', '\t'].sort((a, b) => first.split(b).length - first.split(a).length)[0];
  const rows = [];
  let row = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < src.length; i += 1) {
    const ch = src[i];
    if (quoted) {
      if (ch !== '"') cell += ch;
      else if (src[i + 1] === '"') { cell += '"'; i += 1; } else quoted = false;
    } else if (ch === '"' && !cell) quoted = true;
    else if (ch === sep) { row.push(cell); cell = ''; } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && src[i + 1] === '\n') i += 1;
      row.push(cell);
      if (row.some((v) => v.trim())) rows.push(row);
      row = [];
      cell = '';
    } else cell += ch;
  }
  row.push(cell);
  if (row.some((v) => v.trim())) rows.push(row);
  return rows;
}

// Column names used by Google Contacts, Outlook and this app's own export.
const COLUMNS = {
  name: /^(full |display )?name$/i, first: /^(first|given) name$/i, last: /^(last|family) name$|^surname$/i,
  phone: /^(phone|mobile|telephone)( 1 - value| number| phone)?$/i, email: /^e-?mail( 1 - value| address)?$/i,
  company: /^(company|organi[sz]ation( 1 - name| name)?)$/i, notes: /^notes?$/i, birthday: /^birthday$/i, tags: /^(tags|labels|categories|group membership)$/i,
};

export function parseContactsCsv(text) {
  const [head, ...rows] = parseCsvRows(text);
  if (!head) return [];
  const at = Object.fromEntries(Object.entries(COLUMNS).map(([key, re]) => [key, head.findIndex((h) => re.test(h.trim()))]));
  const get = (row, key) => (at[key] >= 0 ? row[at[key]] || '' : '');
  return rows
    .map((r) => contact({
      name: get(r, 'name') || `${get(r, 'first')} ${get(r, 'last')}`.trim(), phone: get(r, 'phone'), email: get(r, 'email'), company: get(r, 'company'),
      notes: get(r, 'notes'), birthday: get(r, 'birthday'), tags: get(r, 'tags').split(/[,;]| ::: /).map((t) => t.replace(/^\* ?/, '')).filter((t) => t && t !== 'myContacts'),
    }))
    .filter(Boolean);
}

export const parseContactsFile = (filename, text) => (/BEGIN:VCARD/i.test(text) || /\.vcf$/i.test(filename) ? parseVcf(text) : parseContactsCsv(text));

/** A cell for a spreadsheet; a leading = + - @ is defused so it can't run as a formula. */
const csvCell = (v) => {
  const s = String(v ?? '');
  const safe = /^[=@]|^[+-](?![\d\s()-]+$)/.test(s) ? `'${s}` : s;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
};

export function contactsToCsv(contacts) {
  const rows = contacts.map((c) => [c.name, c.phone, c.email, c.company, c.birthday, (c.tags || []).join(', '), c.notes]);
  return [['Name', 'Phone', 'Email', 'Company', 'Birthday', 'Tags', 'Notes'], ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n');
}
