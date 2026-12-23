# CrowdSafe

Crowd monitoring and evacuation decision support for packed venues. It keeps a simulated live picture of a venue, warns before areas become dangerous, recommends exit guidance, and lets an operator test and approve it.

> Decision support only. Not a certified life-safety system. Follow the approved venue safety plan and emergency services.

## Installation

You need Python 3.12 or newer and Node.js 20 or newer. Then download the project and start it:

```
git clone https://github.com/MrErr0r404/crowdsafe.git
cd crowdsafe
python run.py
```

The first start installs the packages, downloads the 36 MB person detector and builds the frontend, so it needs internet once. After that it works offline.

## Usage

`python run.py` opens your browser at the address it prints (port 8000, or the next free one). Choose a demo role, then:

1. Open **Live operations**, choose a scenario and press **Start**.
2. Press **Report incident** to block an exit. Read the recommended plan, then approve or reject it.
3. Open **Replay and report** to look back at the run and download the report.

For the full walkthrough, see [docs/demo.md](docs/demo.md).

| Command | What it does |
|---|---|
| `python run.py --port 9000` | Uses a fixed port |
| `python run.py test` | Runs the backend and frontend tests |
| `python run.py adduser asha supervisor` | Adds a password account |
| `npm run e2e` (in `frontend`) | Runs the browser tests |
| `python backend/scripts/evaluate.py` | Reproduces every number in `docs/results.md` (about 20 minutes) |

The package versions are fixed, so every computer gets the ones that were tested. To update one, change it in `backend/requirements.txt` and run the tests.

## What works

- **Before the event:** blueprint upload, scale calibration, venue editor, validation, safety audit that removes each exit in turn, and an entry planner for gates, queues and when to pause entry.
- **During:** agent simulation, zone risk with reasons, a map and list that look 30, 60 and 120 s ahead, alerts with history, evacuation plans with approve, modify and reject, sandbox, entry control, phased release, responder routes, steward board, message previews in three languages.
- **From real counts:** the same live map, forecast and alerts, fed by people counting by hand or by a CSV file.
- **From real footage:** count people in a recorded video, with the same density levels and forecast, and check it against your own count.
- **After:** replay, notes, append-only audit log, JSON and PDF reports, paired baseline comparison.

Not built: live cameras, sensors, multi-level venues and a steward phone app. See [known gaps](docs/technical-report.md#known-gaps).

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
| "The person detector is missing" | Connect to the internet and start `python run.py` again. |
| "This browser cannot play the video" | Save it as MP4 (H.264). Some phones record HEVC by default. |
| A run says "failed" after a restart | Live runs do not survive a server restart. Replay still has what was recorded. |
| Start from a clean state | Stop CrowdSafe and delete the `data` folder. This erases your venues, runs and audit log. |

## Data

Everything stays in `data/` on this computer. CrowdSafe stores anonymous positions and counts, never video or identities. An uploaded video is deleted when counting ends, or at the next start if the server was stopped. Get permission before you film people. Replay frames are deleted after 30 days (`CROWDSAFE_FRAME_RETENTION_DAYS`). Deleting a run removes its frames and events but keeps its audit entries. Check the privacy law that applies where you use it. Settings are listed in [.env.example](.env.example); CrowdSafe reads them from the environment, not from a file.

## Documents

[Architecture](docs/architecture.md) · [API](docs/api.md) · [Assumptions](docs/assumptions.md) · [Technical report](docs/technical-report.md) · [Results](docs/results.md) · [Sample report](docs/sample-report.pdf)

## License

CrowdSafe is free to use, change and share under the [MIT License](LICENSE). The person detector that the first start downloads is [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX), under the Apache License 2.0.
