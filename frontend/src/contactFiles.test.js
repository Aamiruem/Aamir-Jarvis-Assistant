import { describe, expect, it } from 'vitest';
import { contactsToCsv, parseContactsCsv, parseContactsFile, parseCsvRows, parseVcf } from './contactFiles.js';

describe('contacts from files', () => {
  it('reads a phone vCard: folded lines, several numbers, escapes, birthdays', () => {
    const [a, b] = parseVcf([
      'BEGIN:VCARD', 'VERSION:3.0', 'N:Khan;Sara;;;', 'FN:Sara Khan', 'item1.TEL;TYPE=CELL:+91 98765 43210', 'TEL:111', 'EMAIL;TYPE=INTERNET:sara@example.com',
      'ORG:Acme\\, Inc.;Design', 'NOTE:Met at the con', ' ference', 'BDAY:19980312', 'CATEGORIES:client,delhi', 'END:VCARD',
      'BEGIN:VCARD', 'N:Rao;Dev;;;', 'BDAY:--0704', 'END:VCARD', 'BEGIN:VCARD', 'VERSION:3.0', 'END:VCARD',
    ].join('\r\n'));
    expect(a).toEqual({
      name: 'Sara Khan', phone: '+91 98765 43210', email: 'sara@example.com', company: 'Acme, Inc., Design', notes: 'Met at the conference',
      favorite: false, tags: ['client', 'delhi'], birthday: '1998-03-12',
    });
    expect(b).toMatchObject({ name: 'Dev Rao', birthday: '07-04', phone: null });
  });
  it('reads quoted-printable names from old phones', () => {
    expect(parseVcf('BEGIN:VCARD\nFN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Zo=C3=AB\nEND:VCARD')[0].name).toBe('Zoë');
  });
  it('reads Google and Outlook CSV columns, quotes and other separators', () => {
    expect(parseCsvRows('a;"b ""x""; c"\r\n\r\n1;2')).toEqual([['a', 'b "x"; c'], ['1', '2']]);
    const [g] = parseContactsCsv('First Name,Last Name,Labels,E-mail 1 - Value,Phone 1 - Value,Organization Name\nSara,Khan,* myContacts ::: client,s@x.io,123,Acme');
    expect(g).toMatchObject({ name: 'Sara Khan', email: 's@x.io', phone: '123', company: 'Acme', tags: ['client'] });
    expect(parseContactsFile('x.csv', 'Colour,Size\nred,2')).toEqual([]);
  });
  it('exports what it can import again, and defuses formulas', () => {
    const c = { name: 'Dev, Rao', phone: '+91 98765', email: null, company: '=HYPERLINK("x")', birthday: '07-04', tags: ['a', 'b'], notes: 'two\nlines' };
    const csv = contactsToCsv([c]);
    expect(csv).toContain("'=HYPERLINK");
    expect(csv).toContain('+91 98765');
    expect(parseContactsCsv(csv)[0]).toMatchObject({ name: 'Dev, Rao', phone: '+91 98765', birthday: '07-04', tags: ['a', 'b'], notes: 'two\nlines' });
  });
});
