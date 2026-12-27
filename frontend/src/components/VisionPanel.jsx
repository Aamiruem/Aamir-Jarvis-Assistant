import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { askAzarvis } from '../artActions.js';
import { Icon } from '../icons.jsx';
import { PageHeader, toast } from '../ui.jsx';
import MarkdownView from './MarkdownView.jsx';
import './Workspace.css';

// What to do with a picture (backend app/cv/vision.py MODES).
const MODES = [
  ['describe', 'Describe', "Optional question, e.g. 'What objects are on the desk?'"],
  ['text', 'Read text', "Optional, e.g. 'Only the phone numbers'"],
  ['document', 'Bill or form', "Optional, e.g. 'I only need the total and the due date'"],
  ['translate', 'Translate', 'Into which language? e.g. Hindi'],
  ['objects', 'List objects', "Optional, e.g. 'Only the electronics'"],
  ['explain', 'Explain', "Optional, e.g. 'Why does this error happen?'"],
];
const TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];

const toBlob = (video) => {
  const canvas = document.createElement('canvas');
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext('2d').drawImage(video, 0, 0);
  return new Promise((resolve) => canvas.toBlob((blob) => resolve({ blob, width: canvas.width, height: canvas.height }), 'image/jpeg', 0.92));
};

export default function VisionPanel() {
  const videoRef = useRef(null);
  const streamRef = useRef(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [picture, setPicture] = useState(null); // { blob, url, width, height }
  const [mode, setMode] = useState('describe');
  const [question, setQuestion] = useState('');
  const [result, setResult] = useState(null); // the answer, with the mode it was made in
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState('');
  const latest = useRef(0); // only the newest request may show its answer

  useEffect(() => () => streamRef.current?.getTracks().forEach((t) => t.stop()), []);
  useEffect(() => () => { if (picture) URL.revokeObjectURL(picture.url); }, [picture]);

  const analyze = useCallback(async (pic, how, asked) => {
    const id = (latest.current += 1);
    setBusy(true);
    setResult(null);
    setError('');
    try {
      const answer = await api.analyzeImage(pic.blob, asked, { mode: how });
      if (id === latest.current) setResult({ ...answer, mode: how });
    } catch (e) {
      if (id === latest.current) setError(e.message);
    } finally {
      if (id === latest.current) setBusy(false);
    }
  }, []);
  const use = (blob, width, height) => {
    const pic = { blob, width, height, url: URL.createObjectURL(blob) };
    setPicture(pic);
    analyze(pic, mode, question);
  };
  const useFile = (file) => {
    if (!file) return;
    if (!TYPES.includes(file.type)) return setError('Use a PNG, JPEG, WebP or GIF picture.');
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => { URL.revokeObjectURL(url); use(file, img.naturalWidth, img.naturalHeight); };
    img.onerror = () => { URL.revokeObjectURL(url); setError("That picture couldn't be opened."); };
    img.src = url;
  };
  // Ctrl+V anywhere on this screen: a copied picture or screenshot.
  const useFileRef = useRef(useFile);
  useFileRef.current = useFile;
  useEffect(() => {
    const onPaste = (e) => {
      const file = [...(e.clipboardData?.files || [])].find((f) => f.type.startsWith('image/'));
      if (!file) return;
      e.preventDefault();
      useFileRef.current(file);
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, []);

  const startCamera = async () => {
    setError('');
    try {
      streamRef.current = await navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 } });
      videoRef.current.srcObject = streamRef.current;
      setCameraOn(true);
    } catch (e) {
      setError(`Camera unavailable: ${e.message}`);
    }
  };
  const stopCamera = () => {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    setCameraOn(false);
  };
  const capture = async () => {
    const { blob, width, height } = await toBlob(videoRef.current);
    use(blob, width, height);
  };
  /** One frame of a window or screen the user picks; sharing stops right after. */
  const captureScreen = async () => {
    setError('');
    let stream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true });
      const video = Object.assign(document.createElement('video'), { srcObject: stream, muted: true });
      await video.play();
      await new Promise((r) => setTimeout(r, 300)); // the first frame can be blank
      const { blob, width, height } = await toBlob(video);
      use(blob, width, height);
    } catch (e) {
      if (e.name !== 'NotAllowedError') setError(`The screen couldn't be captured: ${e.message}`);
    } finally {
      stream?.getTracks().forEach((t) => t.stop());
    }
  };

  const text = result?.description || '';
  const copy = () => navigator.clipboard.writeText(text).then(() => toast('Copied'), () => toast("Couldn't copy", 'error'));
  const save = async () => {
    const name = MODES.find(([id]) => id === result.mode)[1];
    try {
      await api.addTextDocument(`${name}: picture from ${new Date().toLocaleString()}`, text);
      toast('Saved to Files');
    } catch (e) {
      setError(e.message);
    }
  };

  return (
    <div
      className={`panel ${dragging ? 'ws-drop' : ''}`}
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
      onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget) && setDragging(false)}
      onDrop={(e) => { e.preventDefault(); setDragging(false); useFile(e.dataTransfer.files?.[0]); }}
    >
      <PageHeader icon="eye" hue={290} title="Vision" subtitle="Give Azarvis a picture: it reads the text, pulls the details out of a bill, translates, or answers your question. Faces are only counted, on your own PC." />

      <div className="segmented" role="group" aria-label="What to do with the picture" style={{ flexWrap: 'wrap' }}>
        {MODES.map(([id, name]) => <button key={id} type="button" aria-pressed={mode === id} className={mode === id ? 'active' : ''} onClick={() => setMode(id)}>{name}</button>)}
      </div>
      <input
        className="full-input"
        placeholder={MODES.find(([id]) => id === mode)[2]}
        aria-label="Question about the picture"
        value={question}
        maxLength={1000}
        onChange={(e) => setQuestion(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && picture && !busy && analyze(picture, mode, question)}
      />

      <div className="row wrap">
        <label className="btn primary">
          <Icon name="upload" size="1em" /> Choose a picture
          <input type="file" accept={TYPES.join(',')} hidden onChange={(e) => { useFile(e.target.files?.[0]); e.target.value = ''; }} />
        </label>
        {cameraOn ? (
          <>
            <button type="button" className="btn primary" onClick={capture} disabled={busy}><Icon name="camera" size="1em" /> Take the photo</button>
            <button type="button" className="btn" onClick={stopCamera}>Stop camera</button>
          </>
        ) : (
          <button type="button" className="btn" onClick={startCamera}><Icon name="camera" size="1em" /> Start camera</button>
        )}
        {navigator.mediaDevices?.getDisplayMedia && <button type="button" className="btn" onClick={captureScreen} disabled={busy}><Icon name="monitor" size="1em" /> Capture a window</button>}
        {picture && <button type="button" className="btn" onClick={() => analyze(picture, mode, question)} disabled={busy}><Icon name="refresh" size="1em" /> Run on the same picture</button>}
        <span className="muted small">You can also drop a picture here or paste one with Ctrl+V.</span>
      </div>

      <div className="ws-vision">
        <video ref={videoRef} autoPlay playsInline muted style={{ display: cameraOn ? undefined : 'none' }} />
        {picture && (
          <div className="preview">
            <img src={picture.url} alt="The one being analyzed" />
            {result?.faces.map((f, i) => (
              <div
                key={i}
                className="face-box"
                style={{
                  left: `${(f.x / picture.width) * 100}%`,
                  top: `${(f.y / picture.height) * 100}%`,
                  width: `${(f.w / picture.width) * 100}%`,
                  height: `${(f.h / picture.height) * 100}%`,
                }}
              />
            ))}
          </div>
        )}
        <div aria-live="polite">
          {busy && <p className="muted">Looking at the picture…</p>}
          {error && <div className="error" role="alert">{error}</div>}
          {result && (
            <section className="ws-card">
              {text && (
                <>
                  <header>
                    <h3 className="grow">{MODES.find(([id]) => id === result.mode)[1]}</h3>
                    <button type="button" className="btn sm" onClick={copy}><Icon name="copy" size="1em" /> Copy</button>
                    <button type="button" className="btn sm" onClick={save}><Icon name="folder" size="1em" /> Save to Files</button>
                    <button type="button" className="btn sm" onClick={() => askAzarvis(`About this text from a picture:\n\n${text}\n\n`, false)}><Icon name="chat" size="1em" /> Ask in chat</button>
                  </header>
                  {result.mode === 'text' ? <p className="ws-passage">{text}</p> : <div className="ws-result"><MarkdownView source={text} /></div>}
                </>
              )}
              {result.ai_error && <div className="error" role="alert">{result.ai_error}</div>}
              <p className="muted small" style={{ margin: '10px 0 0' }}>{result.stats.width}×{result.stats.height} pixels · {result.faces.length} {result.faces.length === 1 ? 'face' : 'faces'} found</p>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
