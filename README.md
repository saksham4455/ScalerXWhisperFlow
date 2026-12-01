# Rasoi Radio

A voice-first recipe assistant and responder dashboard. Session state is in process memory; there is no database or authentication.

## Architecture

```mermaid
flowchart LR
  person["User"]
  subgraph browser["React / Vite browser"]
    cover["Cover UI<br/>typed turns · recipe narration · consent"]
    audio["Audio engine<br/>WebM · VAD · pause-safe playback"]
    ngo["NGO dashboard<br/>WebSocket · log · map · mock 181"]
  end
  subgraph api["FastAPI backend"]
    routes["/api/turn · /api/audio-turn · /api/speak"]
    stt["STT confidence gate"]
    agents["Cover + silent decoder agents"]
    guards["Deterministic state machine"]
    memory["Session records in process RAM"]
    wipe["/api/wipe · /health"]
  end
  providers["Groq STT / agents<br/>edge-tts in-memory synthesis"]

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

The browser sends typed or recorded turns to FastAPI. Audio is transcribed before the agents run; low-confidence speech is reprompted. Recipe steps are narrated one at a time through `/api/speak`, with pause, resume, and step-jump controls. The decoder's output is checked by Python guardrails before a session state is changed or an NGO event is broadcast. Sessions are ephemeral process memory, and precise location is included only after user consent.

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

## Run with Docker Compose

From the repository root, run:

```powershell
docker compose up --build
```

Open the kitchen at `http://localhost:5173`, the NGO dashboard at `http://localhost:5173/ngo`, API docs at `http://localhost:8000/docs`, and health at `http://localhost:8000/health`. Compose waits for the backend health check before starting the frontend. Stop the stack with `Ctrl+C`, then run `docker compose down`.

If host ports 8000 or 5173 are already in use, add `API_PORT=8001` and `WEB_PORT=5174` to the repository-root `.env` before starting Compose. The frontend API/WebSocket URLs and backend CORS origins follow those values; with this example, open `http://localhost:5174` and `http://localhost:5174/ngo`.

The default `USE_MOCK_MODE=true` starts without provider credentials. Typed recipe requests and deterministic codeword tests work in mock mode, but microphone audio is deliberately treated as unrecognized and Dadi will ask for a repeat. To enable live transcription, create a **repository-root** `.env` file (do not commit it) containing:

```dotenv
USE_MOCK_MODE=false
GROQ_API_KEY=your_groq_api_key
```

Then rebuild and restart with `docker compose up --build`. Live microphone audio is sent to Groq for transcription. If the key is absent or the provider is unavailable, live transcription cannot work; use mock mode for a no-credential demo. The Docker backend keeps session data in RAM only.

## Evaluator guide: recipes and safety codewords

### Recipe requests

Ask Dadi for any of these local, five-step recipes:

| Recipe | Example names Dadi recognizes |
| --- | --- |
| Paneer ki Sabzi | `paneer`, `paneer ki sabzi` |
| Yellow Dal Tadka | `yellow dal tadka`, `dal tadka`, `dal`, `lentil` |
| Aloo Gobhi | `aloo gobhi`, `aloo gobhi sabzi`, `potato cauliflower` |
| Aloo Matar | `aloo matar`, `potato peas curry` |
| Shahi Paneer | `shahi paneer` |
| Bhindi Masala | `bhindi masala`, `bhindi`, `okra` |
| Chole | `chole`, `chana masala`, `chickpea curry` |
| Rajma | `rajma`, `kidney bean curry` |
| Palak Paneer | `palak paneer`, `spinach paneer` |
| Sweet Kheer | `sweet kheer`, `kheer`, `rice pudding` |
| Chai | `chai`, `masala chai`, `tea` |

Other dish names receive a generic five-step recipe. Recipe names and aliases are defined in `backend/services/agents.py`.

### Codeword demo flow

Open the kitchen and NGO pages in separate tabs. Use a single session for the sequence so its state carries forward. In mock mode, type the phrases; mic audio requires live mode and a working Groq key.

1. **Start a check-in:** say/type one of “he won't eat without jeera,” “bina jeera,” “gas bahut tez,” “aanch tez,” or “the tadka is burning.” The dashboard should show `CHECK_IN`.
2. **Confirm the check-in:** in that same session, say/type “make it less spicy,” “kam mirchi,” “two spoons of haldi,” “do chammach haldi,” or “दो चम्मच हल्दी.” The dashboard should show `CONFIRMED` / `RED_ALERT`.
3. **Mark safe / abort:** say/type “sweet kheer instead,” “meethi kheer,” “false alarm,” “safe now,” or “cancel the recipe.” The dashboard should show `SAFE_ABORT`.

A confirmation phrase sent before a check-in starts the `CHECK_IN` state; it does not skip directly to `CONFIRMED`. A casual mention of `jeera` is ignored as a check-in when stress is low. The current codebook also lists `kheer` as a safe-abort keyword, so avoid using that word in a codeword test except for the safe/abort step.

Stress is shown as an approximate `0–100` acoustic score, not a clinical assessment. A score of 75 or higher starts a check-in; two consecutive scores of 80 or higher while in check-in confirm it. Typed requests use a fixed score of 18, so use microphone audio in live mode or submit a `stress_score` through `POST /api/turn` to test thresholds. All safety events are local demo events: the 181 button does not contact a helpline or dispatch responders.

