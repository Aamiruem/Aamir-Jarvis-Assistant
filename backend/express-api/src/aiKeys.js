// Checks an AI key with its provider and saves it in .env. Used by "npm run set-key" and by the
// app's "Connect AI" form (localAi.js, owner's PC only). The AI service notices the change by itself.
import fs from 'node:fs';

export const GATEWAY = { url: 'https://api.cantrustai.xyz/v1', model: 'anthropic/claude-opus-5.5' };
const NAMES = { anthropic: 'Claude', openai: 'OpenAI', gemini: 'Google Gemini', gateway: 'The gateway' };
// Google's keys: the classic ones and the newer kind.
export const isGeminiKey = (key) => /^(AIza|AQ\.)/.test(key);

export const readEnv = (file) => (fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '');
export const envValue = (file, name) => (readEnv(file).match(new RegExp(`^${name}=[ \\t]*([^\\s#]+)`, 'm')) || [])[1];

function setEnv(file, values) {
  let text = readEnv(file);
  for (const [name, value] of Object.entries(values)) {
    const line = `${name}=${value}`;
    const re = new RegExp(`^${name}=.*$`, 'm');
    text = re.test(text) ? text.replace(re, () => line) : `${line}\n${text}`;
  }
  fs.writeFileSync(file, text);
}

class KeyError extends Error {}
const fail = (message) => { throw new KeyError(`${message} Nothing changed.`); };

async function ask(fetchFn, name, url, options) {
  try {
    return await fetchFn(url, { ...options, signal: AbortSignal.timeout(60_000), redirect: 'error' });
  } catch (err) {
    return fail(`Couldn't reach ${name} (${err.cause?.code || err.name}). Check the address and your internet connection.`);
  }
}

/**
 * provider: anthropic | openai | gemini | gateway. Returns { provider, name, models } or throws an Error whose
 * message can be shown as it is. The key itself is never returned or put in a message.
 */
export async function connectKey({ file, provider, key, url, model, fetchFn = fetch }) {
  key = String(key || '').trim();
  // Changing only the gateway's model: keep the saved key, but only ever send it to its own address.
  const savedUrl = envValue(file, 'AI_GATEWAY_BASE_URL') || GATEWAY.url;
  if (provider === 'gateway' && !key && envValue(file, 'AI_GATEWAY_API_KEY')) {
    if (String(url || savedUrl).trim().replace(/\/+$/, '') !== savedUrl.replace(/\/+$/, '')) fail('Paste the key for this new address.');
    key = envValue(file, 'AI_GATEWAY_API_KEY');
  }
  const name = (Object.hasOwn(NAMES, provider) && NAMES[provider]) || fail('Choose Claude, OpenAI, Gemini or an AI gateway.');
  // Printable characters only, so a pasted value can never add another line to .env.
  if (!/^[\x21-\x7e]{8,400}$/.test(key) || /\.\.\.|YOUR_API_KEY|#/i.test(key)) fail("That doesn't look like a real API key.");
  if (provider === 'anthropic' && !key.startsWith('sk-ant-')) fail('Claude keys start with "sk-ant-".');
  if (provider === 'openai' && (!key.startsWith('sk-') || key.startsWith('sk-ant-'))) fail('OpenAI keys start with "sk-".');

  if (provider === 'gemini' && !isGeminiKey(key)) fail('Gemini keys start with "AIza" or "AQ.".');

  let res;
  const values = {};
  if (provider === 'gateway') {
    url = String(url || savedUrl).trim().replace(/\/+$/, '');
    model = String(model || envValue(file, 'AI_GATEWAY_MODEL') || GATEWAY.model).trim();
    if (!/^https:\/\/[\w.-]+(:\d+)?(\/[\w./-]*)?$|^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?(\/[\w./-]*)?$/.test(url)) fail('The gateway address must start with https://.');
    if (!/^[\w./:@-]{1,120}$/.test(model)) fail("That model name isn't valid.");
    // One tiny real answer, because some gateways list their models without any key.
    res = await ask(fetchFn, name, `${url}/chat/completions`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, max_tokens: 64, messages: [{ role: 'user', content: 'Reply with OK.' }] }),
    });
    Object.assign(values, { AI_GATEWAY_API_KEY: key, AI_GATEWAY_BASE_URL: url, AI_GATEWAY_MODEL: model });
  } else if (provider === 'anthropic') {
    res = await ask(fetchFn, name, 'https://api.anthropic.com/v1/models?limit=100', { headers: { 'x-api-key': key, 'anthropic-version': '2023-06-01' } });
    values.ANTHROPIC_API_KEY = key;
  } else if (provider === 'gemini') {
    res = await ask(fetchFn, name, 'https://generativelanguage.googleapis.com/v1beta/openai/models', { headers: { Authorization: `Bearer ${key}` } });
    values.GEMINI_API_KEY = key;
  } else {
    res = await ask(fetchFn, name, 'https://api.openai.com/v1/models', { headers: { Authorization: `Bearer ${key}` } });
    values.OPENAI_API_KEY = key;
  }

  const body = await res.text();
  if (res.status === 401 || (provider === 'gemini' && /valid API key|API key not valid|invalid auth key/i.test(body))) fail(`${name} rejected this key (invalid, revoked, or copied incompletely).`);
  let data = {};
  try {
    data = JSON.parse(body);
  } catch { /* not JSON: handled below */ }
  if (!res.ok) fail(`${name} answered with an error (HTTP ${res.status}): ${String(data.error?.message || body).split(key).join('…').slice(0, 200)}.`);
  if (provider === 'gateway' && !data.choices?.length) fail(`${url} didn't answer like an OpenAI-compatible service. Check the address.`);
  setEnv(file, values);
  return { provider, name, models: Array.isArray(data.data) ? data.data.map((m) => m.id) : [], ...(provider === 'gateway' ? { url, model } : {}) };
}
