# MediFlow AI

AI-powered medicine supply intelligence platform that predicts medicine shortages before stock runs out, identifies surplus across healthcare facilities, proposes donor-safe transfers for authorized staff approval, plans pack-rounded procurement, and provides plain-language explanations.

## Architecture

- **Frontend**: React + Vite + Tailwind CSS v4 + Recharts + Google Maps (`@vis.gl/react-google-maps`) — hosted on **Vercel** (`frontend/vercel.json`)
- **Backend**: Python 3.12 + FastAPI + PyMongo (`AsyncMongoClient`) + Pandas / NumPy / XGBoost + Google GenAI SDK — hosted on **Render** (`render.yaml`)
- **Database**: **MongoDB Atlas** (replica set required for ACID transfer transactions)

## Project Structure

```text
MediFlow AI/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── models/
│   │   ├── schemas/
│   │   └── services/
│   ├── scripts/
│   │   └── seed.py
│   ├── tests/
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   ├── .env.example
│   ├── vercel.json
│   └── package.json
├── docs/
│   ├── DEMO.md
│   └── samples/
├── render.yaml
└── README.md
```

## Local Development

### Prerequisites

- Python 3.12+
- Node.js 20+ and npm
- MongoDB Atlas connection string (replica set)

### 1. Environment Variables

Copy `.env.example` to `.env` in both `backend/` and `frontend/`, and fill in your local values:

- **`backend/.env`**:
  - `MONGODB_URI` — MongoDB Atlas SRV URI
  - `DB_NAME` — `mediflow_ai`
  - `JWT_SECRET` — random 32+ character signing key
  - `GEMINI_API_KEY` — optional; template fallback runs automatically if blank
  - `GEMINI_MODEL` — `gemini-2.5-flash`
  - `FRONTEND_ORIGIN` — `http://localhost:5173`
  - `FRONTEND_ORIGIN_REGEX` — optional regex for preview origins
- **`frontend/.env`**:
  - `VITE_API_URL` — `http://localhost:8000`
  - `VITE_GOOGLE_MAPS_API_KEY` — optional; facility & route list fallback renders if blank

### 2. Run Backend (FastAPI)

```powershell
cd backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Verify health check at `http://localhost:8000/health`.

### 3. Run Frontend (React + Vite)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

### 4. Seed Demo or Acceptance Data

```powershell
cd backend
# Demo scenario (8 facilities, 30 medicines, 18 months daily consumption)
.\venv\Scripts\python.exe scripts/seed.py --scenario demo --confirm-reset

# PRD acceptance scenario (Facilities A, B, C and Medicine X)
.\venv\Scripts\python.exe scripts/seed.py --scenario acceptance --confirm-reset
```

Demo accounts (password `DemoPass123!`):
- **District Supply Officer**: `officer@mediflow.ai`
- **Facility Pharmacist**: `pharmacist@mediflow.ai`
- **Admin**: `admin@mediflow.ai`

### 5. Run Tests & Checks

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest -v

cd ..\frontend
npm run lint
npm run build
```

---

## Production Deployment (MongoDB Atlas + Render + Vercel)

### Step 1 — MongoDB Atlas
1. Create a free M0 (or dedicated) cluster in MongoDB Atlas (replica set enabled by default for multi-document transfer transactions).
2. Create a database user with read/write access to `mediflow_ai`.
3. In **Network Access**, allow your Render egress IPs (or `0.0.0.0/0` if using dynamic Render free-tier IPs) and copy the `mongodb+srv://...` connection string.

### Step 2 — Backend on Render (`render.yaml`)
1. Connect this GitHub repository in Render (**New → Blueprint** using `render.yaml`, or **New → Web Service** with Root Directory `backend`).
2. Confirm build/start/health settings:
   - **Root Directory**: `backend`
   - **Build Command**: `pip install --upgrade pip && pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path**: `/health`
3. Set Render environment variables:
   - `MONGODB_URI` = your Atlas SRV connection string
   - `DB_NAME` = `mediflow_ai`
   - `JWT_SECRET` = strong random secret (or Render `generateValue`)
   - `JWT_ALGORITHM` = `HS256`
   - `JWT_EXPIRE_MINUTES` = `480`
   - `GEMINI_API_KEY` = optional Gemini API key
   - `GEMINI_MODEL` = `gemini-2.5-flash`
   - `FRONTEND_ORIGIN` = your Vercel URL (comma-separated if multiple, e.g. `https://your-app.vercel.app`)
   - `FRONTEND_ORIGIN_REGEX` = optional regex for Vercel preview URLs (e.g. `https://.*\.vercel\.app`)
4. Once deployed, verify `GET https://<your-render-service>.onrender.com/health` returns `"status": "ok"` and `"database": {"status": "connected"}`.
5. Seed the production database once via Render Shell (or locally pointing `MONGODB_URI` to Atlas):
   `python scripts/seed.py --scenario demo --confirm-reset`

### Step 3 — Frontend on Vercel (`frontend/vercel.json`)
1. Import the repository in Vercel and set **Root Directory** to `frontend` (Framework Preset: **Vite**, Build Command: `npm run build`, Output Directory: `dist`).
2. `frontend/vercel.json` is included so React Router paths (`/inventory`, `/transfers`, `/procurement`, `/map`, `/medicines/...`) rewrite cleanly to `/index.html`.
3. Set Vercel environment variables:
   - `VITE_API_URL` = `https://<your-render-service>.onrender.com` (no trailing slash)
   - `VITE_GOOGLE_MAPS_API_KEY` = optional browser Maps JavaScript API key
4. In Google Cloud Console, restrict `VITE_GOOGLE_MAPS_API_KEY` by **HTTP referrer** to `https://<your-app>.vercel.app/*` (and `http://localhost:5173/*` if testing locally), and restrict API access to **Maps JavaScript API** only.
5. Update `FRONTEND_ORIGIN` on Render with your final Vercel URL (`https://<your-app>.vercel.app`) and redeploy/restart Render if needed.

## Demo Script

See [docs/DEMO.md](docs/DEMO.md) for a timed 3-minute walkthrough script.
