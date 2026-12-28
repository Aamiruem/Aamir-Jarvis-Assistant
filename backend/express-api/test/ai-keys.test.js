// "Connect AI" (app form and npm run set-key): a key is checked first, and only a working one reaches .env.
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { connectKey } from '../src/aiKeys.js';
import { findPython } from '../src/python.js';

const tmp = () => mkdtempSync(path.join(os.tmpdir(), 'azarvis-'));
const answer = (status, body) => async (url, options) => { answer.calls.push({ url, options }); return new Response(JSON.stringify(body), { status }); };
answer.calls = [];

test('a working gateway key is saved with its address and model; other lines stay', async () => {
  const file = path.join(tmp(), '.env');
  writeFileSync(file, 'PORT=4000\r\nAI_GATEWAY_MODEL=old\r\n');
  const fetchFn = answer(200, { choices: [{ message: { content: 'OK' } }] });
  await connectKey({ file, provider: 'gateway', key: 'gw-$&secret', url: 'https://gw.example/v1/', model: 'a/b-1.5', fetchFn });
  const env = readFileSync(file, 'utf8');
  assert.match(env, /^AI_GATEWAY_API_KEY=gw-\$&secret$/m);
  assert.match(env, /^AI_GATEWAY_BASE_URL=https:\/\/gw\.example\/v1$/m);
  assert.match(env, /^AI_GATEWAY_MODEL=a\/b-1\.5\r?$/m);
  assert.match(env, /^PORT=4000\r?$/m);
  assert.equal(answer.calls.at(-1).url, 'https://gw.example/v1/chat/completions');
});

test('the gateway model can change without the key, but the saved key never goes to another address', async () => {
  const file = path.join(tmp(), '.env');
  writeFileSync(file, 'AI_GATEWAY_API_KEY=gw-secret-key\nAI_GATEWAY_BASE_URL=https://gw.example/v1\nAI_GATEWAY_MODEL=big\n');
  const fetchFn = answer(200, { choices: [{ message: { content: 'OK' } }] });
  await connectKey({ file, provider: 'gateway', key: '', url: 'https://gw.example/v1/', model: 'small', fetchFn });
  assert.match(readFileSync(file, 'utf8'), /^AI_GATEWAY_API_KEY=gw-secret-key\nAI_GATEWAY_BASE_URL=https:\/\/gw\.example\/v1\nAI_GATEWAY_MODEL=small$/m);
  const before = answer.calls.length;
  await assert.rejects(connectKey({ file, provider: 'gateway', key: '', url: 'https://evil.example/v1', model: 'small', fetchFn }), /Paste the key/);
  assert.equal(answer.calls.length, before);
});

test('rejected, malformed or unsafe input changes nothing and never repeats the key', async () => {
  const file = path.join(tmp(), '.env');
  writeFileSync(file, 'A=1\n');
  const good = { file, provider: 'gateway', key: 'gw-secret-key', url: 'https://gw.example/v1', model: 'm', fetchFn: answer(200, { choices: [{}] }) };
  const cases = [
    [{ fetchFn: answer(401, {}) }, /rejected/],
    [{ fetchFn: answer(500, { error: { message: 'bad gw-secret-key' } }) }, /HTTP 500/],
    [{ fetchFn: answer(200, { hello: 1 }) }, /OpenAI-compatible/],
    [{ key: 'gw-secret\nJWT_SECRET=x' }, /real API key/],
    [{ key: 'YOUR_API_KEY' }, /real API key/],
    [{ url: 'http://evil.example/v1' }, /https/],
    [{ url: 'https://a.example/v1\nX=1' }, /https/],
    [{ model: 'm\nX=1' }, /model name/],
    [{ provider: 'anthropic' }, /sk-ant-/],
    [{ provider: 'constructor' }, /Choose|Nothing changed/],
  ];
  for (const [change, expected] of cases) {
    await assert.rejects(connectKey({ ...good, ...change }), (e) => expected.test(e.message) && !e.message.includes('gw-secret-key'));
  }
  assert.equal(readFileSync(file, 'utf8'), 'A=1\n');
});

test('a Gemini key is checked with Google and saved; a refused one is not', async () => {
  const file = path.join(tmp(), '.env');
  writeFileSync(file, 'PORT=4000\n');
  const google = { file, provider: 'gemini', key: 'AQ.secret-key-1' };
  await assert.rejects(connectKey({ ...google, key: 'sk-wrong-kind-1' }), /AIza/);
  for (const message of ['Invalid Auth key.', 'Please pass a valid API key.']) {
    await assert.rejects(connectKey({ ...google, fetchFn: answer(400, [{ error: { message } }]) }), /rejected this key/);
  }
  assert.equal(readFileSync(file, 'utf8'), 'PORT=4000\n');
  const saved = await connectKey({ ...google, fetchFn: answer(200, { data: [{ id: 'gemini' }] }) });
  assert.equal(saved.name, 'Google Gemini');
  assert.match(readFileSync(file, 'utf8'), /^GEMINI_API_KEY=AQ\.secret-key-1$/m);
  const call = answer.calls.at(-1);
  assert.equal(new URL(call.url).hostname, 'generativelanguage.googleapis.com');
  assert.ok(!call.url.includes('secret'));
});

test('a virtual environment copied from another computer is skipped', () => {
  const dir = tmp();
  const exe = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python';
  const make = (name, home) => {
    mkdirSync(path.dirname(path.join(dir, name, exe)), { recursive: true });
    writeFileSync(path.join(dir, name, exe), '');
    writeFileSync(path.join(dir, name, 'pyvenv.cfg'), `home = ${home}\r\nversion = 3.14\r\n`);
  };
  assert.equal(findPython(dir), 'python');
  make('.venv', path.join(dir, 'not-here'));
  assert.equal(findPython(dir), 'python');
  make('.venv-local', dir);
  assert.equal(findPython(dir), path.join(dir, '.venv-local', exe));
  make('.venv', dir);
  assert.equal(findPython(dir), path.join(dir, '.venv', exe));
});
