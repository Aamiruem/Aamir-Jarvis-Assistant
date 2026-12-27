import { expect, test } from 'vitest';
import { CONTACT_EMAIL } from './siteLinks.js';
import { initials, realName, withRealName } from './userName.js';

test('a placeholder name becomes the real one', () => {
  expect(realName('AI', CONTACT_EMAIL)).toBe('Aamir Hussain Azad');
  expect(realName(' user ', 'priya.sharma92@example.com')).toBe('Priya Sharma');
  expect(realName('', '')).toBe('You');
});

test('a name someone chose is left alone', () => {
  expect(realName('Aisha', CONTACT_EMAIL)).toBe('Aisha');
  expect(realName('आमिर', 'x@example.com')).toBe('आमिर');
  expect(withRealName(null)).toBe(null);
});

test('initials', () => {
  expect(initials('Aamir Hussain Azad')).toBe('AA');
  expect(initials('Priya')).toBe('P');
  expect(initials('')).toBe('?');
});
