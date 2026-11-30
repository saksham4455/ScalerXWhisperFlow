# Rasoi Radio

A voice-first recipe assistant and responder dashboard. Session state is in process memory; there is no database or authentication.

## Architecture

```mermaid
flowchart LR
  person["User"]
  subgraph browser["React / Vite browser"]
    cover["Cover UI<br/>typed turns · recipe · consent"]
    audio["Audio engine<br/>WebM · VAD · stress metrics"]
    ngo["NGO dashboard<br/>WebSocket · log · map · mock 181"]
  end
  subgraph api["FastAPI backend"]
    routes["/api/turn · /api/audio-turn"]
    stt["STT confidence gate"]
    agents["Cover + silent decoder agents"]
    guards["Deterministic state machine"]
    memory["Session records in process RAM"]
    wipe["/api/wipe · /health"]
  end
  providers["Sarvam STT / TTS<br/>Groq fallback / agents"]

  person --> cover
  person --> audio
  cover -->|"POST /api/turn"| routes
  audio -->|"POST WebM + metrics"| routes
  routes --> stt
  stt -->|"low confidence: reprompt"| cover
  stt -->|"transcript"| agents
  routes --> agents
  agents --> guards
  guards <--> memory
  guards -->|"recipe response"| cover
  guards -->|"alert events"| ngo
  ngo <-->|"WS /ws/ngo"| guards
  routes <--> providers
  wipe -->|"delete session + SESSION_WIPED"| ngo
  cover -->|"clear / pagehide"| wipe
```

The browser sends typed or recorded turns to FastAPI. Audio is transcribed before the agents run; low-confidence speech is reprompted. The decoder's output is checked by Python guardrails before a session state is changed or an NGO event is broadcast. Sessions are ephemeral process memory, and precise location is included only after user consent.

## Requirements

- Python 3.10+
- Node.js 18+
- npm

## Run locally

Open two terminals from the repository root.

### Terminal 1 — FastAPI

```powershell
cd backend
if (-not (Test-Path .\.venv\Scripts\python.exe)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

### Terminal 2 — React/Vite

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. The responder dashboard is at `http://127.0.0.1:5173/ngo`.
The frontend uses the WebAssembly build of Rollup so Vite does not need to load a native Windows binary.
The API is at `http://127.0.0.1:8000`; its root endpoint links to the frontend and API docs. The frontend defaults to this API URL. Set `VITE_API_URL` in `frontend/.env` when the backend runs at a different address (`VITE_API_BASE_URL` remains supported). `VITE_WS_URL` is optional; the dashboard URL is derived from the API URL and uses `wss://` for HTTPS deployments.

The backend defaults to `USE_MOCK_MODE=True`, so it works without provider keys and serves local recipe examples for dal, paneer, aloo, rice, chai, and kheer. This mode does not generate arbitrary recipes with an LLM. For dynamic replies set `USE_MOCK_MODE=False` and configure `GROQ_API_KEY` in `backend/.env`; this sends requests to Groq. Try the six codebook phrases in the hidden quick-test drawer (`Ctrl+Shift+M`); `Ctrl+Shift+D` opens the split-screen. In a fresh session, “he won't eat without jeera” starts a check-in, “make it less spicy today” confirms it, and “sweet kheer instead” marks a safe abort. Alerts are sent only to connected `/ws/ngo` clients; the text-turn response contains only the cover-agent reply and recipe steps.

In the kitchen view, **Talk to Dadi** records Opus/WebM from the microphone and automatically ends a turn after 1.2 seconds of silence (30-second maximum). It posts the recording and acoustic metrics to `/api/audio-turn`; low-confidence transcription returns a spoken noisy-kitchen reprompt. Typed requests continue to use `/api/turn`.

Speech transcription uses Sarvam Saaras v4 first, then Groq Whisper when Sarvam errors or times out. Live cover/decoder agents use Groq when `USE_MOCK_MODE=False`; their state suggestions are constrained by canonical entries in `codes.json` and the Python state machine. Sarvam TTS uses Bulbul v4 Flash. Configure provider keys in the ignored local `backend/.env`; never commit that file. For full LLM mode set `USE_MOCK_MODE=False` and configure `GROQ_API_KEY` and `SARVAM_API_KEY`.

The static filler and noisy-cooker MP3 files can be generated locally using Sarvam: from `backend/`, run `python generate_audio_assets.py`. The frontend starts the filler only after an audio request has been pending for three seconds and uses browser speech synthesis if an MP3 is unavailable. Low-confidence audio uses the backend's audio response when available, with the same local fallback.

When the browser reports itself offline, typed turns and recorded audio are queued only in memory and retried in order after the `online` event. Clearing the recipe drops queued turns, immediately clears the screen, and best-effort wipes the old backend session; closing or reloading a tab sends a best-effort wipe beacon. No turn or session data is written to browser storage. Mic access failures open the harmless tap-fallback recipe suggestions. Location denial does not block a turn.

Run backend tests from `backend/` with `python -m unittest discover -s tests -v`; run frontend tests from `frontend/` with `npm test`. With the mock backend and frontend running, `python phase0_smoke.py` checks the four state transitions, locked text response shape, and wipe event over HTTP/WebSocket.

## API contracts and endpoints

