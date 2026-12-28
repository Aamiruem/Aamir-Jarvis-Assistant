import { useEffect, useState } from 'react';
import { requestRaw } from '../api.js';
import { Icon } from '../icons.jsx';
import { neuralAvailable, speakOnce, unlockAudio } from '../neuralVoice.js';
import { AUTO, chooseLanguage, LANGUAGES, languageInfo, readLanguageMode } from '../languages.js';
import { useLanguage } from '../useLanguage.js';
import { applyVoiceStyle, DEFAULT_EXTRAS, utteranceFor, readVoiceExtras, saveVoiceExtras, VOICE_STYLES } from '../voiceSettings.js';

// Account → Voice, top part: the neural "Azarvis" voice (clearer, and louder than 100%).
const SAMPLE = 'Good evening. All systems are online, and your reminders are ready. How can I help?';

function browserSay(text) {
  const synth = window.speechSynthesis;
  if (!synth) return;
  synth.cancel();
  synth.speak(utteranceFor(text, synth.getVoices()));
}

export default function JarvisVoiceSettings() {
  const [x, setX] = useState(readVoiceExtras);
  const [ready, setReady] = useState(null);
  const [voices, setVoices] = useState([]);
  const lang = useLanguage();

  useEffect(() => {
    neuralAvailable().then(setReady);
    requestRaw('/ai/tts/voices')
      .then((r) => (r?.ok ? r.json() : null))
      .then((d) => d && setVoices(d.voices))
      .catch(() => {});
  }, []);

  const set = (patch) => {
    saveVoiceExtras(patch);
    setX(readVoiceExtras());
  };
  const style = (s) => {
    applyVoiceStyle(s);
    setX(readVoiceExtras());
    unlockAudio();
    speakOnce(SAMPLE, browserSay);
  };
  // A new language: Azarvis listens for it from now on and says hello in it.
  // Auto: Azarvis listens for the language you last spoke or typed, and answers in it.
  const [mode, setMode] = useState(readLanguageMode);
  const pickLanguage = (code) => {
    chooseLanguage(code);
    setMode(readLanguageMode());
    unlockAudio();
    speakOnce(code === AUTO ? "Okay. I'll listen for whatever language you speak, and answer in it." : languageInfo(code).hello, browserSay);
  };
  const test = () => {
    unlockAudio();
    speakOnce(SAMPLE, browserSay);
  };
  const active = VOICE_STYLES.find((s) => s.extras.neuralVoice === x.neuralVoice && s.extras.neuralRate === x.neuralRate && s.extras.neuralPitch === x.neuralPitch);
  const neuralOn = ready && x.engine !== 'browser';

  return (
    <div className="voice-settings jarvis-voice">
      <div className="jv-head">
        <span className={`jv-dot ${neuralOn ? 'on' : ''}`} />
        <div className="grow">
          <strong>{neuralOn ? 'Neural Azarvis voice is on' : ready === false ? 'Using the browser voice' : 'Checking the neural voice…'}</strong>
          <p className="muted small">
            {neuralOn
              ? 'Studio-quality voice from Azarvis on this PC, boosted louder than 100% with a limiter so it never crackles.'
              : 'The neural voice needs Azarvis running on this PC (npm run dev) and internet. Until then the browser voice speaks, at full volume.'}
          </p>
        </div>
        <label className="check-row">
          <input type="checkbox" checked={x.engine !== 'browser'} onChange={(e) => set({ engine: e.target.checked ? 'auto' : 'browser' })} />
          Use neural voice
        </label>
      </div>

      <div className="jv-language">
        <label className="voice-pick">
          <strong>Language you speak</strong>
          <select value={mode === AUTO ? AUTO : lang} onChange={(e) => pickLanguage(e.target.value)}>
            <option value={AUTO}>Auto: follow the language I speak{mode === AUTO ? ` (now ${languageInfo(lang).name})` : ''}</option>
            {LANGUAGES.map((l) => (
              <option key={l.code} value={l.code}>{l.name.startsWith('English') ? l.name : `${l.name} · ${l.native}`}</option>
            ))}
          </select>
        </label>
        <p className="muted small">
          On Auto, Azarvis notices the language you speak or type and listens and answers in it from your
          next sentence, each in a native human voice: Hindi in a Hindi voice, Urdu in an Urdu voice, Tamil in
          a Tamil voice. Hinglish works too. Pick a language to keep Azarvis on it, or just say “speak in Hindi”;
          say “speak in my language” to go back to Auto. If Azarvis didn't catch a new language, type one
          sentence in it or say its name: the browser hears one language at a time.
        </p>
      </div>

      <div className="jv-styles" role="group" aria-label="Voice style">
        {VOICE_STYLES.map((s) => (
          <button key={s.id} type="button" className={`jv-style ${active?.id === s.id ? 'on' : ''}`} onClick={() => style(s)} aria-pressed={active?.id === s.id}>
            <strong>{s.label}</strong>
            <small>{s.note}</small>
          </button>
        ))}
      </div>

      {voices.length > 0 && (
        <label className="voice-pick">
          <strong>Neural voice</strong>
          <select value={x.neuralVoice} onChange={(e) => set({ neuralVoice: e.target.value })}>
            {voices.map((v) => <option key={v.id} value={v.id}>{v.label} · {v.style}</option>)}
          </select>
        </label>
      )}

      <div className="voice-sliders">
        <label className="voice-slider">
          <span className="voice-slider-head"><strong>Loudness</strong><span className="voice-slider-value">{Math.round(x.boost * 100)}%{x.boost > 2.5 ? ' · DJ max' : ''}</span></span>
          <input type="range" min="1" max="4" step="0.1" value={x.boost} onChange={(e) => set({ boost: Number(e.target.value) })} aria-label="Loudness" />
          <span className="voice-slider-ends muted small"><span>Normal</span><span>DJ max</span></span>
        </label>
        <label className="voice-slider">
          <span className="voice-slider-head"><strong>Speed</strong><span className="voice-slider-value">{x.neuralRate > 0 ? '+' : ''}{x.neuralRate}%</span></span>
          <input type="range" min="-40" max="50" step="2" value={x.neuralRate} onChange={(e) => set({ neuralRate: Number(e.target.value) })} aria-label="Neural voice speed" />
          <span className="voice-slider-ends muted small"><span>Slower</span><span>Faster</span></span>
        </label>
        <label className="voice-slider">
          <span className="voice-slider-head"><strong>Pitch</strong><span className="voice-slider-value">{x.neuralPitch > 0 ? '+' : ''}{x.neuralPitch} Hz</span></span>
          <input type="range" min="-25" max="25" step="1" value={x.neuralPitch} onChange={(e) => set({ neuralPitch: Number(e.target.value) })} aria-label="Neural voice pitch" />
          <span className="voice-slider-ends muted small"><span>Deeper</span><span>Higher</span></span>
        </label>
      </div>

      <div className="row wrap">
        <label className="check-row"><input type="checkbox" checked={x.clarity} onChange={(e) => set({ clarity: e.target.checked })} /> Clear speech (boosts the words)</label>
        <label className="check-row"><input type="checkbox" checked={x.depth} onChange={(e) => set({ depth: e.target.checked })} /> Deep tone (Jarvis weight)</label>
      </div>
      <div className="row wrap">
        <button type="button" className="btn primary sm" onClick={test}><Icon name="volume" size="1em" /> Test Azarvis voice</button>
        <button type="button" className="btn sm" onClick={() => { saveVoiceExtras(DEFAULT_EXTRAS); setX(readVoiceExtras()); }}><Icon name="refresh" size="1em" /> Reset</button>
        <span className="muted small">Also turn up the volume on the device itself.</span>
      </div>
    </div>
  );
}
