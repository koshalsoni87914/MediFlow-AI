# MediFlow AI — 3-Minute Live Demo Script

**Goal**: Show how MediFlow AI predicts medicine shortages, identifies expiry waste, proposes donor-safe transfers, enforces atomic approvals, and plans procurement in plain language.

**Pre-demo check (30 sec before presenting)**:
1. Confirm `GET <API_URL>/health` returns `"status": "ok"` and `"database.status": "connected"`.
2. Database is seeded with `--scenario demo --confirm-reset` (or `--scenario acceptance --confirm-reset` for exact verification figures).
3. Open the app at your Vercel URL (or `http://localhost:5173`) on the `/login` page.

---

## 0:00 – 0:30 | Problem & Role-Based Sign-In
- **Screen**: `/login`
- **Say**: *"Healthcare facilities often run out of essential medicines while nearby sites hold unused stock about to expire. MediFlow AI gives district officers and pharmacists shared visibility and safe, explainable replenishment."*
- **Action**:
  1. Point out the live **API & DB Online** indicator and the 3 role-based demo buttons (`District Supply Officer`, `Facility Pharmacist`, `Admin`).
  2. Click **District Supply Officer** (`officer@mediflow.ai`) to sign in.

## 0:30 – 1:15 | Dashboard, Forecasting & Risk Engine
- **Screen**: `/` (Supply Dashboard) → `/medicines/:facilityId/:medicineId` (Medicine Detail)
- **Action**:
  1. Click **Run Analysis** at the top right; highlight the progress bar and completion summary showing how many pairs used the **28-day moving average baseline** vs. the **XGBoost challenger** (selected only where XGBoost beats baseline WAPE on the last 30 days, with out-of-stock days excluded from training).
  2. Highlight the top KPI cards: **Critical Shortages**, **Units at Expiry Risk**, and **Pending Approvals**.
  3. Click **Inspect** on the #1 ranked Critical item to open **Medicine Detail**:
     - Point out the **Plain-Language Risk Explanation** (facts-only JSON sent to Gemini, with strict numeric validation and template fallback).
     - Show the **Recharts** chart combining historical consumption and the 60-day forecast with the vertical **Today** and **Stockout** markers, plus the chosen model and both WAPE scores.

## 1:15 – 2:00 | Network Map & Atomic Transfer Workflow
- **Screen**: `/map` → `/transfers`
- **Action**:
  1. Open **Map** in the sidebar: show facility markers colored and labeled by highest risk (`Critical`, `High`, `Watch`, `OK`), click a marker for facility risk details, and show proposed transfer lines with quantity and distance (noting the automatic facility-list fallback if Maps is unconfigured).
  2. Open **Transfers**: show proposal cards explaining why donor stock is safe (`>= 7` days buffer over 30 days), shelf-life checks (`>= 14` days on arrival), cold-chain matching, and expiry-risk prioritization.
  3. Click **Approve** on a proposal as District Officer:
     - Note that approval runs inside an atomic PostgreSQL transaction on Supabase, revalidating donor stock and reserving those units so they cannot be allocated twice.
  4. Sign out and sign in as **Facility Pharmacist** (`pharmacist@mediflow.ai`):
     - Show role scoping: the pharmacist only sees their own facility in **Inventory** and linked transfers in **Transfers**, and can update stock, upload CSVs in **Data & Settings**, and **Confirm Dispatch / Receipt**.

## 2:00 – 2:40 | Procurement Plan & CSV Upload
- **Screen**: `/procurement` → `/data-settings`
- **Action**:
  1. Sign back in as **District Supply Officer** and open **Procurement**:
     - Show pack-rounded purchase quantities (`demand over lead time + 14 review days + safety stock − usable − incoming − approved transfers`), **Order now** badges for overdue dates, and click **Export CSV**.
     - Explain that approving or cancelling a transfer immediately recalculates the affected facility's procurement plan.
  2. Briefly open **Data & Settings** (or **Inventory**): mention idempotent CSV uploads with row-level validation errors and atomic stock updates.

## 2:40 – 3:00 | Wrap-Up
- **Say**: *"Every quantity and date in MediFlow AI is computed by deterministic, unit-tested Python modules—never hallucinated by an LLM—while Gemini turns verified JSON facts into plain-language explanations for supply staff."*
