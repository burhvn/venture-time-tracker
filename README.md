# Venture Time Tracker

A self-hosted time tracker for people running several ventures at once. One small Python
server (standard library only, no dependencies) and a single-page web app you can install as a PWA.
Your data is two JSON files in a folder you choose.

## Features

- **Multiple timers at once**, each with pause and resume. Every pause is kept as a segment, so a
  session shows the real stretches of work, not just a start and an end.
- **Today**: running timers, quick start, today's sessions and totals.
- **Sessions**: a searchable list of everything you've logged, plus a **Day / Week calendar** view
  that draws each session (and its pauses) where it happened.
- **Insights**: hours and billable value by venture, activity and category over any period, with
  filters, KPIs and a drill-down into the sessions behind each bar.
- **Plan**: a backlog of tasks per venture, sorted urgent / important, with estimates; start a
  timer straight from a task.
- **Ventures, activities and categories**: colours, default rates, billable defaults, archiving,
  and moving an activity (with its history) to another venture.
- **Incomes and expenses**, including hourly incomes with **work patterns** (which days and
  hours you're scheduled), so Insights can show scheduled time next to tracked time.
- **Closure-day calendar (optional)**: days off (holidays, closures) that a work pattern can skip.
- **Reflections summary (optional)**: point the server at a folder of daily notes and Insights
  shows a short summary of them for the period.
- **Export**: JSON backup and restore, CSV for invoicing, and a scheduled-hours CSV.
- Keyboard shortcuts and a command menu (press `?` to see them), light and dark mode, works on
  phones.
- Several tabs and devices stay in sync: saves are merged on the server.

## Run it

Needs Python 3.8 or newer.

```sh
git clone https://github.com/burhvn/venture-time-tracker.git
cd venture-time-tracker
python3 tracker-server.py ./data 8890
```

Then open <http://127.0.0.1:8890/>. The first time, the data folder is created with a few
example ventures, activities and tasks. Rename or archive them and add your own.

Arguments: `tracker-server.py [data_dir] [port]` (defaults: current folder, 8890).

The server listens on 127.0.0.1 only and has **no login**. To use it from other devices, put it
behind something that adds authentication and HTTPS (a reverse proxy with auth, a VPN, or an SSH
tunnel) rather than exposing it directly. `TRACKER_HOST=0.0.0.0` changes the bind address if you
know what you're doing.

## Your data

Everything lives in the data folder:

| File | What it holds |
| --- | --- |
| `time-data.json` | Ventures, activities, categories, sessions, tasks, incomes, expenses and settings |
| `timers.json` | Timers that are running or paused right now |
| `school-calendar.json` | Optional closure-day calendar (created when you add a closure day) |

Writes are atomic (write to a temp file, then rename). Back the folder up however you like; a
git repo or a synced folder both work. The `.gitignore` here keeps your data out of this repo.

## Settings (environment variables)

| Variable | Default | Effect |
| --- | --- | --- |
| `TRACKER_HOST` | `127.0.0.1` | Address to listen on |
| `TRACKER_UI` | `./tracker-ui` | Folder the web app is served from |
| `TRACKER_NO_SEED` | unset | `1` starts with an empty tracker instead of the examples |
| `TRACKER_REFLECTIONS_DIR` | unset (off) | Folder of daily notes named `YYYY-MM-DD.md` |
| `TRACKER_SUMMARY_CMD` | `claude -p` | Command that summarises reflections; the prompt is passed as its last argument. `off` lists the days without a summary |

### Reflections summary

```sh
TRACKER_REFLECTIONS_DIR=~/notes/daily python3 tracker-server.py ./data 8890
```

Each file is one day. If its first line starts with `Summary:`, that line is used as the day's
headline. Insights then shows a **Reflections** section for the chosen period: a short summary
across the days, and the list of days. The default summariser is the
[Claude Code](https://docs.anthropic.com/en/docs/claude-code) CLI in headless mode (`claude -p`),
so it uses your own login and runs on your machine; any command that reads a prompt argument and
prints text works. Without `TRACKER_REFLECTIONS_DIR` the section is hidden.

## HTTP API

The web app uses `GET/POST /api/data`. Other apps and scripts can use these:

| Method and path | What it does |
| --- | --- |
| `GET /api/summary?period=today\|yesterday\|week\|lastweek\|month` (or `from`, `to`) | Totals by venture and activity, plus open timers |
| `GET /api/entries?since=&until=&venture=&activity=&limit=` | Recent sessions |
| `GET /api/projects` | Ventures and their activities |
| `GET /api/timer` | Open timers |
| `POST /api/timer/start` `{venture, activity, note}` | Start a timer (names or ids) |
| `POST /api/timer/stop` `{id}` | Stop a timer and save it as a session |
| `POST /api/backlog` `{title, ventureId?, due?, urgent?, done?, doneBy?, link?, ref?, source?}` | Add a task to the plan |
| `POST /api/backlog/remove` `{id, ref}` | Take back a task you added |

POSTs must be `Content-Type: application/json` from the same origin (or a non-browser client);
the timer endpoints also need the header `X-Tracker: 1`. A task posted with `done: true` and no
venture shows on the **Review** page so you can file it.

## Optional integrations

If you run your own auto-tracker or assistant, the app can show what it has counted. All of
this is **off** by default and the related screens are hidden. Turn it on in
`tracker-ui/config.js`:

```js
window.TRACKER_INTEGRATIONS = {
  pendingUrl: '/assistant/api/tracking/pending',
  liveUrl: '/assistant/api/tracking/live',
  activityScript: null
};
```

### Pending proposals (`pendingUrl`)

Sessions your auto-tracker proposes; they appear on **Review** and you add, edit or dismiss them.

`GET pendingUrl` returns:

```json
{
  "pending": [
    {
      "id": "p_123",
      "date": "2026-05-01",
      "startedAt": 1777622400000,
      "endedAt": 1777629600000,
      "minutes": 95,
      "note": "Worked on the pricing page",
      "segments": [[1777622400000, 1777625000000], [1777626000000, 1777629600000]],
      "suggestion": { "ventureId": "v_side", "activityId": "a_build", "tagId": null },
      "ventureName": "Side project",
      "activityName": "Building",
      "why": "Same files as yesterday's Building session"
    }
  ]
}
```

`suggestion` may be missing or partial; the row then asks you to pick a venture or activity.
`segments` (epoch ms pairs) and `why` are optional.

When you act on one, the app sends `POST pendingUrl/<id>` with JSON
`{"action": "add" | "dismiss" | "restore", "ventureId", "activityId", "tagId"}` (the ids only on
`add`, so your tracker can learn from your choice; `restore` is sent on Undo). Any 2xx is success.
The session itself is saved in the tracker by the app, with `source: "auto"`.

### Live time (`liveUrl`)

`GET liveUrl` returns a snapshot polled every 8 seconds and shown on **Today**:

```json
{
  "enabled": true, "autoOff": false, "paused": false,
  "now": 1777622400000, "asOf": 1777622400000,
  "you": {
    "active": true,
    "segments": [
      { "session": "s1", "label": "pricing-page", "source": "terminal", "venture": "Side project",
        "activity": "Building", "minutes": 42, "secs": 2530, "startedAt": 1777620000000,
        "lastActiveAt": 1777622390000, "focused": true, "pending": false }
    ]
  },
  "agent": [],
  "blocks": []
}
```

Ventures are matched by name. `source: "terminal"` shows the label in a monospace font. See
`renderLive()` in `tracker-ui/index.html` for the optional fields (`agent`, `blocks`,
`coveredBy`).

## Tech

Python standard library on the server; plain HTML, CSS and JavaScript in the browser, no
framework and no build step. A service worker caches the app shell for offline loading (data
always comes from the server).

## Licence

MIT. See [LICENSE](LICENSE).
