# Architecture

```mermaid
flowchart TD
  UI[React frontend] -->|HTTP commands| API[FastAPI process]
  API -->|WebSocket: positions 10 Hz, analytics 1 Hz| UI
  API <-->|pipe| W[Worker process, one per live run]
  API --> DB[(SQLite: venues, runs, events, audit)]
  W --> F[(Compressed frame files)]
  API -->|copy of live state| S[Sandbox processes]
  API --> C[Comparison processes]
  subgraph Engine, no FastAPI or UI imports
    V[venue: grid and graph] --> SIM[sim: agents]
    SIM -->|CrowdState| R[risk] --> P[predict] --> PL[plan] --> REC[recommend]
    REC --> D{Operator decision}
    D -->|approved only| SIM
    D --> A[audit entries]
  end
  W --- V
```

- `engine/monitor.py` holds what every data source shares: risk, forecast, alerts and audit entries. A `Source` gives it zone totals. There are two: the simulation, and `engine/counts.py` for hand counts and CSV files.
- `engine/session.py` adds plans and guidance on top, for simulated runs only. `engine/commands.py` holds what an operator can do besides deciding on plans. The live worker, sandbox and comparison runner all use it, so they cannot drift apart.
- `engine/models/` is the source of truth for data. `backend/scripts/export_types.py` generates `frontend/src/types.ts`.
- The only way guidance reaches simulated people is `RunSession._activate`, which runs after a decision.
- Operator commands go to the worker and come back with a result. The API stores audit entries before it answers.
- `engine/video.py` is a second source of `CrowdState`. It counts people once a second in a recorded video and uses the same risk engine and forecast. It does not feed live runs, plans or alerts.
- Each video is decoded in its own process, so a broken file cannot stop the API or a live run.
- `engine/plan/entry.py` is the entry planner. Queue formulas give the answer; an optional check plays the fullest minutes in the simulator. Nothing is saved, and it does not control live runs.
- A sensor adapter can send zone totals to `POST /runs/{id}/counts`, or implement `Source`. Nothing may send identities or pictures.

## Decision flow

1. An incident or trigger makes the planner compute a plan from zone counts, exit states and the venue graph.
2. The plan is published as `proposed`. It expires after 60 s of run time.
3. An operator approves, modifies or rejects it. A changed version or a newly closed exit gives HTTP 409.
4. Approval makes it `active`. People who follow guidance change course after their own reaction delay.
