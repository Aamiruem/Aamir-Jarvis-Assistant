// Every tool is shown unless "Show all tools" is switched off in Settings: then only the everyday screens
// stay, without the extra tools, sidebar quick actions, Room Watch and page pictures. Remembered on this device.
import { useSyncExternalStore } from 'react';

const KEY = 'azarvis.allTools';
const CHANGED = 'azarvis:all-tools';
let memory = true; // when the browser blocks localStorage

export const showsAllTools = () => {
  try {
    return localStorage.getItem(KEY) !== 'off';
  } catch {
    return memory;
  }
};

export function setAllTools(on) {
  memory = on;
  try {
    localStorage.setItem(KEY, on ? 'on' : 'off');
  } catch {}
  window.dispatchEvent(new Event(CHANGED));
}

const subscribe = (fn) => {
  window.addEventListener(CHANGED, fn);
  window.addEventListener('storage', fn); // changed in another tab
  return () => {
    window.removeEventListener(CHANGED, fn);
    window.removeEventListener('storage', fn);
  };
};
export const useAllTools = () => useSyncExternalStore(subscribe, showsAllTools, () => true);
