#!/usr/bin/env python3
"""Write-enabled static server for the Venture Time Tracker."""
import hashlib, json, os, random, re, string, subprocess, sys, tempfile, threading, time
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT   = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else '.')
PORT   = int(sys.argv[2]) if len(sys.argv) > 2 else 8890
DATA   = os.path.join(ROOT, 'time-data.json')
TIMERS = os.path.join(ROOT, 'timers.json')
# Optional school calendar (closure days for work patterns). Absent means no exclusions.
SCHOOL = os.path.join(ROOT, 'school-calendar.json')
# A.L.I "Still" interface lives beside this script; files there win over ROOT.
# ROOT (the data folder) is also searched for static files.
UI_DIR = os.path.abspath(os.environ.get('TRACKER_UI') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tracker-ui'))
# Optional: daily reflections, one Markdown file per day named YYYY-MM-DD.md, read-only here.
# Off unless TRACKER_REFLECTIONS_DIR points at a folder.
REFL_DIR = os.environ.get('TRACKER_REFLECTIONS_DIR') or ''
REFL_DIR = os.path.abspath(os.path.expanduser(REFL_DIR)) if REFL_DIR else None
# Optional: command that summarises them. The prompt is passed as the last argument.
# Default is the Claude Code CLI in headless mode; set TRACKER_SUMMARY_CMD=off to list days only.
SUMMARY_CMD = os.environ.get('TRACKER_SUMMARY_CMD', 'claude -p').strip()
DATE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})\.md$')
def refl_dirs():
    return [REFL_DIR] if REFL_DIR and os.path.isdir(REFL_DIR) else []
def gather_reflections(frm, to):
    seen = {}
    for d_ in refl_dirs():
        try: names = os.listdir(d_)
        except OSError: continue
        for n in names:
            m = DATE_RE.match(n)
            if not m: continue
            d = m.group(1)
            if d in seen: continue
            if (frm and d < frm) or (to and d > to): continue
            try:
                with open(os.path.join(d_, n), encoding='utf-8') as f: txt = f.read().strip()
            except OSError: continue
            summary, body = '', txt
            parts = txt.split('\n', 1)
            if parts and parts[0].lower().startswith('summary:'):
                summary = parts[0].split(':', 1)[1].strip()
                body = parts[1].strip() if len(parts) > 1 else ''
            seen[d] = {'date': d, 'summary': summary, 'body': body}
    return sorted(seen.values(), key=lambda r: r['date'], reverse=True)
def headline(r):
    if r['summary']: return r['summary']
    for l in (r['body'] or '').split('\n'):
        l = l.strip()
        if not l or l.startswith('#'): continue
        return re.sub(r'^[-*]\s+', '', l)
    return 'Reflection'
SUMMARY_CACHE = {}
SUMMARY_CAP = 24000
PROMPT_HEADER = (
    "Summarise the following daily reflections into a SHORT, scannable breakdown for a venture "
    "time-tracker dashboard. Do NOT list them day by day — synthesise across the whole period: the "
    "main themes, which ventures got attention vs were neglected, recurring blockers, wins worth "
    "keeping, and the top next actions, tied to the goals mentioned in the reflections. Use at most "
    "6-8 short markdown bullet points ('- '), plain and direct, no preamble and no headings. "
    "Reflections (newest first):\n\n"
)
def run_claude(prompt):
    # Headless summary via TRACKER_SUMMARY_CMD (default `claude -p`), run from a neutral folder.
    import shlex, shutil
    if not SUMMARY_CMD or SUMMARY_CMD.lower() == 'off':
        raise RuntimeError('summaries are off (set TRACKER_SUMMARY_CMD to turn them on)')
    cmd = shlex.split(SUMMARY_CMD)
    if not shutil.which(cmd[0]):
        raise RuntimeError(f'{cmd[0]} is not installed, so there is no summary. Install it or set TRACKER_SUMMARY_CMD.')
    p = subprocess.run(cmd + [prompt], capture_output=True, text=True,
                       timeout=240, cwd=tempfile.gettempdir())
    out = (p.stdout or '').strip()
    if not out and p.returncode != 0:
        raise RuntimeError((p.stderr or 'summary command failed').strip()[:300])
    return out
