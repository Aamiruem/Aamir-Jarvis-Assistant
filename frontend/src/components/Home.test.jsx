// Home and the "connect an AI key" form, mounted for real with a fake API.
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIVE_APPS } from '../siteLinks.js';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const fake = {};
vi.mock('../api.js', () => ({
  api: new Proxy({}, { get: (_, k) => (...a) => (fake[k] ? fake[k](...a) : Promise.reject(new Error(`no fake for ${String(k)}`))) }),
}));
const { default: HomePanel } = await import('./HomePanel.jsx');
const { default: AiKeyForm } = await import('./AiKeyForm.jsx');
const { default: AiConnection } = await import('./AiConnection.jsx');

let root;
let host;
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
async function mount(type, props) {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => root.render(createElement(type, props)));
  await settle();
}
const button = (text) => [...host.querySelectorAll('button')].find((b) => b.textContent.trim() === text || b.getAttribute('aria-label') === text);
const field = (label) => host.querySelector(`[aria-label="${label}"]`);
const click = async (el) => { await act(async () => el.click()); await settle(); };
const type = (el, value) => act(async () => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
});
const home = (over = {}) => ({ user: { name: 'Aamir Hussain Azad' }, conversations: [], onOpenTab: vi.fn(), onAsk: vi.fn(), onOpenConversation: vi.fn(), onStartSession: vi.fn(), ...over });

beforeEach(() => {
  for (const k of Object.keys(fake)) delete fake[k];
  Object.assign(fake, {
    health: async () => ({ server: 'up', ai: 'up', claude: 'ok' }),
    tasks: async () => [{ id: 1, title: 'File my taxes', done: false }, { id: 2, title: 'Old', done: true }],
    notifications: async () => [{ id: 1, read: false }],
    memories: async () => [],
    systemStatus: async () => { throw new Error('off'); },
  });
});
afterEach(() => {
  if (root) act(() => root.unmount());
  host?.remove();
  root = null;
});

describe('Home', () => {
  it('greets by first name, counts live data and lists every project', async () => {
    await mount(HomePanel, home());
    expect(host.querySelector('h2').textContent).toMatch(/, Aamir$/);
    expect(button('1 Open tasks: open')).toBeTruthy();
    expect(button('1 Unread alerts: open')).toBeTruthy();
    expect(host.textContent).not.toContain('Old');
    for (const a of LIVE_APPS) expect(host.querySelector(`a[href="${a.href}"]`)).toBeTruthy();
  });

  it('sends what you ask, and opens files (not the voice agent) for your documents', async () => {
    const props = home();
    await mount(HomePanel, props);
    await type(field('Command for Azarvis'), '  plan my week ');
    await click(button('Ask Azarvis'));
    expect(props.onAsk).toHaveBeenCalledWith('plan my week', true);
    await click(button('Set a reminder'));
    expect(props.onAsk).toHaveBeenLastCalledWith('Remind me to ', false);
    await click(button('Ask my files'));
    expect(props.onOpenTab).toHaveBeenLastCalledWith('files');
  });

  it('opens any of the extra tools', async () => {
    const props = home({ tools: [{ id: 'command', label: 'Command Center', icon: 'dashboard', hue: 190 }] });
    await mount(HomePanel, props);
    await click(button('Command Center'));
    expect(props.onOpenTab).toHaveBeenCalledWith('command');
  });

  it('says so when data cannot load, instead of only showing zeros', async () => {
    fake.tasks = async () => { throw new Error('Tasks are unavailable'); };
    await mount(HomePanel, home());
    expect(host.textContent).toContain('Tasks are unavailable');
  });

  it('lets you paste a new key when the saved one is rejected, on this PC only', async () => {
    fake.health = async () => ({ server: 'up', ai: 'up', claude: 'invalid_key', canSetKey: true });
    await mount(HomePanel, home());
    await settle();
    expect(field('AI gateway API key')).toBeTruthy();
    act(() => root.unmount());
    host.remove();
    fake.health = async () => ({ server: 'up', ai: 'up', claude: 'invalid_key', canSetKey: false });
    await mount(HomePanel, home());
    await settle();
    expect(field('AI gateway API key')).toBeNull();
  });
});

describe('AI key form', () => {
  it('sends the key with the gateway address and model, then clears it', async () => {
    fake.connectAiKey = vi.fn(async () => ({ provider: 'gateway', name: 'AI gateway' }));
    const onConnected = vi.fn();
    await mount(AiKeyForm, { onConnected });
    expect(field('AI gateway API key').type).toBe('password');
    expect(button('Test and connect').disabled).toBe(true);
    await type(field('AI gateway API key'), ' secret-key-1 ');
    await click(button('Test and connect'));
    expect(fake.connectAiKey).toHaveBeenCalledWith({ provider: 'gateway', key: 'secret-key-1', url: 'https://api.cantrustai.xyz/v1', model: 'anthropic/claude-opus-5.5' });
    expect(onConnected).toHaveBeenCalled();
    expect(field('AI gateway API key').value).toBe('');
  });

  it('connects a Gemini key without asking for an address', async () => {
    fake.connectAiKey = vi.fn(async () => ({ provider: 'gemini', name: 'Google Gemini' }));
    await mount(AiKeyForm, {});
    await click(button('Gemini'));
    await type(field('Gemini API key'), 'AQ.secret-key-1');
    await click(button('Test and connect'));
    expect(fake.connectAiKey).toHaveBeenCalledWith({ provider: 'gemini', key: 'AQ.secret-key-1' });
  });

  it('shows why a key was refused and keeps it so you can fix it', async () => {
    fake.connectAiKey = vi.fn(async () => { throw new Error('Claude says this key is not valid'); });
    await mount(AiKeyForm, {});
    await click(button('Claude'));
    await type(field('Claude API key'), 'sk-ant-wrong');
    await click(button('Test and connect'));
    expect(fake.connectAiKey).toHaveBeenCalledWith({ provider: 'anthropic', key: 'sk-ant-wrong' });
    expect(host.querySelector('[role="alert"]').textContent).toContain('not valid');
    expect(field('Claude API key').value).toBe('sk-ant-wrong');
  });

  it('Settings shows whether each service works', async () => {
    fake.health = async () => ({ canSetKey: false });
    fake.chatModels = async () => [{ id: 'anthropic', name: 'Claude', model: 'claude-opus-5-5', status: 'invalid_key', active: false }, { id: 'gateway', name: 'AI gateway', model: 'm', status: 'ok', active: true }];
    await mount(AiConnection, {});
    expect(host.textContent).toContain('Key rejected');
    expect(host.textContent).toContain('Working · in use');
    expect(host.querySelector('form')).toBeNull();
  });
});