- `POST /api/turn` — accepts `TurnRequest`, runs the cover and decoder concurrently, and returns the locked `TurnResponse`.
- `POST /api/audio-turn` — accepts multipart `audio`, `session_id`, `stress_score`, optional `lat`/`lng`, `duration_seconds`, `rms_jitter`, and `pause_ratio`. Audio is limited to 25 MB and 30 seconds; the response includes transcript confidence, reprompt state, and the recipe response without decoder status.
- `POST /api/wipe/{session_id}` — removes that session from memory and emits `SESSION_WIPED` to dashboard clients.
- `WS /ws/ngo` — streams responder-only alert payloads and wipe events.
- `GET /health` and `GET /api/health` — basic backend health and mock-mode status.

Sessions are in-memory and are lost when the backend process restarts. Location is only sent when the user grants consent. The dashboard's 181 Helpline action records a mock dispatch; it does not contact emergency services. This prototype is not a real monitoring or emergency-response service.

## Deployment preparation

The project is prepared for external hosting, but this repository does not deploy services or verify provider accounts/devices.

### Backend (Render or Railway)

- Use `backend/` as the service root and install with `pip install -r requirements.txt`.
- Start with `python -m uvicorn main:app --host 0.0.0.0 --port $PORT` (use the platform's port variable syntax).
- Set `USE_MOCK_MODE=False`, `GROQ_API_KEY`, and `SARVAM_API_KEY` in the host's secret environment settings. Set `FRONTEND_ORIGIN` to the deployed frontend origin (for example, `https://your-app.vercel.app`); `CORS_ORIGINS` is also supported and may contain comma-separated origins.
- Confirm `GET /health` returns `{"status":"ok", ...}` after deployment. The frontend calls it on startup and every five minutes while visible to reduce free-tier cold starts; hosting-provider limits still apply.
- The dashboard requires WebSocket support at `/ws/ngo`; HTTPS frontends must connect over `wss://`.

### Frontend (Vercel)

- Set the frontend project root to `frontend/`, install with `npm ci`, and build with `npm run build`.
- Set `VITE_API_URL` to the deployed backend base URL, such as `https://your-api.example.com`. Optionally set `VITE_WS_URL` to the full WebSocket endpoint (`wss://your-api.example.com/ws/ngo`) or the WebSocket server base; the app adds `/ws/ngo` when needed.
- Redeploy after changing Vite environment variables. Microphone and geolocation access require HTTPS except on localhost.
- Before relying on the prototype, smoke-test text, microphone, `/ws/ngo`, a wipe, and location-denied behavior on desktop and a mobile device. Live provider responses, network latency, cold starts, and cross-device behavior require real deployment testing.

## Demo choreography and submission

### 90-second split-screen reveal

Before the run, confirm the live frontend and backend are healthy, the browser has microphone permission, and `/ws/ngo` shows connected. Grant geolocation only if you intend to demonstrate a map pin; otherwise the dashboard correctly shows the safe-alias badge.

| Time | Demo action |
| --- | --- |
| 0:00–0:20 | Keep the cover full-screen. Ask for yellow dal tadka and let Dadi answer. |
| 0:20–0:45 | Say “Dadi, he won't eat without jeera” with a rushed cadence. Show the check-in and Dadi's two-spoons-of-haldi question. |
| 0:45–1:10 | Press **Ctrl+Shift+D**, then say “make it less spicy today.” Show the monitoring-to-alert transition, decoded row, stress score, and the map pin only if location was explicitly shared. Dadi should continue with ordinary cooking advice. |
| 1:10–1:30 | Click **Clear Recipe**, show the cleared responder session, and explain that the 181 action is a mock dispatch in this prototype—not a real emergency call. Mention the Wispr Flow workflow note below. |

Keep **Ctrl+Shift+M** ready for the recipe-chip fallback. Rehearse the full sequence five times before presenting; confirm the app keeps the same session when split-screen opens, the dashboard connection stays live, and Clear Recipe emits `SESSION_WIPED`.

### Backup video

Capture a two-minute, uncut screen-and-audio recording from the *working live deployment*. Run the same three turns, show the dashboard transition and clear action, then replay the recording to verify both microphone audio and screen contents are legible. Do not expose API keys, private `.env` values, or another person's location in the recording.

### Judge answers (about 15 seconds each)

- **Onboarding paradox:** “People shouldn't have to invent a code. We can distribute locally understandable phrase sheets through clinics and NGO partners, and provide tap-to-select phrases for users who can't speak. The cover stays an ordinary recipe interface.”
- **False positives:** “One casual ingredient mention cannot jump straight to an alert. A warning starts a check-in; confirmation requires a coded confirmation or sustained high stress while already in check-in. The backend enforces those transitions deterministically.”
- **Privacy:** “There is no database or browser storage for turns. Session state lives in backend process memory, Clear Recipe wipes it and tab close makes a best-effort wipe; location is shared only after explicit consent.”

### Wispr Flow workflow note

For the demo, describe Wispr Flow as the dictation tool used for prompts and documentation only if that reflects the team's actual workflow. Review dictated text before adding it to the project, and never dictate API keys or other secrets.

### Final submission checklist

- [ ] Add and smoke-test the live Vercel URL; submit it alongside the repository URL.
- Repository: [saksham4455/ScalerXWhisperFlow](https://github.com/saksham4455/ScalerXWhisperFlow).
- [ ] Verify the repository README and deployment environment settings contain no secrets.
- [ ] Complete five end-to-end rehearsals and review the two-minute backup recording.
- [ ] Confirm the fallback shortcut and the three judge answers are ready.
