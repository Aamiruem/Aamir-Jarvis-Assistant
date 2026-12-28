// Memory, Tasks, Contacts, Files, Vision, the approvals inbox and the chat's AI picker, mounted for real with a fake API.
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { daysToBirthday, fromLocalInput, inDays, toLocalInput } from '../localTime.js';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const fake = {};
const streamChat = vi.fn();
vi.mock('../api.js', () => ({
  api: new Proxy({}, { get: (_, k) => (...a) => (fake[k] ? fake[k](...a) : Promise.reject(new Error(`no fake for ${String(k)}`))) }),
  streamChat: (...a) => streamChat(...a),
  requestRaw: () => Promise.reject(new Error('no audio in tests')),
}));
const { default: MemoryPanel, readMemoryFile } = await import('./MemoryPanel.jsx');
const { default: TasksPanel } = await import('./TasksPanel.jsx');
const { default: ContactsPanel } = await import('./ContactsPanel.jsx');
const { default: KnowledgePanel } = await import('./KnowledgePanel.jsx');
const { default: VisionPanel } = await import('./VisionPanel.jsx');
const { default: AgentsPanel } = await import('./AgentsPanel.jsx');
const { default: Chat } = await import('./Chat.jsx');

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
const named = (text) => (b) => b.textContent.trim() === text || b.getAttribute('aria-label') === text;
const button = (text) => [...host.querySelectorAll('button')].find(named(text));
const field = (label) => host.querySelector(`[aria-label="${label}"]`);
const click = async (el) => { await act(async () => el.click()); await settle(); };
const type = (el, value) => act(async () => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set.call(el, value);
  el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
});

beforeEach(() => {
  for (const k of Object.keys(fake)) delete fake[k];
  streamChat.mockReset();
  localStorage.clear();
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  if (root) act(() => root.unmount());
  host?.remove();
  root = null;
});

describe('times', () => {
  it('round-trips local times and counts days to a birthday', () => {
    expect(fromLocalInput(toLocalInput('2026-05-04T13:00:00.000Z'))).toBe('2026-05-04T13:00:00.000Z');
    expect(toLocalInput(null)).toBe('');
    expect(new Date(inDays(1, 9, new Date(2026, 11, 31, 20))).getTime()).toBe(new Date(2027, 0, 1, 9).getTime());
    expect(daysToBirthday('1998-01-02', new Date(2026, 11, 31, 23))).toBe(2);
    expect(daysToBirthday('12-31', new Date(2026, 11, 31, 23))).toBe(0);
    expect(daysToBirthday('')).toBeNull();
  });
});

describe('Memory', () => {
  it('reads its own export and plain text lists', () => {
    expect(readMemoryFile('{"memories":[{"fact":"Likes tea","category":"preference","pinned":true}]}')).toEqual([{ fact: 'Likes tea', category: 'preference', pinned: true }]);
    expect(readMemoryFile('- One\n\n• Two').map((m) => m.fact)).toEqual(['One', 'Two']);
    expect(readMemoryFile('42')).toEqual([]);
  });
  it('suggests facts, and saves only the one that is accepted', async () => {
    fake.memories = async () => [{ id: 1, fact: 'Lives in Delhi', category: 'personal', pinned: false }];
    fake.suggestMemories = async () => ({ suggestions: [{ fact: 'Prefers short answers', category: 'preference' }] });
    fake.addMemory = vi.fn(async () => ({ id: 2 }));
    await mount(MemoryPanel);
    expect(host.textContent).toContain('Lives in Delhi');
    await click(button('Find facts in my chats'));
    expect(host.textContent).toContain('Prefers short answers');
    expect(fake.addMemory).not.toHaveBeenCalled();
    await click(host.querySelector('.ws-list .btn.primary'));
    expect(fake.addMemory.mock.calls[0][0]).toBe('Prefers short answers');
  });
});

describe('Tasks', () => {
  it('opens a task and ticks one of its steps', async () => {
    fake.tasks = async () => [{ id: 7, title: 'File taxes', done: false, priority: 'high', repeat: '', notes: '', subtasks: [{ title: 'Find form', done: false }], due: null, remind_at: null, created_at: '2026-05-01T00:00:00Z' }];
    fake.updateTask = vi.fn(async () => ({}));
    await mount(TasksPanel);
    await click([...host.querySelectorAll('.item-title')].find((e) => e.textContent.includes('File taxes')));
    await click(host.querySelector('.ws-steps input[type="checkbox"]'));
    expect(fake.updateTask).toHaveBeenCalledWith(7, { subtasks: [{ title: 'Find form', done: true }] });
  });
});

