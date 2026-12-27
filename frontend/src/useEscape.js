import { useEffect, useRef } from 'react';

/** Escape closes a dialog, wherever the focus is (a button that gets disabled drops the focus). */
export function useEscape(onClose) {
  const latest = useRef(onClose);
  latest.current = onClose;
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && latest.current();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
}