def read_json(p, d):
    try:
        with open(p) as f: return json.load(f)
    except Exception: return d
def saved_at():
    m = 0.0
    for p in (DATA, TIMERS):
        try: m = max(m, os.path.getmtime(p))
        except OSError: pass
    return int(m * 1000)
def write_atomic(path, obj):
    dd = os.path.dirname(path) or '.'
    fd, tmp = tempfile.mkstemp(dir=dd, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f: json.dump(obj, f, indent=2)
        os.replace(tmp, path)
        # mtime is the sync clock (savedAt / a tab's base). The kernel's coarse clock can stamp it a
        # few ms before time.time(), so a tab's base could look older than a timer just started;
        # stamp it with the precise time instead.
        t = time.time_ns(); os.utime(path, ns=(t, t))
    finally:
        if os.path.exists(tmp): os.remove(tmp)
# One writer at a time: the UI's whole-state saves and the task API below.
WRITE_LOCK = threading.Lock()
def uid():
    t = int(time.time() * 1000); d = '0123456789abcdefghijklmnopqrstuvwxyz'; out = ''
    while t: t, r = divmod(t, 36); out = d[r] + out
    return out + ''.join(random.choice(string.ascii_lowercase + string.digits) for _ in range(5))
DUE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
def add_task(b):
    """Append one task to the plan (other apps, e.g. mail). Same ref twice returns the first."""
    title = str(b.get('title') or '').strip()[:200]
    if not title: raise ValueError('title is required')
    with WRITE_LOCK:
        st = read_json(DATA, None)
        if not isinstance(st, dict) or not isinstance(st.get('ventures'), list): raise ValueError('tracker data unreadable')
        ref = str(b.get('ref') or '')[:120] or None
        if ref:
            for t in st.get('backlog') or []:
                if t.get('ref') == ref and (not t.get('done') or b.get('done')): return t, False
        vid = b.get('ventureId') or None
        if vid and not any(v.get('id') == vid and not v.get('archived') for v in st['ventures']): raise ValueError('no such venture')
        due = str(b.get('due') or '')
        t = {'id': uid(), 'title': title, 'ventureId': vid, 'activityId': None, 'tagId': None, 'estimateMin': 0,
             'urgent': bool(b.get('urgent')), 'important': bool(b.get('important', True)), 'done': False,
             'createdAt': int(time.time() * 1000)}
        if DUE_RE.match(due): t['due'] = due
        # Work another app saw finished (e.g. an assistant finished a job): it arrives ticked done.
        # Without a venture it's flagged for the To review page, where he picks one or removes it.
        if b.get('done'):
            t['done'] = True
            at = b.get('doneAt')
            t['doneAt'] = int(at) if isinstance(at, (int, float)) and 0 < at <= time.time() * 1000 + 60_000 else int(time.time() * 1000)
            t['doneBy'] = str(b.get('doneBy') or 'assistant')[:40]
            if not vid: t['review'] = True
        link = str(b.get('link') or '')
        if link.startswith('https://'): t['link'] = link[:500]
        if b.get('source'): t['source'] = str(b['source'])[:40]
        if ref: t['ref'] = ref
        st.setdefault('backlog', []).insert(0, t)
        st['updated'] = int(time.time() * 1000)
        write_atomic(DATA, st)
        return t, True
def remove_task(tid, ref):
    """Take back a task another app added (id and ref must both match), e.g. mail's Undo."""
    with WRITE_LOCK:
        st = read_json(DATA, None)
        if not isinstance(st, dict): raise ValueError('tracker data unreadable')
        hit = next((t for t in st.get('backlog') or [] if t.get('id') == tid and t.get('ref') and t.get('ref') == ref), None)
        if not hit: return False
        # Started or finished in the tracker since: it stays.
        # Arrived done from the other app: it can take that back until he's started a timer on it.
        if hit.get('startedAt') or (hit.get('done') and not hit.get('doneBy')): return 'changed'
        st['backlog'] = [t for t in st['backlog'] if t is not hit]
        st['updated'] = int(time.time() * 1000)
        write_atomic(DATA, st)
        return True
# ---------- Compact reads + timer API (for assistants, scripts and other apps) ----------
# Timers live in timers.json exactly as the web UI keeps them:
#   {id, ventureId, activityId, tagId, accMs, runningSince (epoch ms or null when paused), startedAt, note}
# elapsed = accMs + (now - runningSince). Stopping turns it into an entry the way the UI's
# stopTimer does (under a minute isn't saved). Timers started here carry `source`, so a tab
# that loaded before can't drop them on its next save (see the merge in POST /api/data).
STOPPED = {}  # timer id -> when the API stopped it; a stale tab's save mustn't bring it back
def now_ms(): return int(time.time() * 1000)
def hm(m):
    m = int(round(m or 0)); h, mm = divmod(m, 60)
    return (f'{h}h {mm}m' if mm else f'{h}h') if h else f'{mm}m'
def day_str(dt): return dt.strftime('%Y-%m-%d')
def period_range(q):
    import datetime as _dt
    today = _dt.date.today()
    frm, to = (q.get('from') or [''])[0], (q.get('to') or [''])[0]
    if DUE_RE.match(frm):
        return frm, (to if DUE_RE.match(to) else day_str(today)), 'custom'
    p = ((q.get('period') or ['today'])[0] or 'today').lower()
    mon = today - _dt.timedelta(days=today.weekday())
    if p == 'yesterday': d = today - _dt.timedelta(days=1); return day_str(d), day_str(d), p
    if p == 'week': return day_str(mon), day_str(today), p
    if p in ('lastweek', 'last_week'):
        s = mon - _dt.timedelta(days=7); return day_str(s), day_str(s + _dt.timedelta(days=6)), 'lastweek'
    if p == 'month': return day_str(today.replace(day=1)), day_str(today), p
    if DUE_RE.match(p): return p, p, 'day'
    return day_str(today), day_str(today), 'today'
def names(st):
    return ({v.get('id'): v.get('name') for v in st.get('ventures') or []},
            {a.get('id'): a.get('name') for a in st.get('activities') or []})
def timer_view(t, vn, an):
    run = isinstance(t.get('runningSince'), (int, float)) and t['runningSince'] > 0
    ms = (t.get('accMs') or 0) + (now_ms() - t['runningSince'] if run else 0)
    out = {'id': t.get('id'), 'venture': vn.get(t.get('ventureId'), 'Unknown'), 'activity': an.get(t.get('activityId'), 'Unknown'),
           'running': run, 'min': int(ms // 60000), 'time': hm(ms // 60000), 'note': str(t.get('note') or '')[:120]}
    if t.get('startedAt'): out['startedAt'] = time.strftime('%Y-%m-%d %H:%M', time.localtime(t['startedAt'] / 1000))
    return out
def summary(q):
    st = read_json(DATA, None) or {}
    frm, to, label = period_range(q)
    vn, an = names(st)
    by = {}
    total = 0
    for e in st.get('entries') or []:
        d = e.get('date') or ''
        if not (frm <= d <= to): continue
        m = e.get('minutes') or 0; total += m
        v = by.setdefault(e.get('ventureId'), {'min': 0, 'acts': {}})
        v['min'] += m; v['acts'][e.get('activityId')] = v['acts'].get(e.get('activityId'), 0) + m
    vs = []
    for vid, v in sorted(by.items(), key=lambda kv: -kv[1]['min']):
        acts = sorted(v['acts'].items(), key=lambda kv: -kv[1])
        vs.append({'id': vid, 'venture': vn.get(vid, 'No venture'), 'min': v['min'], 'time': hm(v['min']),
                   'activities': [{'activity': an.get(a, 'No activity'), 'min': m, 'time': hm(m)} for a, m in acts[:8]]})
    timers = [timer_view(t, vn, an) for t in read_json(TIMERS, []) if isinstance(t, dict)]
    return {'period': label, 'from': frm, 'to': to, 'totalMin': total, 'total': hm(total), 'ventures': vs,
            'timers': timers, 'note': 'Totals are saved entries; time on open timers is in timers, not the totals.'}
def entries_list(q):
    st = read_json(DATA, None) or {}
    vn, an = names(st)
    g = lambda k, d='': (q.get(k) or [d])[0]
    try: limit = max(1, min(25, int(g('limit', '15'))))
    except ValueError: limit = 15
    since, until = g('since'), g('until')
    vq, aq = g('venture').strip().lower(), g('activity').strip().lower()
    def hit(e):
        d = e.get('date') or ''
        if DUE_RE.match(since) and d < since: return False
        if DUE_RE.match(until) and d > until: return False
        if vq and vq != str(e.get('ventureId')).lower() and vq not in str(vn.get(e.get('ventureId'), '')).lower(): return False
        if aq and aq != str(e.get('activityId')).lower() and aq not in str(an.get(e.get('activityId'), '')).lower(): return False
        return True
    es = [e for e in st.get('entries') or [] if hit(e)]
    es.sort(key=lambda e: (e.get('date') or '', e.get('endedAt') or e.get('createdAt') or 0), reverse=True)
    out = [{'id': e.get('id'), 'date': e.get('date'), 'venture': vn.get(e.get('ventureId'), 'No venture'),
            'activity': an.get(e.get('activityId'), 'No activity'), 'min': e.get('minutes') or 0,
            'note': re.sub(r'\s+', ' ', str(e.get('note') or ''))[:100], 'source': e.get('source') or 'manual'} for e in es[:limit]]
    return {'count': len(es), 'shown': len(out), 'entries': out}
def projects():
    st = read_json(DATA, None) or {}
    acts = [a for a in st.get('activities') or [] if not a.get('archived')]
    return {'ventures': [{'id': v.get('id'), 'name': v.get('name'),
                          'activities': [{'id': a.get('id'), 'name': a.get('name')} for a in acts if a.get('ventureId') == v.get('id')]}
                         for v in st.get('ventures') or [] if not v.get('archived')]}
def _pick(items, want, what, label=None):
    want = str(want or '').strip()
    if not want: return None
    for x in items:
        if x.get('id') == want: return x
    w = want.lower()
    exact = [x for x in items if str(x.get('name') or '').lower() == w]
    if len(exact) == 1: return exact[0]
    part = exact or [x for x in items if w in str(x.get('name') or '').lower()]
    if len(part) == 1: return part[0]
    lbl = label or (lambda x: str(x.get('name')))
    if not part: raise ValueError(f'no {what} called "{want}"; choose from: ' + ', '.join(lbl(x) for x in items))
    raise ValueError(f'"{want}" matches more than one {what}: ' + ', '.join(lbl(x) for x in part) + '; pass the venture too')
def start_timer(b):
    with WRITE_LOCK:
        st = read_json(DATA, None)
        if not isinstance(st, dict) or not isinstance(st.get('ventures'), list): raise ValueError('tracker data unreadable')
        vs = [v for v in st['ventures'] if not v.get('archived')]
        acts = [a for a in st.get('activities') or [] if not a.get('archived')]
        task = None; note = str(b.get('note') or '').strip()
        if b.get('taskId'):
            task = next((t for t in st.get('backlog') or [] if t.get('id') == b['taskId']), None)
            if not task: raise ValueError('no such task')
            if not (task.get('ventureId') and task.get('activityId')): raise ValueError('that task has no venture and activity yet; pass venture and activity')
        v = _pick(vs, b.get('ventureId') or b.get('venture') or (task or {}).get('ventureId'), 'venture')
        pool = [a for a in acts if not v or a.get('ventureId') == v.get('id')]
        vnm = {x.get('id'): x.get('name') for x in vs}
        a = _pick(pool, b.get('activityId') or b.get('activity') or (task or {}).get('activityId'), 'activity',
                  lambda x: f"{x.get('name')} ({vnm.get(x.get('ventureId'), '?')})")
        if not a:
            if not v: raise ValueError('say which venture (and activity): see list_projects')
            if len(pool) != 1: raise ValueError(f'which activity for {v.get("name")}? one of: ' + ', '.join(x.get('name') for x in pool))
            a = pool[0]
        if not v: v = next((x for x in vs if x.get('id') == a.get('ventureId')), None)
        if not v: raise ValueError("that activity's venture is archived")
        n = now_ms()
        t = {'id': uid(), 'ventureId': v['id'], 'activityId': a['id'], 'tagId': b.get('tagId') or (task or {}).get('tagId') or None,
             'accMs': 0, 'runningSince': n, 'startedAt': n, 'segs': [[n, None]], 'note': (note or (task or {}).get('title') or '')[:300],
             'source': str(b.get('source') or 'api')[:40]}
        timers = [x for x in read_json(TIMERS, []) if isinstance(x, dict)]
        timers.append(t)
        write_atomic(TIMERS, timers)
        if task:  # same as the UI's startTask: the task is ticked and marked started
            task['done'] = True; task['startedAt'] = n; st['updated'] = n; write_atomic(DATA, st)
        vn, an = names(st)
        return {'ok': True, 'timer': timer_view(t, vn, an),
                'alsoRunning': [timer_view(x, vn, an) for x in timers if x is not t and x.get('runningSince')]}
def stop_timer(b):
    with WRITE_LOCK:
        st = read_json(DATA, None)
        if not isinstance(st, dict) or not isinstance(st.get('entries'), list): raise ValueError('tracker data unreadable')
        timers = [x for x in read_json(TIMERS, []) if isinstance(x, dict)]
        vn, an = names(st)
        tid = str(b.get('id') or '')
        if tid:
            t = next((x for x in timers if x.get('id') == tid), None)
            if not t: raise ValueError('no timer with that id (it may already be stopped)')
        else:
            run = [x for x in timers if x.get('runningSince')]
            cand = run if run else timers
            if not cand: return {'ok': True, 'stopped': None, 'message': 'no timer is running'}
            if len(cand) > 1: raise ValueError('more than one timer is open; pass id: ' + '; '.join(
                f"{x.get('id')} ({an.get(x.get('activityId'), '?')}, {vn.get(x.get('ventureId'), '?')})" for x in cand))
            t = cand[0]
        n = now_ms()
        ms = (t.get('accMs') or 0) + (n - t['runningSince'] if t.get('runningSince') else 0)
        view = timer_view(t, vn, an)
        timers = [x for x in timers if x is not t]
        STOPPED[t.get('id')] = n
        for k in [k for k, at in STOPPED.items() if at < n - 86_400_000]: STOPPED.pop(k, None)
        entry = None
        if ms >= 60_000:  # the UI's rule: under a minute isn't saved
            act = next((a for a in st.get('activities') or [] if a.get('id') == t.get('activityId')), None) or {}
            bill = bool(t['billable']) if 'billable' in t else (bool(act.get('defaultBillable')) or bool((st.get('settings') or {}).get('billableDefault')))
            rate = (float(t['rate'] or 0) if 'rate' in t else float(act.get('defaultRate') or 0)) if bill else float(act.get('defaultRate') or 0)
            entry = {'id': uid(), 'ventureId': t.get('ventureId'), 'activityId': t.get('activityId'), 'tagId': t.get('tagId') or None,
                     'date': time.strftime('%Y-%m-%d'), 'minutes': int(round(ms / 60000)), 'billable': bill, 'rate': rate,
                     'note': t.get('note') or '', 'createdAt': n, 'startedAt': t.get('startedAt') or n - ms, 'endedAt': n,
                     'source': 'api-timer'}
            segs = [[x[0], n if x[1] is None else x[1]] for x in (t.get('segs') or []) if isinstance(x, list) and len(x) == 2]
            segs = [x for x in segs if x[1] > x[0]]
            if len(segs) > 1: entry['segments'] = segs  # pauses: the Sessions calendar draws the gaps
            for k in ('energy', 'competence', 'value'):
                if t.get(k) is not None: entry[k] = t[k]
            st['entries'].append(entry); st['updated'] = n
            write_atomic(DATA, st)
        write_atomic(TIMERS, timers)
        return {'ok': True, 'stopped': view, 'saved': bool(entry),
                'entry': {'id': entry['id'], 'date': entry['date'], 'min': entry['minutes'], 'time': hm(entry['minutes'])} if entry else None,
                'message': f"Saved {hm(entry['minutes'])} to {view['venture']}" if entry else 'Under a minute, so it wasn\'t saved'}
class H(BaseHTTPRequestHandler):
    def _send(self, code, body=b'', ctype='application/json'):
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store'); self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if body: self.wfile.write(body)
    def do_GET(self):
        path = self.path.split('?')[0]
        if path.endswith('/api/data'):
            return self._send(200, json.dumps({'state': read_json(DATA, None), 'timers': read_json(TIMERS, []), 'savedAt': saved_at()}).encode())
        if path.endswith('/api/school-calendar'):
            return self._send(200, json.dumps({'calendar': read_json(SCHOOL, None)}).encode())
        if path.endswith('/api/ventures'):
            st = read_json(DATA, None) or {}
            vs = [{'id': v.get('id'), 'name': v.get('name'), 'color': v.get('color')} for v in st.get('ventures') or [] if not v.get('archived')]
            return self._send(200, json.dumps({'ventures': vs}).encode())
        if path.endswith('/api/summary'):
            return self._send(200, json.dumps(summary(parse_qs(urlparse(self.path).query))).encode())
        if path.endswith('/api/entries'):
            return self._send(200, json.dumps(entries_list(parse_qs(urlparse(self.path).query))).encode())
        if path.endswith('/api/projects'):
            return self._send(200, json.dumps(projects()).encode())
        if path.endswith('/api/timer'):
            st = read_json(DATA, None) or {}; vn, an = names(st)
            ts = [timer_view(t, vn, an) for t in read_json(TIMERS, []) if isinstance(t, dict)]
            return self._send(200, json.dumps({'running': sum(1 for t in ts if t['running']), 'timers': ts}).encode())
        if path.endswith('/api/config'):
            return self._send(200, json.dumps({'reflections': bool(refl_dirs()),
                'summaries': bool(SUMMARY_CMD) and SUMMARY_CMD.lower() != 'off'}).encode())
        if path.endswith('/api/reflection-summary'):
            return self._reflection_summary()
        if path.endswith('/api/reflections'):
            return self._reflections()
        self._static(path)
    def _reflections(self):
        q = parse_qs(urlparse(self.path).query)
        frm = (q.get('from') or [''])[0]
        to  = (q.get('to') or [''])[0]
        return self._send(200, json.dumps({'from': frm, 'to': to, 'reflections': gather_reflections(frm, to)}).encode())
    def _reflection_summary(self):
        q = parse_qs(urlparse(self.path).query)
        frm = (q.get('from') or [''])[0]
        to  = (q.get('to') or [''])[0]
        force = (q.get('force') or [''])[0] == '1'
        rs = gather_reflections(frm, to)
        days = [{'date': r['date'], 'headline': headline(r)} for r in rs]
        if not rs:
            return self._send(200, json.dumps({'summary': None, 'count': 0, 'days': []}).encode())
        used, total = [], 0
        for r in rs:
            chunk = '## ' + r['date'] + '\n' + (r['body'] or r['summary'] or '')
            if used and total + len(chunk) > SUMMARY_CAP: break
            used.append(chunk); total += len(chunk)
        content = '\n\n'.join(used)
        truncated = len(used) < len(rs)
        key = hashlib.sha1((frm + '|' + to + '|' + content).encode()).hexdigest()
        if not force and key in SUMMARY_CACHE:
            return self._send(200, json.dumps({'summary': SUMMARY_CACHE[key], 'count': len(rs),
                'used': len(used), 'truncated': truncated, 'days': days, 'cached': True}).encode())
        try:
            out = run_claude(PROMPT_HEADER + content)
        except Exception as e:
            return self._send(200, json.dumps({'summary': None, 'error': str(e)[:300],
                'count': len(rs), 'days': days}).encode())
        SUMMARY_CACHE[key] = out
        return self._send(200, json.dumps({'summary': out, 'count': len(rs),
            'used': len(used), 'truncated': truncated, 'days': days, 'cached': False}).encode())
    def _json_body(self):
        n = int(self.headers.get('Content-Length', 0))
        return json.loads(self.rfile.read(n) or b'{}')
    def do_POST(self):
        p = self.path.split('?')[0]
        if p.endswith('/api/backlog') or p.endswith('/api/backlog/remove'):
            # Same-origin JSON only: a page elsewhere can't post here.
            if not (self.headers.get('Content-Type') or '').startswith('application/json') or self.headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none'):
                return self._send(403, json.dumps({'error': 'JSON from this origin only'}).encode())
            try:
                b = self._json_body()
                if p.endswith('/remove'):
                    r = remove_task(str(b.get('id') or ''), str(b.get('ref') or ''))
                    return self._send(200, json.dumps({'ok': True, 'removed': r is True, 'changed': r == 'changed'}).encode())
                t, added = add_task(b)
                return self._send(200, json.dumps({'ok': True, 'task': t, 'added': added}).encode())
            except Exception as e:
                return self._send(400, json.dumps({'ok': False, 'error': str(e)}).encode())
        if p.endswith('/api/timer/start') or p.endswith('/api/timer/stop'):
            # Same guard as the task API, plus a custom header a cross-site page can't send without CORS.
            if (not (self.headers.get('Content-Type') or '').startswith('application/json')
                    or self.headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none')
                    or self.headers.get('X-Tracker') != '1'):
                return self._send(403, json.dumps({'error': 'JSON with x-tracker: 1 from this origin only'}).encode())
            try:
                b = self._json_body()
                if not isinstance(b, dict): raise ValueError('body must be a JSON object')
                r = start_timer(b) if p.endswith('/start') else stop_timer(b)
                return self._send(200, json.dumps(r).encode())
            except Exception as e:
                return self._send(400, json.dumps({'ok': False, 'error': str(e)}).encode())
        if self.path.split('?')[0].endswith('/api/school-calendar'):
            try:
                n = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(n) or b'{}')
                cal = body.get('calendar')
                if not isinstance(cal, dict) or not isinstance(cal.get('years'), list):
                    raise ValueError('calendar must be an object with a years list')
                write_atomic(SCHOOL, cal)
                return self._send(200, json.dumps({'ok': True}).encode())
            except Exception as e:
                return self._send(400, json.dumps({'error': str(e)}).encode())
        if self.path.split('?')[0].endswith('/api/data'):
            try:
                n = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(n) or b'{}')
                merged = False
                with WRITE_LOCK:
                    if isinstance(body.get('state'), dict) and body['state'].get('ventures') is not None:
                        # A tab that loaded before another app added a task would drop it on save:
                        # keep API-added tasks from the last 2 minutes that the save doesn't know about.
                        # The tab sends `base`, the savedAt it last loaded: tasks added after that are
                        # ones it has never seen (kept); older ones it saw and deleted (not brought back).
                        # Older tabs send no base: fall back to tasks from the last 2 minutes.
                        cur = read_json(DATA, None) or {}
                        inc = body['state'].setdefault('backlog', [])
                        ids = {t.get('id') for t in inc}
                        base = body.get('base')
                        since = base if isinstance(base, (int, float)) and base > 0 else int(time.time() * 1000) - 120_000
                        for t in cur.get('backlog') or []:
                            if t.get('source') and t.get('createdAt', 0) > since and t.get('id') not in ids:
                                inc.insert(0, t); merged = True
                        # Same for entries written after this tab loaded that it has never seen: ones this
                        # server saved when a timer was stopped through the API, the assistant's (chat logs,
                        # backfills) and ones another tab or device added (e.g. a review Add on the phone).
                        einc = body['state'].setdefault('entries', [])
                        eids = {e.get('id') for e in einc}
                        for e in cur.get('entries') or []:
                            if e.get('createdAt', 0) > since and e.get('id') not in eids:
                                einc.append(e); merged = True
                        write_atomic(DATA, body['state'])
                    # Timers: keep ones the API started that this tab hasn't seen, and don't
                    # bring back ones the API stopped after this tab loaded.
                    tinc = body.get('timers', [])
                    if isinstance(tinc, list):
                        base = body.get('base')
                        since = base if isinstance(base, (int, float)) and base > 0 else int(time.time() * 1000) - 120_000
                        before = [t.get('id') for t in tinc if isinstance(t, dict)]
                        tinc = [t for t in tinc if not (isinstance(t, dict) and STOPPED.get(t.get('id'), 0) > since)]
                        tids = {t.get('id') for t in tinc if isinstance(t, dict)}
                        for t in read_json(TIMERS, []):
                            if isinstance(t, dict) and t.get('source') and (t.get('startedAt') or 0) > since and t.get('id') not in tids:
                                tinc.append(t)
                        if [t.get('id') for t in tinc if isinstance(t, dict)] != before: merged = True
                    write_atomic(TIMERS, tinc)
                # merged: the file now holds tasks this tab doesn't have, so it should reload.
                return self._send(200, json.dumps({'savedAt': saved_at(), 'merged': merged}).encode())
            except Exception as e:
                return self._send(400, json.dumps({'error': str(e)}).encode())
        self._send(404)
    CT = {'.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript',
          '.css': 'text/css', '.json': 'application/json', '.webmanifest': 'application/manifest+json',
          '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.txt': 'text/plain'}
    def _static(self, path):
        rel = path.lstrip('/')
        if rel == '' or rel.endswith('/'): rel += 'index.html'
        bases = (UI_DIR, ROOT)
        if rel.endswith('.json'): bases = (ROOT,)  # data files only ever come from ROOT
        full = None
        for base in bases:
            cand = os.path.normpath(os.path.join(base, rel))
            if not (cand == base or cand.startswith(base + os.sep)): return self._send(403)
            if os.path.isfile(cand): full = cand; break
        if not full: return self._send(404)
        ct = self.CT.get(os.path.splitext(full)[1].lower(), 'application/octet-stream')
        with open(full, 'rb') as f: body = f.read()
        self._send(200, body, ct)
    def log_message(self, *a): pass
# ---------- First run: generic example data so the app isn't empty ----------
def seed_if_empty():
    """Write example ventures when the data folder has no time-data.json (TRACKER_NO_SEED=1 skips it)."""
    os.makedirs(ROOT, exist_ok=True)
    if os.path.exists(DATA) or os.environ.get('TRACKER_NO_SEED') == '1': return
    n = now_ms()
    vs = [('v_client', 'Client work', '#2D9CDB', 'Paid work for clients.'),
          ('v_side', 'Side project', '#6C5CE7', 'Something of your own you are building.'),
          ('v_learn', 'Learning', '#27AE60', 'Courses, reading and practice.')]
    acts = [('a_design', 'v_client', 'Design', True, 60), ('a_meet', 'v_client', 'Meetings', True, 60),
            ('a_admin', 'v_client', 'Admin', False, 0), ('a_build', 'v_side', 'Building', False, 0),
            ('a_mkt', 'v_side', 'Marketing', False, 0), ('a_read', 'v_learn', 'Reading', False, 0),
            ('a_course', 'v_learn', 'Courses', False, 0)]
    st = {'version': 2, 'updated': n, 'settings': {'costRate': 0},
          'ventures': [{'id': i, 'name': nm, 'color': c, 'archived': False, 'about': ab} for i, nm, c, ab in vs],
          'activities': [{'id': i, 'ventureId': v, 'name': nm, 'defaultBillable': b, 'defaultRate': r, 'archived': False}
                         for i, v, nm, b, r in acts],
          'tags': [{'id': 't_deep', 'name': 'Deep work'}, {'id': 't_admin', 'name': 'Admin'}, {'id': 't_calls', 'name': 'Calls'}],
          'entries': [], 'incomes': [], 'expenses': [],
          'backlog': [{'id': uid(), 'title': t, 'ventureId': v, 'activityId': a, 'tagId': None, 'estimateMin': e,
                       'urgent': u, 'important': True, 'done': False, 'createdAt': n}
                      for t, v, a, e, u in [('Send the monthly invoice', 'v_client', 'a_admin', 15, True),
                                            ('Draft the landing page', 'v_side', 'a_build', 90, False),
                                            ('Finish chapter 3', 'v_learn', 'a_read', 45, False)]]}
    write_atomic(DATA, st)
    if not os.path.exists(TIMERS): write_atomic(TIMERS, [])
if __name__ == '__main__':
    seed_if_empty()
    HOST = os.environ.get('TRACKER_HOST', '127.0.0.1')
    print(f'Tracker on http://{HOST}:{PORT}/  data: {ROOT}', flush=True)
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
