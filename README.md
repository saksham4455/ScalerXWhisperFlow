# Rasoi Radio

A mock-mode starter scaffold for a voice-first recipe assistant and a separate responder dashboard. The backend keeps session state in process memory; it does not use a database or authentication.

## Requirements

- Python 3.10+
- Node.js 18+
- npm

## Run locally

Open two terminals from the repository root.

### Terminal 1 — FastAPI

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

### Terminal 2 — React/Vite

```powershell
cd frontend
npm ci
Copy-Item .env.example .env
npm run dev
```

Open `http://127.0.0.1:5173`. The responder dashboard is at `http://127.0.0.1:5173/ngo`.
The frontend uses the WebAssembly build of Rollup so Vite does not need to load a native Windows binary.

The backend defaults to `USE_MOCK_MODE=True`. Try the four phrases in the hidden quick-test drawer (`Ctrl+Shift+M`); `Ctrl+Shift+D` opens the split-screen. In this mock, “he won't eat without jeera” starts a check-in, “make it less spicy today” confirms an alert, and “sweet kheer” marks a safe abort. Alerts are sent only to connected `/ws/ngo` clients; the `/api/turn` response contains only the cover-agent reply and recipe steps.

## API contracts and endpoints

- `POST /api/turn` — accepts `TurnRequest`, runs the cover and decoder stubs concurrently, and returns `TurnResponse`.
- `POST /api/wipe/{session_id}` — removes that session from memory and emits `SESSION_WIPED` to dashboard clients.
- `WS /ws/ngo` — streams responder-only alert payloads and wipe events.
- `GET /api/health` — basic backend health and mock-mode status.

Sessions are in-memory and are lost when the backend process restarts. The live provider integrations are intentionally TODO stubs; the scaffold runs end-to-end in mock mode.
