/* A.L.I — Aloft Interface · shared keyboard shortcuts (ali-keys.js v1)
 *
 * Combos are written Mac-style and mapped per platform:
 *   "mod+k"        ⌘K on Mac, Ctrl K on Windows/Linux
 *   "mod+enter"    ⌘↵ / Ctrl Enter
 *   "mod+shift+z"  ⇧⌘Z / Ctrl Y (Ctrl Shift Z also works)
 *   "mod+backspace" ⌘⌫ / Ctrl Delete
 *   "g t"          sequence: G then T (within 1.2 s)
 *   "c", "?", "/", ".", "esc", "up", "down", "space", "shift+c"
 *
 * Rules (house style, approved 2026-10-30):
 *   - Single-key shortcuts never fire while typing; mod combos and Esc always do
 *     (opt out per binding with { inInput: false }).
 *   - Single keys can be switched off by the user (WCAG 2.1.4): ALI.keys.setSingleKeys(false).
 *   - Never bind browser-reserved combos: mod+n/t/w/l/r/d, mod+1–9, mod+shift+c/i/j.
 *   - Hints display as Mac unless the platform is clearly Windows/Linux.
 *
 * API:
 *   ALI.keys.bind(combo | [combos], handler, { desc, group, inInput, when, hidden })
 *   ALI.keys.unbind(combo)
 *   ALI.keys.format(combo)            -> "⌘K" | "Ctrl K"
 *   ALI.keys.hydrate(root)            -> fills <kbd data-ali-kbd="mod+k"> and [data-ali-shortcut] titles
 *   ALI.keys.pushLayer(closeFn)       -> returns pop(); Esc closes the top layer first
 *   ALI.keys.showHelp() / hideHelp()  -> the "?" sheet (auto-bound)
 *   ALI.keys.isMac, ALI.keys.singleKeysEnabled(), ALI.keys.setSingleKeys(bool)
 */
