# MediFlow AI

AI-powered medicine supply intelligence platform that predicts medicine shortages before stock runs out, identifies surplus across healthcare facilities, proposes safe transfers for authorized staff approval, and provides plain-language explanations.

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
│   ├── tests/
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   ├── .env.example
│   └── package.json
├── docs/
└── README.md
```

## Prerequisites

- Python 3.12+
- Node.js 20+ and npm
- MongoDB Atlas connection string (or local MongoDB)

## Environment Setup

1. Copy the environment templates and fill in the secret values:
   - `backend/.env` from `backend/.env.example`
   - `frontend/.env` from `frontend/.env.example`

## Run Commands

### Backend (FastAPI)

```powershell
cd backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Verify the health endpoint at [http://localhost:8000/health](http://localhost:8000/health).

### Frontend (React + Vite)

```powershell
cd frontend
npm run dev
```

Open [http://localhost:5173](http://localhost:5173) in your browser.

### Backend Tests

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest
```

### Database Seeding

Requires `MONGODB_URI` to be configured in `backend/.env`.

```powershell
cd backend
# Demo scenario (8 facilities, 30 medicines, 18 months consumption)
.\venv\Scripts\python.exe scripts/seed.py --scenario demo --confirm-reset

# PRD acceptance test scenario (Facilities A, B, C and Medicine X)
.\venv\Scripts\python.exe scripts/seed.py --scenario acceptance --confirm-reset
```
