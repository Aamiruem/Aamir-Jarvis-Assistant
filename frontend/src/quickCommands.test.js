import { describe, expect, it } from 'vitest';
import { quickCommand, quickCommands } from './quickCommands.js';

const sys = (text) => quickCommand(text)?.system;

describe('quickCommand', () => {
  it('answers to both names', () => {
    expect(quickCommand('Hey Azarvis, open YouTube please').url).toBe('https://www.youtube.com');
    expect(quickCommand('ok jarvis open youtube').url).toBe('https://www.youtube.com');
    expect(sys('Azarvis volume up')).toEqual({ action: 'volume_up' });
  });

  it('understands Hinglish', () => {
    expect(quickCommand('youtube kholo').url).toBe('https://www.youtube.com');
    expect(sys('Azarvis zara notepad khol do')).toEqual({ action: 'open_app', target: 'notepad' });
    expect(sys('volume badhao')).toEqual({ action: 'volume_up' });
    expect(sys('awaaz kam karo')).toEqual({ action: 'volume_down' });
    expect(sys('calculator band karo')).toEqual({ action: 'close_app', target: 'calculator' });
    expect(quickCommand('arijit singh ke gaane chalao').url).toContain('arijit%20singh%20ke%20gaane');
    expect(quickCommand('youtube par lofi music chala do').url).toContain('youtube.com/results?search_query=lofi%20music');
    expect(quickCommand('kal 7 baje alarm laga do')).toBeNull();
  });

  it("opens Azarvis's own screens", () => {
    expect(quickCommand('open my tasks')).toEqual({ tab: 'tasks', say: 'Opening Tasks.' });
    expect(quickCommand('go to the command center').tab).toBe('command');
    expect(quickCommand('take me to robot lab').tab).toBe('robot');
    expect(quickCommand('show my tasks')).toBeNull(); // read out in the chat instead
  });

  it('leaves everything else to the AI', () => {
    for (const t of ['shut down the computer', 'what is machine learning', 'open the door', 'remind me to call mom at 5']) expect(quickCommand(t)).toBeNull();
  });
});

describe('quickCommands', () => {
  it('does several in order', () => {
    const got = quickCommands('Hey Azarvis, open youtube, turn the volume up and open notepad');
    expect(got.map((c) => c.system?.action ?? c.url)).toEqual(['https://www.youtube.com', 'volume_up', 'open_app']);
  });

  it('keeps one command whole', () => {
    expect(quickCommands('play rock and roll on youtube')).toHaveLength(1);
    expect(quickCommands('open youtube and search campus videos')[0].url).toContain('search_query=campus%20videos');
  });

  it('gives the AI the whole sentence when it is needed', () => {
    expect(quickCommands('open youtube and remind me to call mom at 5')).toBeNull();
    expect(quickCommands('play some music and write an email to Priya')).toBeNull();
  });
});