(function () {
  'use strict';
  const W = window;
  W.ALI = W.ALI || {};
  if (W.ALI.keys) return;

  const plat = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '';
  const isMac = !/win|linux|cros|android|x11/i.test(plat) || /mac|iphone|ipad/i.test(plat);
  const LS_KEY = 'ali.singleKeys';
  const RESERVED = new Set(['mod+n', 'mod+t', 'mod+w', 'mod+l', 'mod+r', 'mod+d', 'mod+shift+c', 'mod+shift+i', 'mod+shift+j'].concat([1,2,3,4,5,6,7,8,9].map(n => 'mod+' + n)));

  const MAC = { mod: '⌘', shift: '⇧', alt: '⌥', ctrl: '⌃', enter: '↵', backspace: '⌫', esc: 'Esc', up: '↑', down: '↓', left: '←', right: '→', space: 'Space', tab: '⇥' };
  const WIN = { mod: 'Ctrl', shift: 'Shift', alt: 'Alt', ctrl: 'Ctrl', enter: 'Enter', backspace: 'Delete', esc: 'Esc', up: '↑', down: '↓', left: '←', right: '→', space: 'Space', tab: 'Tab' };
  const KEYNAME = { escape: 'esc', arrowup: 'up', arrowdown: 'down', arrowleft: 'left', arrowright: 'right', ' ': 'space', spacebar: 'space', delete: 'delete', backspace: 'backspace', enter: 'enter', tab: 'tab' };

  const bindings = new Map();   // normalised combo -> [{handler, opts}]
  const layers = [];
  let pending = null, pendingTimer = 0;

  function norm(combo) {
    return String(combo).trim().toLowerCase().split(' ').map(step => {
      const parts = step.split('+');
      const key = parts.pop();
      const mods = ['mod', 'ctrl', 'alt', 'shift'].filter(m => parts.includes(m));
      return mods.concat(key === 'escape' ? 'esc' : key).join('+');
    }).join(' ');
  }

  function format(combo) {
    const T = isMac ? MAC : WIN;
    return norm(combo).split(' ').map(step => {
      const parts = step.split('+');
      let key = parts.pop();
      // Windows equivalents
      if (!isMac && step === 'mod+shift+z') return 'Ctrl Y';
      const label = T[key] || (key.length === 1 ? key.toUpperCase() : key[0].toUpperCase() + key.slice(1));
      const mods = parts.map(m => T[m]);
      if (isMac) {
        const order = ['⌃', '⌥', '⇧', '⌘'];
        mods.sort((a, b) => order.indexOf(a) - order.indexOf(b));
        return mods.join('') + label;
      }
      return mods.concat(label).join(' ');
    }).join(isMac ? ' then ' : ' then ');
  }

  function eventStep(e) {
    let key = (e.key || '').toLowerCase();
    key = KEYNAME[key] || key;
    const mods = [];
    const modDown = isMac ? e.metaKey : e.ctrlKey;
    if (modDown) mods.push('mod');
    if (isMac && e.ctrlKey) mods.push('ctrl');
    if (e.altKey) mods.push('alt');
    // Shift is meaningful for letters/named keys, but not for symbols like "?" that need it
    if (e.shiftKey && (key.length > 1 || /[a-z0-9]/.test(key))) mods.push('shift');
    // Windows: Ctrl Delete is the delete shortcut; Ctrl Y is redo
    if (!isMac && key === 'delete' && modDown) key = 'backspace';
    let step = mods.concat(key).join('+');
    if (!isMac && step === 'mod+y') step = 'mod+shift+z';
    return step;
  }

  function typing(t) {
    if (!t || !t.closest) return false;
    if (t.isContentEditable) return true;
    const el = t.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
    if (!el) return false;
    if (el.tagName === 'INPUT') {
      const type = (el.type || 'text').toLowerCase();
      return !['checkbox', 'radio', 'button', 'submit', 'range', 'color', 'reset'].includes(type);
    }
    return true;
  }

  function singleKeysEnabled() { try { return localStorage.getItem(LS_KEY) !== 'off'; } catch (_) { return true; } }
  function setSingleKeys(on) { try { localStorage.setItem(LS_KEY, on ? 'on' : 'off'); } catch (_) {} }

  function isSingle(step) { return !/(^|\+)(mod|ctrl|alt)\+/.test(step + '+') && step !== 'esc'; }

  function bind(combos, handler, opts) {
    opts = opts || {};
    [].concat(combos).forEach(c => {
      const k = norm(c);
      if (RESERVED.has(k)) { console.warn('[ali-keys] refusing browser-reserved shortcut', c); return; }
      if (!bindings.has(k)) bindings.set(k, []);
      bindings.get(k).push({ handler, opts, combo: c });
    });
  }
  function unbind(combo) { bindings.delete(norm(combo)); }

  function run(seq, e, inInput) {
    const list = bindings.get(seq);
    if (!list) return false;
    for (let i = list.length - 1; i >= 0; i--) {
      const { handler, opts } = list[i];
      const single = seq.split(' ').every(isSingle);
      if (single && !singleKeysEnabled()) continue;
      if (inInput && (single || opts.inInput === false)) continue;
      if (opts.when && !opts.when(e)) continue;
      if (handler(e) !== false) { e.preventDefault(); e.stopPropagation(); return true; }
    }
    return false;
  }

  document.addEventListener('keydown', e => {
    if (e.isComposing || e.repeat && !/^(up|down|left|right)$/.test(eventStep(e))) return;
    if (['shift', 'control', 'alt', 'meta'].includes((e.key || '').toLowerCase())) return;
    const step = eventStep(e);
    const inInput = typing(e.target);

    if (step === 'esc') {
      if (helpEl && helpEl.isConnected && !helpEl.hidden) { hideHelp(); e.preventDefault(); return; }
      if (run('esc', e, false)) return;
      const top = layers.pop();
      if (top) { e.preventDefault(); top(); return; }
      if (inInput && e.target.blur) e.target.blur();
      return;
    }
    if (pending) {
      const seq = pending + ' ' + step;
      pending = null; clearTimeout(pendingTimer);
      if (run(seq, e, inInput)) return;
    }
    // Start a sequence if any binding begins with this step
    if (!inInput && singleKeysEnabled() && [...bindings.keys()].some(k => k.startsWith(step + ' '))) {
      pending = step; pendingTimer = setTimeout(() => { pending = null; }, 1200);
      e.preventDefault();
      return;
    }
    run(step, e, inInput);
  }, true);

  function pushLayer(closeFn) {
    layers.push(closeFn);
    return function pop() { const i = layers.lastIndexOf(closeFn); if (i >= 0) layers.splice(i, 1); };
  }

  function hydrate(root) {
    (root || document).querySelectorAll('[data-ali-kbd]').forEach(el => { el.textContent = format(el.getAttribute('data-ali-kbd')); });
    (root || document).querySelectorAll('[data-ali-shortcut]').forEach(el => {
      const f = format(el.getAttribute('data-ali-shortcut'));
      const base = (el.getAttribute('title') || el.getAttribute('aria-label') || '').replace(/ \([^)]*\)$/, '');
      if (base) el.setAttribute('title', base + ' (' + f + ')');
      el.setAttribute('aria-keyshortcuts', ariaCombo(el.getAttribute('data-ali-shortcut')));
    });
  }
  function ariaCombo(c) {
    return norm(c).split(' ').map(s => s.split('+').map(p => ({ mod: isMac ? 'Meta' : 'Control', shift: 'Shift', alt: 'Alt', ctrl: 'Control', enter: 'Enter', esc: 'Escape', backspace: isMac ? 'Backspace' : 'Delete', space: 'Space' }[p] || p.toUpperCase())).join('+')).join(' ');
  }

  /* ---------- "?" help sheet (uses the app's own --ali-* tokens when present) ---------- */
  let helpEl = null;
  function showHelp() {
    if (!helpEl) {
      helpEl = document.createElement('div');
      helpEl.className = 'ali-keys-help';
      helpEl.setAttribute('role', 'dialog');
      helpEl.setAttribute('aria-modal', 'true');
      helpEl.setAttribute('aria-label', 'Keyboard shortcuts');
      const st = document.createElement('style');
      st.textContent = `
.ali-keys-help{position:fixed;inset:0;z-index:2147483000;display:grid;place-items:center;background:oklch(0% 0 0 / .45);padding:16px}
.ali-keys-help[hidden]{display:none}
.ali-keys-help .akh{width:min(720px,100%);max-height:min(80vh,760px);overflow:auto;border-radius:var(--ali-radius-l,16px);
  background:var(--ali-surface,var(--ali-raised,Canvas));color:var(--ali-text,var(--ali-ink,CanvasText));
  box-shadow:0 24px 64px -16px oklch(0% 0 0/.45);padding:24px;font:400 14px/1.5 var(--ali-font-ui,system-ui,sans-serif)}
.ali-keys-help h2{margin:0 0 4px;font-size:18px}
.ali-keys-help p.sub{margin:0 0 16px;opacity:.7}
.ali-keys-help h3{margin:16px 0 6px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;opacity:.65}
.ali-keys-help dl{display:grid;grid-template-columns:1fr auto;gap:6px 16px;margin:0}
.ali-keys-help dd{margin:0;text-align:right;white-space:nowrap}
.ali-keys-help kbd{font:500 12px/1 var(--ali-font-mono,ui-monospace,monospace);padding:4px 7px;border-radius:6px;
  background:var(--ali-sunken,oklch(50% 0 0/.12));border:1px solid oklch(50% 0 0/.2)}
.ali-keys-help .row{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:20px;padding-top:16px;border-top:1px solid oklch(50% 0 0/.2)}
.ali-keys-help button{min-height:32px;padding:0 12px;border-radius:8px;border:1px solid oklch(50% 0 0/.3);background:transparent;color:inherit;font:inherit;cursor:pointer}
.ali-keys-help button:focus-visible{outline:2px solid var(--ali-accent,Highlight);outline-offset:2px}`;
      document.head.appendChild(st);
      helpEl.addEventListener('click', e => { if (e.target === helpEl) hideHelp(); });
      document.body.appendChild(helpEl);
    }
    const groups = {};
    bindings.forEach(list => list.forEach(({ opts, combo }) => {
      if (opts.hidden || !opts.desc) return;
      const g = opts.group || 'General';
      (groups[g] = groups[g] || new Map());
      const prev = groups[g].get(opts.desc);
      groups[g].set(opts.desc, prev ? prev + ' or ' + format(combo) : format(combo));
    }));
    const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const on = singleKeysEnabled();
    helpEl.innerHTML = `<div class="akh"><h2>Keyboard shortcuts</h2><p class="sub">Shown for ${isMac ? 'Mac' : 'Windows'}.${isMac ? ' On Windows, use Ctrl for ⌘.' : ''}</p>` +
      Object.keys(groups).map(g => `<h3>${esc(g)}</h3><dl>` +
        [...groups[g]].map(([d, k]) => `<dt>${esc(d)}</dt><dd>${k.split(' or ').map(x => `<kbd>${esc(x)}</kbd>`).join(' or ')}</dd>`).join('') + '</dl>').join('') +
      `<div class="row"><span>Single-key shortcuts are ${on ? 'on' : 'off'}</span><button type="button" data-akh-toggle>${on ? 'Turn off' : 'Turn on'}</button></div></div>`;
    helpEl.querySelector('[data-akh-toggle]').onclick = () => { setSingleKeys(!singleKeysEnabled()); showHelp(); };
    helpEl.hidden = false;
    helpEl.querySelector('button').focus({ preventScroll: true });
  }
  function hideHelp() { if (helpEl) helpEl.hidden = true; }

  bind('?', () => { showHelp(); }, { desc: 'Show all shortcuts', group: 'General' });

  W.ALI.keys = { bind, unbind, format, hydrate, pushLayer, showHelp, hideHelp, isMac, singleKeysEnabled, setSingleKeys, version: 1 };
  if (document.readyState !== 'loading') hydrate(); else document.addEventListener('DOMContentLoaded', () => hydrate());
})();
