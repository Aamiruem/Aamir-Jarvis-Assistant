import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import SiteFooter from './SiteFooter.jsx';

describe('site footer', () => {
  it.each([['full', {}], ['compact', { compact: true }]])('links to AgriSmart and the portfolio (%s)', (_, props) => {
    const html = renderToStaticMarkup(<SiteFooter {...props} />);
    expect(html).toContain('href="https://agrismart-two-iota.vercel.app/dashboard"');
    expect(html).toContain('href="https://aamir-hussain-azad.vercel.app/"');
    expect(html).toMatch(/AgriSmart/);
  });
});