The backend defaults to `USE_MOCK_MODE=True`, so it works without provider keys and serves the local recipes above. In live mode Groq failures fall back to local recipes and keyword matching. Step-by-step audio uses edge-tts; the browser's speech engine is the frontend fallback if step audio is unavailable. `Ctrl+Shift+M` opens the tap-fallback recipe suggestions; `Ctrl+Shift+D` opens the split-screen. Detailed acoustic and alert telemetry is sent only to connected `/ws/ngo` clients; user turn responses contain no state or alert fields.

In the kitchen view, **Ask Dadi** records Opus/WebM from the microphone and automatically ends a turn after 1.3 seconds of silence (30-second maximum). Dadi's audio is paused before microphone capture, so speaker output is not recorded as a new turn. It posts the recording and acoustic metrics to `/api/audio-turn`; low-confidence transcription returns a spoken noisy-kitchen reprompt. A new recipe starts with Dadi's introduction, then narrates each highlighted step separately. Pause/resume preserves the current audio position when server step audio is available, and selecting a step jumps to it. In mock mode, audio is deliberately treated as unrecognized and returns that harmless reprompt without requiring STT credentials; recipe steps can still use edge-tts or browser speech. Typed requests continue to use `/api/turn`.

Speech transcription uses Groq Whisper (`whisper-large-v3-turbo`) with culinary Hinglish hints and a noisy-kitchen confidence gate. Live cover/decoder agents use configurable Groq model IDs (`GROQ_COVER_MODEL` and `GROQ_DECODER_MODEL`); codebook matches and deterministic state guardrails remain authoritative. Speech is synthesized asynchronously with edge-tts in memory and uses the `hi-IN-SwaraNeural` voice. Configure `GROQ_API_KEY` in the ignored local `backend/.env`; never commit secrets.

The backend preloads the bundled filler MP3s into RAM and exposes them through `GET /api/cached-fillers`; if an asset is missing, live mode attempts to generate it with edge-tts. The frontend starts the filler only after an audio request has been pending for three seconds and uses browser speech synthesis if audio is unavailable. Low-confidence audio returns an in-character reprompt without advancing session state.

When the browser reports itself offline, typed turns and recorded audio are queued only in memory and retried in order after the `online` event. Clearing the recipe drops queued turns, immediately clears the screen, and best-effort wipes the old backend session; closing or reloading a tab sends a best-effort wipe beacon. No turn or session data is written to browser storage. Mic access failures open the harmless tap-fallback recipe suggestions. Location denial does not block a turn.

Run backend tests from `backend/` with `python -m unittest discover -s tests -v`, or run the focused pasted-spec checks from the repository root with `pytest backend/tests/test_checks.py`. Run frontend tests from `frontend/` with `npm test`. With the mock backend and frontend running, `python phase0_smoke.py` checks health, cached fillers, four state transitions, response shape, WebSocket events, and wipe behavior.

## API contracts and endpoints

- `POST /api/turn` — accepts `TurnRequest`, runs the cover and decoder concurrently, and returns only `session_id`, `dadi_reply_text`, `audio_base64`, `recipe_title`, `recipe_steps`, and `is_noisy_reprompt`.
- `POST /api/audio-turn` — accepts multipart `audio`, `session_id`, acoustic metrics (including `acoustic_json`), and optional consented `lat`/`lng`. Audio is limited to 25 MB and 30 seconds; the response uses the same zero-leak user contract.
- `POST /api/speak` — synthesizes one recipe step in memory and returns `audio_base64`; optional session/step metadata updates the RAM-only narration position.
- `POST /api/wipe/{session_id}` — removes that session from memory and emits `SESSION_WIPED` to dashboard clients.
- `WS /ws/ngo` — streams responder-only alert payloads and wipe events.
- `GET /api/cached-fillers` — returns the RAM-cached filler audio as base64.
- `GET /health` and `GET /api/health` — backend health, active RAM session count, and mock-mode status.

Sessions are in-memory and are lost when the backend process restarts. Location is only sent when the user grants consent. The dashboard's 181 Helpline action records a mock dispatch; it does not contact emergency services. This prototype is not a real monitoring or emergency-response service.

## Deployment preparation

The project is prepared for external hosting, but this repository does not deploy services or verify provider accounts/devices.

### Backend (Render or Railway)

- Use `backend/` as the service root and install with `pip install -r requirements.txt`.
- Start with `python -m uvicorn main:app --host 0.0.0.0 --port $PORT` (use the platform's port variable syntax).
- Set `USE_MOCK_MODE=False` and `GROQ_API_KEY` in the host's secret environment settings. Step narration also requires edge-tts network access. Set `FRONTEND_ORIGIN` to the deployed frontend origin (for example, `https://your-app.vercel.app`); `CORS_ORIGINS` is also supported and may contain comma-separated origins.
- Confirm `GET /health` returns `{"status":"ok", ...}` after deployment. The frontend calls it on startup and every five minutes while visible to reduce free-tier cold starts; hosting-provider limits still apply.
- The dashboard requires WebSocket support at `/ws/ngo`; HTTPS frontends must connect over `wss://`.

### Frontend (Vercel)

- Set the frontend project root to `frontend/`, install with `npm ci`, and build with `npm run build`.
- Set `VITE_API_URL` to the deployed backend base URL, such as `https://your-api.example.com`. Optionally set `VITE_WS_URL` to the full WebSocket endpoint (`wss://your-api.example.com/ws/ngo`) or the WebSocket server base; the app adds `/ws/ngo` when needed.
- Redeploy after changing Vite environment variables. Microphone and geolocation access require HTTPS except on localhost.
- Before relying on the prototype, smoke-test text, microphone, `/ws/ngo`, a wipe, and location-denied behavior on desktop and a mobile device. Live provider responses, network latency, cold starts, and cross-device behavior require real deployment testing.
