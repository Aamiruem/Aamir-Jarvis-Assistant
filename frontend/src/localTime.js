// Times in the browser's own time zone, for <input type="datetime-local"> and the snooze buttons.
const pad = (n) => String(n).padStart(2, '0');

/** An ISO time as the input's value ("2026-05-04T18:30"), or '' for none. */
export function toLocalInput(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** The input's value (local time) as an ISO time in UTC, or null. */
export const fromLocalInput = (value) => (value ? new Date(value).toISOString() : null);

/** `days` from now at `hour` o'clock local time. */
export function inDays(days, hour = 9, now = new Date()) {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + days, hour).toISOString();
}

/** Days until a birthday ("MM-DD" or "YYYY-MM-DD"): 0 = today. Null when there is none. */
export function daysToBirthday(birthday, now = new Date()) {
  const m = /^(?:(\d{4})-)?(\d{2})-(\d{2})$/.exec(birthday || '');
  if (!m) return null;
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const on = (year) => Date.UTC(year, Number(m[2]) - 1, Number(m[3]));
  const next = on(now.getFullYear()) >= today ? on(now.getFullYear()) : on(now.getFullYear() + 1);
  return Math.round((next - today) / 86_400_000);
}
