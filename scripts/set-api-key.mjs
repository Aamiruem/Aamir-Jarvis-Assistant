// Saves your AI key into .env after checking it with the provider.
//   npm run set-key                 (then paste the key when asked; it isn't shown on screen)
//   npm run set-key -- --gateway    (an OpenAI-compatible AI gateway; optional: --url … --model …)
// Claude (preferred): https://console.anthropic.com/settings/keys, starts with "sk-ant-" → ANTHROPIC_API_KEY.
// OpenAI: https://platform.openai.com/api-keys, starts with "sk-" → OPENAI_API_KEY.
// Google Gemini: https://aistudio.google.com/apikey, starts with "AIza" or "AQ." → GEMINI_API_KEY.
// Gateway → AI_GATEWAY_API_KEY, AI_GATEWAY_BASE_URL, AI_GATEWAY_MODEL.
// Azarvis uses the first one that works, in the order Claude, gateway, Gemini, OpenAI (AI_PROVIDER=auto).
// The AI service picks up the new key automatically; no restart needed. The app has the same thing
// under Settings → AI connection.
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import { connectKey, envValue, GATEWAY, isGeminiKey } from '../backend/express-api/src/aiKeys.js';

const file = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '.env');

function askHidden(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: true });
  let prompted = false;
  rl._writeToOutput = (s) => {
    if (!prompted) {
      process.stdout.write(s);
      prompted = true;
    } else if (s.includes('\n')) process.stdout.write('\n');
    else process.stdout.write('*');
  };
  return new Promise((resolve) => rl.question(question, (answer) => { rl.close(); resolve(answer.trim()); }));
}

const args = process.argv.slice(2);
const option = (flag) => (args.includes(flag) ? args[args.indexOf(flag) + 1] : '');
try {
  let request;
  if (args.includes('--gateway')) {
    const url = option('--url') || envValue(file, 'AI_GATEWAY_BASE_URL') || GATEWAY.url;
    const model = option('--model') || envValue(file, 'AI_GATEWAY_MODEL') || GATEWAY.model;
    console.log(`Gateway: ${url}\nModel:   ${model}\nYour chats, and any documents or pictures you ask about, will be sent to this service.`);
    request = { provider: 'gateway', url, model, key: await askHidden('Paste the gateway API key: ') };
  } else {
    const given = args.find((a) => !a.startsWith('--'));
    const key = given || (await askHidden('Paste your Claude (sk-ant-…), Gemini (AIza… or AQ.…) or OpenAI (sk-…) API key: '));
    request = { provider: key.startsWith('sk-ant-') ? 'anthropic' : args.includes('--gemini') || isGeminiKey(key) ? 'gemini' : 'openai', key };
  }
  const saved = await connectKey({ file, ...request });
  console.log(`✓ The key works and is saved in ${file}. No restart needed: try talking to Azarvis now.`);
  const model = envValue(file, 'CLAUDE_MODEL');
  if (saved.provider === 'anthropic' && model && saved.models.length && !saved.models.includes(model)) {
    console.log(`! Your account doesn't list the model in CLAUDE_MODEL (${model}). Available: ${saved.models.slice(0, 6).join(', ')}`);
  }
  if (saved.provider !== 'anthropic') console.log('  Azarvis uses it whenever the AI before it isn't available (order: Claude, gateway, Gemini, OpenAI). To always use it, set AI_PROVIDER in .env.');
  process.exitCode = 0;
} catch (e) {
  console.log(e.message);
  process.exitCode = 1;
}