describe('One-line scheduling', () => {
  it('lets the server read the time in the text and says when the reminder is', async () => {
    fake.tasks = async () => [];
    fake.addTask = vi.fn(async () => ({ id: 1, title: 'Call the bank', remind_at: inDays(1, 11) }));
    await mount(TasksPanel, {});
    await type(field('New task'), 'Call the bank tomorrow 11am');
    await act(async () => field('New task').form.requestSubmit());
    await settle();
    expect(fake.addTask).toHaveBeenCalledWith('Call the bank tomorrow 11am', '', null, { priority: 'normal', repeat: '', read_time: true });
    expect(field('New task').value).toBe('');
  });
});

describe('Contacts', () => {
  const sara = { id: 3, name: 'Sara Khan', email: 'sara@example.com', phone: null, company: null, notes: null, favorite: false, tags: ['client'], birthday: null };
  beforeEach(() => {
    fake.contacts = async () => [sara, { ...sara, id: 4, name: 'Dev Rao', tags: [] }];
  });
  it('filters by tag', async () => {
    await mount(ContactsPanel, {});
    await click([...host.querySelectorAll('.ws-filter')].find((b) => b.textContent === 'client'));
    expect(host.textContent).toContain('Sara Khan');
    expect(host.textContent).not.toContain('Dev Rao');
  });
  it('saves a contact that has no email or phone', async () => {
    fake.contacts = async () => [{ ...sara, email: null }];
    fake.updateContact = vi.fn(async () => ({}));
    await mount(ContactsPanel, {});
    await click(button('Edit Sara Khan'));
    await act(async () => host.querySelector('form.modal').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
    await settle();
    expect(fake.updateContact.mock.calls[0]).toMatchObject([3, { name: 'Sara Khan', email: null, tags: ['client'] }]);
    expect(host.querySelector('form.modal')).toBeNull();
  });
  it('sets a follow-up tied to the person and drafts a message without sending it', async () => {
    fake.contactHistory = async () => ({ contact: sara, events: [{ id: 1, kind: 'call', note: 'Talked price', created_at: '2026-05-01T10:00:00Z' }], follow_ups: [] });
    fake.addTask = vi.fn(async () => ({}));
    fake.draftToContact = vi.fn(async () => ({ subject: 'Friday', body: 'Hi Sara' }));
    await mount(ContactsPanel, {});
    await click(button('Sara Khan'));
    expect(host.textContent).toContain('Talked price');
    await click(button('Tomorrow'));
    expect(fake.addTask.mock.calls[0][0]).toBe('Follow up with Sara Khan');
    expect(fake.addTask.mock.calls[0][3]).toEqual({ contact_id: 3 });
    await type(field('What the message is about'), 'move to Friday');
    await click(button('Write it'));
    expect(fake.draftToContact).toHaveBeenCalledWith(3, 'move to Friday', 'email');
    expect(host.querySelector('.modal a[href^="mailto:sara@example.com"]').href).toContain('body=Hi%20Sara');
  });
});

describe('Files', () => {
  const docs = [{ doc_id: 'a', source: 'policy.docx', chunks: 2 }, { doc_id: 'b', source: 'notes.txt', chunks: 1 }];
  beforeEach(() => {
    fake.documents = async () => docs;
    fake.documentFormats = async () => ({ extensions: ['.docx', '.txt'], max_mb: 20 });
  });
  it('asks only the ticked documents and shows numbered sources', async () => {
    fake.askDocuments = vi.fn(async () => ({ answer: 'You get 20 days [1].', sources: [{ number: 1, source: 'policy.docx', doc_id: 'a', text: '20 days of leave', score: 0.8 }] }));
    await mount(KnowledgePanel);
    await click(field('Ask only policy.docx'));
    await type(field('Search documents'), 'How much leave?');
    await click(button('Ask'));
    expect(fake.askDocuments).toHaveBeenCalledWith('How much leave?', ['a']);
    expect(host.textContent).toContain('You get 20 days');
    expect(host.textContent).toContain('[1] policy.docx');
  });
  it('still shows the matching passages when the AI cannot answer', async () => {
    fake.askDocuments = async () => { throw new Error('No key'); };
    fake.searchDocuments = async () => [{ source: 'notes.txt', text: 'Leave is 20 days', score: 0.5 }];
    await mount(KnowledgePanel);
    await type(field('Search documents'), 'leave');
    await click(button('Ask'));
    expect(host.textContent).toContain('No key');
    expect(host.querySelector('.hit').textContent).toContain('Leave is 20 days');
  });
  it('one unreadable file does not stop the rest', async () => {
    fake.uploadDocument = vi.fn(async (f) => { if (f.name === 'bad.docx') throw new Error('It is damaged'); });
    await mount(KnowledgePanel);
    const input = host.querySelector('.dropzone input');
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'bad.docx'), new File(['x'], 'ok.txt'), new File(['x'], 'app.exe')] });
    await act(async () => input.dispatchEvent(new Event('change', { bubbles: true })));
    await settle();
    expect(fake.uploadDocument).toHaveBeenCalledTimes(2);
    expect(host.querySelector('.error').textContent).toMatch(/Skipped app\.exe.*bad\.docx: It is damaged/);
  });
});

