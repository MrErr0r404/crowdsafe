# CrowdSafe

Crowd monitoring and evacuation decision support for packed venues. It keeps a simulated live picture of a venue, warns before areas become dangerous, recommends exit guidance, and lets an operator test and approve it.

> Decision support only. Not a certified life-safety system. Follow the approved venue safety plan and emergency services.

## Start

You need Python 3.11+ and Node.js 20+.

```
python run.py
```

The first start installs packages and builds the frontend, so it needs internet once. After that it works offline. It opens your browser at the address it prints (port 8000, or the next free one). Choose a demo role to enter.

| Command | What it does |
|---|---|
| `python run.py --port 9000` | Uses a fixed port |
| `python run.py test` | Runs the backend and frontend tests |
| `python run.py adduser asha supervisor` | Adds a password account |
| `npm run e2e` (in `frontend`) | Runs the browser tests |
| `python backend/scripts/evaluate.py` | Reproduces every number in `docs/results.md` (about 20 minutes) |

For the walkthrough, see [docs/demo.md](docs/demo.md).

## What works

- **Before the event:** blueprint upload, scale calibration, venue editor, validation, safety audit that removes each exit in turn.
- **During:** agent simulation, zone risk with reasons, 30 to 120 s forecasts, evacuation plans with approve, modify and reject, sandbox, entry control, phased release, responder routes, steward board, message previews in three languages.
- **After:** replay, notes, append-only audit log, JSON and PDF reports, paired baseline comparison.

Not built: every P2 item (video counting, sensors, multi-level venues, steward phone app). See [known gaps](docs/technical-report.md#known-gaps).

## Roles

| Role | Can do |
|---|---|
| Viewer | Watch dashboards and replays |
| Operator | Run scenarios, report incidents, approve routine plans |
| Supervisor | Also approve a full evacuation, thresholds and fallback plans |

Demo sign-in has no password. It works only from the same computer, and `CROWDSAFE_DEMO=0` turns it off.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Preparing the simulation" takes a minute | The engine compiles on its first run. Later runs start in a few seconds. |
| "Node.js 20 or newer is needed" | Install Node.js, open a new terminal, run `python run.py` again. |
| Package installation fails | Check the internet connection, delete `.venv` and start again. |
| "4 runs are playing or being watched" | Leave or pause one. CrowdSafe closes idle runs by itself when it needs room. |
| A run says "failed" after a restart | Live runs do not survive a server restart. Replay still has what was recorded. |
| Start from a clean state | Stop CrowdSafe and delete the `data` folder. This erases your venues, runs and audit log. |

## Data

Everything stays in `data/` on this computer. CrowdSafe stores anonymous positions and counts, never video or identities. Replay frames are deleted after 30 days (`CROWDSAFE_FRAME_RETENTION_DAYS`). Deleting a run removes its frames and events but keeps its audit entries. Check the privacy law that applies where you use it. Settings are listed in [.env.example](.env.example); CrowdSafe reads them from the environment, not from a file.

## Documents

[Architecture](docs/architecture.md) · [API](docs/api.md) · [Assumptions](docs/assumptions.md) · [Technical report](docs/technical-report.md) · [Results](docs/results.md) · [Sample report](docs/sample-report.pdf)
