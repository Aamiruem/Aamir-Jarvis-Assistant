// AI_DAILY_LIMIT: how many AI requests one person may make per day on a public website.
import assert from 'node:assert/strict';
import http from 'node:http';
import { after, before, test } from 'node:test';

let upstream, server, base, container;

before(async () => {
  upstream = http.createServer((req, res) => {
    req.resume();
    req.on('end', () => res.writeHead(200, { 'Content-Type': 'application/json' }).end('{}'));
  });
  await new Promise((r) => upstream.listen(0, r));
  Object.assign(process.env, { NODE_ENV: 'test', JWT_SECRET: 'test-secret', INTERNAL_API_KEY: 'test-internal', AI_DAILY_LIMIT: '2', AI_SERVICE_URL: `http://127.0.0.1:${upstream.address().port}` });
  const { createApp } = await import('../src/app.js');
  const { createContainer } = await import('../src/container.js');
  const { MemorySender } = await import('../src/auth/notifiers.js');
  container = createContainer({ storage: 'memory', notifier: new MemorySender() });
  server = createApp(container).listen(0);
  await new Promise((r) => server.once('listening', r));
  base = `http://127.0.0.1:${server.address().port}`;
});

after(() => {
  server?.close();
  upstream?.close();
});

const post = async (path, id, role = 'user') => {
  const token = container.tokens.signAccess({ id, name: 'Test', role }, 'family-1');
  const res = await fetch(base + path, { method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, body: '{"message":"hi"}' });
  return { status: res.status, body: await res.text() };
};

test('one person stops at the limit, across chat and the AI tools', async () => {
  assert.equal((await post('/api/ai/rag/query', 'a')).status, 200);
  assert.equal((await post('/api/ai/vision/analyze', 'a')).status, 200);
  const blocked = await post('/api/chat', 'a');
  assert.equal(blocked.status, 429);
  assert.match(blocked.body, /AI_DAILY_LIMIT/);
});

test('tasks still work, and other people and admins are not affected', async () => {
  assert.equal((await post('/api/ai/tasks', 'a')).status, 200);
  assert.equal((await post('/api/ai/rag/query', 'b')).status, 200);
  for (let i = 0; i < 4; i++) assert.equal((await post('/api/ai/rag/query', 'boss', 'admin')).status, 200);
});