describe('Vision', () => {
  it('sends the chosen job with the picture and shows the text', async () => {
    fake.analyzeImage = vi.fn(async () => ({ description: 'Total: 450', faces: [], stats: { width: 10, height: 10 } }));
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    vi.stubGlobal('Image', class { naturalWidth = 10; naturalHeight = 10; set src(_) { setTimeout(() => this.onload(), 0); } });
    await mount(VisionPanel);
    await click(button('Read text'));
    const input = host.querySelector('input[type="file"]');
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'bill.png', { type: 'image/png' })] });
    await act(async () => input.dispatchEvent(new Event('change', { bubbles: true })));
    await settle();
    await settle();
    expect(fake.analyzeImage.mock.calls[0][2]).toEqual({ mode: 'text' });
    expect(host.textContent).toContain('Total: 450');
    vi.unstubAllGlobals();
  });
});

describe('Agents', () => {
  it('lists approvals from other runs and approves one', async () => {
    fake.orchestratorRuns = async () => [];
    let left = [{ id: 'p1', run_id: 'r9', tool: 'update_task', input: { id: 1 }, status: 'pending', run_instruction: 'Plan my week' }];
    fake.pendingApprovals = async () => left;
    fake.decideApproval = vi.fn(async () => { left = []; return {}; });
    await mount(AgentsPanel);
    expect(host.textContent).toContain('Plan my week');
    await click(button('Approve'));
    expect(fake.decideApproval).toHaveBeenCalledWith('r9', 'p1', true);
    expect(host.textContent).not.toContain('Plan my week');
  });
});

describe('Chat AI picker', () => {
  const two = [{ id: 'anthropic', name: 'Claude', model: 'm1', status: 'ok' }, { id: 'gateway', name: 'AI gateway', model: 'm2', status: 'ok' }];
  it('sends the chosen AI, remembers it, and says when another one answered', async () => {
    fake.health = async () => ({ ai: 'up', claude: 'ok' });
    fake.chatModels = async () => two;
    streamChat.mockImplementation(async (_m, _c, onEvent) => {
      onEvent({ type: 'provider', id: 'gateway', name: 'AI gateway', model: 'm2', switched: true });
      onEvent({ type: 'text', text: 'Hello' });
    });
    await mount(Chat, { userId: 'u', conversationId: null, onConversation: vi.fn() });
    await type(field('Which AI answers'), 'gateway');
    await type(field('Message Azarvis'), 'tell me a story');
    await click(field('Send'));
    expect(streamChat.mock.calls[0][4]).toEqual({ voice: false, provider: 'gateway' });
    expect(localStorage.getItem('azarvis.chatModel')).toBe('gateway');
    expect(host.textContent).toContain('answered by AI gateway');
  });
  it('keeps a request handed over from another screen', async () => {
    fake.health = async () => ({ ai: 'up', claude: 'ok' });
    fake.chatModels = async () => two;
    streamChat.mockImplementation(async (_m, _c, onEvent) => onEvent({ type: 'text', text: 'Sure.' }));
    await mount(Chat, { userId: 'u', conversationId: null, onConversation: vi.fn(), prompt: { id: 1, text: 'tell me a story', send: true } });
    expect([...host.querySelectorAll('.msg')].map((m) => m.textContent)).toEqual(['tell me a story', expect.stringContaining('Sure.')]);
    expect(host.textContent).not.toContain('undefined');
  });
  it('ignores a remembered AI whose key is gone, and hides the picker when there is only one', async () => {
    localStorage.setItem('azarvis.chatModel', 'gateway');
    fake.health = async () => ({ ai: 'up', claude: 'ok' });
    fake.chatModels = async () => [two[0]];
    streamChat.mockResolvedValue();
    await mount(Chat, { userId: 'u', conversationId: null, onConversation: vi.fn() });
    expect(field('Which AI answers')).toBeNull();
    await type(field('Message Azarvis'), 'tell me a story');
    await click(field('Send'));
    expect(streamChat.mock.calls[0][4].provider).toBe('');
  });
});
