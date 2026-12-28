// Which Python runs the AI service on this computer. Used by the API's "Start AI service" button,
// dev.mjs, scripts/live.mjs and scripts/doctor.mjs. No other imports: scripts load it on its own.
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

/**
 * The first virtual environment that can really run here, else "python" on PATH.
 * A .venv copied from another computer still has its python.exe, but that file only points at the
 * Python it was made with ("home" in pyvenv.cfg), so it can't start when that isn't installed here.
 * .venv-local is this computer's own one, next to such a copy (see README, "Python setup").
 */
export function findPython(dir) {
  for (const name of ['.venv', '.venv-local']) {
    const exe = path.join(dir, name, process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
    if (!existsSync(exe)) continue;
    const cfg = path.join(dir, name, 'pyvenv.cfg');
    const home = existsSync(cfg) && /^home\s*=\s*(.+?)\s*$/m.exec(readFileSync(cfg, 'utf8'))?.[1];
    if (!home || existsSync(home)) return exe;
  }
  return 'python';
}
