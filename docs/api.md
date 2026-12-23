# API

Interactive reference: start CrowdSafe and open `/openapi.json` in any OpenAPI viewer. All paths are under `/api/v1`.

Sign in with `POST /auth/login` or `POST /auth/demo`. The session is an HttpOnly cookie. Every error has the shape `{code, message, details, requestId}`.

| Method and path | Role | Purpose |
|---|---|---|
| GET, POST `/venues`; GET, PUT, DELETE `/venues/{id}` | viewer reads, operator writes, supervisor deletes | Manage venues. A stale `updatedAt` gives 409. |
| POST `/venues/{id}/blueprint` | operator | PNG, JPG or SVG, 20 MB at most |
| POST `/venues/{id}/validate`, `/graph`, `/audit` | viewer | Checks, navigation graph, safety audit |
| POST `/venues/{id}/entry-plan` | viewer | Lanes, queues, pause time and what-ifs for a planned event |
| POST `/venues/{id}/entry-plan/simulate` | operator | Crowding in the fullest five minutes, worst of three runs, 20,000 people at most |
| POST `/venues/{id}/fallback` | supervisor | Compute and approve the static plan |
| GET, POST `/scenarios`; GET, PUT, DELETE `/scenarios/{id}` | operator writes | Manage scenarios |
| GET, POST `/runs`; GET, DELETE `/runs/{id}` | operator creates, supervisor deletes | Runs |
| POST `/runs/counts` | operator | Start a run from real counts: `{venueId, csv}`. Leave `csv` out to send counts while it runs |
| POST `/runs/{id}/counts` | operator | `{counts: [{zoneId, count, densest, inPerMin, outPerMin}]}`. The last three are optional |
| POST `/runs/{id}/control` | operator | `start`, `pause`, `step`, `reset`, `speed` (1, 2, 5). Runs with real counts also take `finish`. Runs counted by hand take only that |
| POST `/runs/{id}/incidents`; PATCH `/runs/{id}/incidents/{iid}` | operator | Report, change or clear |
| POST `/runs/{id}/plans` | operator | Ask for a plan now; `{"phased": true}` for phased release |
| POST `/runs/{id}/plans/{pid}/decision` | operator; supervisor for full evacuation | `approve`, `modify`, `reject` with `version` |
| POST `/runs/{id}/alerts/{aid}/ack` | operator | Acknowledge |
| POST `/runs/{id}/what-if` | operator | "Do nothing" plus one to three actions |
| PATCH `/runs/{id}/staff/{task}`; PUT `/runs/{id}/corridor` | operator | Steward status, responder route |
| GET `/runs/{id}/frames`, `/events`, `/audit-log`; POST `/runs/{id}/notes` | viewer; operator adds notes | Replay |
| GET `/runs/{id}/report?format=json\|pdf` | viewer | Export |
| GET, POST `/comparisons`; GET `/comparisons/{id}` | operator creates | Paired seeds |
| GET, POST `/videos`; GET, DELETE `/videos/{id}` | operator uploads, supervisor deletes | Count people in an MP4, MOV or WebM (500 MB, first hour). The form has `file` and `setup`, which is JSON: `{venueId, areas: [{zoneId, corners, sideAM, sideBM}]}`. One count at a time. |
| GET, PUT `/settings/thresholds` | supervisor changes, with a reason | Density levels |

Incident and decision calls accept an `Idempotency-Key` header. Repeating a key returns the first answer.

## Counts file

CSV, UTF-8, with a first line that names the columns. 50,000 rows and 12 hours at most.

| Column | Needed | Content |
|---|---|---|
| `time` | yes | Seconds, `hh:mm` or `hh:mm:ss`. Times past midnight are understood. |
| `zone` | yes | Zone name or id in the venue |
| `count` | yes | People in the zone |
| `densest_per_m2` | no | People per m² in the tightest spot |
| `in_per_min`, `out_per_min` | no | People entering and leaving. Give both or neither. |

## Live channel

`WS /ws/v1/runs/{id}?lastSeq=n` sends JSON messages `{type, seq, simTimeMs, payload}`. The first is always `snapshot`. The other types are `risk_update`, `forecast`, `plan_proposed`, `plan_active`, `alert`, `incident`, `run_status` and `heartbeat`.

The `frame` message is binary, little-endian: `"CSF1"`, uint32 seq, uint32 simTimeMs, uint32 n, then n pairs of uint16 x and y in centimetres, then n uint8 local density × 10. Slow clients lose old frames, never other messages.

Close codes: 4401 sign in again, 4409 the run is not active, 1013 reconnect for a fresh snapshot.
