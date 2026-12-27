// The name shown for the signed-in person. An account can hold a placeholder ("AI", "user") typed at
// sign-up; then the owner's real name, or a name made from the email address, is shown instead.
// Saving the Profile form in Settings stores it for good.
import { CONTACT_EMAIL } from './siteLinks.js';

export const OWNER_NAME = 'Aamir Hussain Azad';
const PLACEHOLDER = /^(ai|a\.i\.?|user|admin|test|me|name|azarvis|jarvis)?$/i;

export function realName(name, email = '') {
  const given = (name || '').trim();
  if (!PLACEHOLDER.test(given)) return given;
  if (email.trim().toLowerCase() === CONTACT_EMAIL) return OWNER_NAME;
  const words = email.split('@')[0].split(/[^a-z]+/i).filter((w) => w.length > 1);
  return words.map((w) => w[0].toUpperCase() + w.slice(1)).join(' ') || given || 'You';
}

export const withRealName = (user) => (user ? { ...user, name: realName(user.name, user.email) } : user);

/** "Aamir Hussain Azad" → "AA"; one word → one letter. */
export function initials(name) {
  const words = (name || '').trim().split(/\s+/).filter(Boolean);
  const picked = words.length > 1 ? [words[0], words.at(-1)] : words;
  return picked.map((w) => [...w][0].toUpperCase()).join('') || '?';
}
