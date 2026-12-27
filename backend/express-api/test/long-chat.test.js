// Long conversations: the latest messages go to the AI word for word, older ones as a summary.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { InMemoryConversationRepository } from '../src/repositories/memory.js';
import { chatMemory, foldOlder } from '../src/routes/chat.js';

const talk = (n, from = 0) => Array.from({ length: n }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `m${from + i}` }));

test('a short chat is sent whole, without a summary', () => {
  const { history, summary } = chatMemory({ messages: talk(8) });
  assert.equal(history.length, 8);
  assert.equal(summary, '');
});

test('messages not in the summary yet are still sent', () => {
  assert.equal(chatMemory({ messages: talk(26) }).history[0].content, 'm0');
  const { history, summary } = chatMemory({ messages: talk(36), summary: 'Goa trip', summarized: 12 });
  assert.equal(history[0].content, 'm12');
  assert.equal(summary, 'Goa trip');
});

test('when summaries keep failing, only the latest messages are sent', () => {
  assert.equal(chatMemory({ messages: talk(80) }).history.length, 20);
});

test('older messages are folded into the summary in batches, once', async () => {
  const repo = new InMemoryConversationRepository();
  const user = { id: 'u1' };
  const c = await repo.create({ userId: 'u1', title: 't' });
  await repo.appendMessages(c._id, talk(28));
  const calls = [];
  const summarize = async (_user, previous, messages) => { calls.push([previous, messages.length]); return `summary ${calls.length}`; };
  assert.equal(await foldOlder(repo, user, c._id, summarize), false); // only 8 are older than the window
  await repo.appendMessages(c._id, talk(4, 28));
  assert.equal(await foldOlder(repo, user, c._id, summarize), true);
  assert.equal(await foldOlder(repo, user, c._id, summarize), false);
  await repo.appendMessages(c._id, talk(10, 32));
  await foldOlder(repo, user, c._id, summarize);
  assert.deepEqual(calls, [['', 12], ['summary 1', 10]]);
  const saved = await repo.findForUser('u1', c._id);
  assert.equal(saved.summary, 'summary 2');
  assert.equal(chatMemory(saved).history[0].content, 'm22');
  assert.equal(await foldOlder(repo, { id: 'someone-else' }, c._id, summarize), false);
});
