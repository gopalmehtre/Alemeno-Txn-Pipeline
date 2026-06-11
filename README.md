# AI-Powered Transaction Processing Pipeline

Backend + DevOps internship assignment — Alemeno

## Overview

A production-style async backend that ingests dirty CSV transaction data, cleans it, detects anomalies, classifies merchants via Gemini LLM, and returns structured reports via a polling REST API.

**Stack:** FastAPI · PostgreSQL · Redis · Celery · Gemini 1.5 Flash · Docker Compose

---

## Architecture

```
Client
  │
  ▼
FastAPI (port 8000)
  │
  ├── PostgreSQL  (jobs, transactions, job_summaries)
  │
  └── Redis Queue
         │
         ▼
     Celery Worker
         │
         ├── a) Data Cleaning       (dates, amounts, dedup)
         ├── b) Anomaly Detection   (3x median, currency mismatch)
         ├── c) LLM Classification  (batch → Gemini)
         └── d) LLM Summary         (narrative + risk_level)
```

---

## Quickstart

### 1. Prerequisites
- Docker + Docker Compose installed
- A free [Gemini API key](https://aistudio.google.com/app/apikey)

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=your_key_here
```

### 3. Start the entire system

```bash
docker compose up --build
```

This starts: FastAPI API, PostgreSQL, Redis, and Celery worker.  
API available at `http://localhost:8000`

---

## API Reference

### Upload CSV
```bash
curl -X POST http://localhost:8000/jobs/upload \
  -F "file=@transactions.csv"
```
Response:
```json
{"job_id": 1, "status": "pending"}
```

### Check Status
```bash
curl http://localhost:8000/jobs/1/status
```
Response (completed):
```json
{
  "job_id": 1,
  "status": "completed",
  "row_count_raw": 35,
  "row_count_clean": 34,
  "summary": {
    "total_spend_inr": 95420.0,
    "total_spend_usd": 360.0,
    "anomaly_count": 3,
    "risk_level": "medium",
    "top_merchants": ["Swiggy", "Amazon", "IRCTC"],
    "narrative": "Most spending concentrated on food delivery..."
  }
}
```

### Get Full Results
```bash
curl http://localhost:8000/jobs/1/results
```
Response:
```json
{
  "job_id": 1,
  "status": "completed",
  "cleaned_transactions": [...],
  "anomalies": [...],
  "category_breakdown": {"Food": 1820.0, "Shopping": 8300.0, ...},
  "summary": {...}
}
```

### List All Jobs
```bash
curl http://localhost:8000/jobs
curl "http://localhost:8000/jobs?status=completed"
```

### Health Check
```bash
curl http://localhost:8000/health
```

---

## Processing Pipeline

| Step | What happens |
|------|-------------|
| **a) Data Cleaning** | Normalize dates → ISO 8601, strip `$` from amounts, uppercase status/currency, fill missing categories with `Uncategorised`, remove exact duplicate rows |
| **b) Anomaly Detection** | Flag amount > 3× account median; flag USD transactions with domestic-only merchants (Swiggy, Ola, IRCTC) |
| **c) LLM Classification** | Batch-call Gemini to classify uncategorised merchants into: Food, Shopping, Travel, Transport, Utilities, Cash Withdrawal, Entertainment, Other |
| **d) LLM Summary** | Single Gemini call → JSON with `risk_level` (low/medium/high) and 2-3 sentence narrative |
| **e) Retry Logic** | 3 retries with exponential backoff (2s → 4s → 8s); on total failure marks `llm_failed=true`, job continues |

---

## Data Model

```
Job
  id, filename, status, row_count_raw, row_count_clean
  created_at, completed_at, error_message

Transaction
  id, job_id (FK), txn_id, date, merchant, amount, currency
  status, category, account_id, notes
  is_anomaly, anomaly_reason
  llm_category, llm_raw_response, llm_failed

JobSummary
  id, job_id (FK), total_spend_inr, total_spend_usd
  top_merchants (JSON), anomaly_count, narrative, risk_level
```

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `GEMINI_API_KEY` | — | **Required.** Your Gemini API key |
| `POSTGRES_USER` | `txnuser` | PostgreSQL username |
| `POSTGRES_PASSWORD` | `txnpass` | PostgreSQL password |
| `POSTGRES_DB` | `txndb` | PostgreSQL database name |

---

## Project Structure

```
txn-pipeline/
├── app/
│   ├── api/routes/jobs.py     # All REST endpoints
│   ├── core/config.py         # Settings (pydantic-settings)
│   ├── db/session.py          # Async SQLAlchemy engine
│   ├── models/                # SQLAlchemy ORM models
│   │   ├── job.py
│   │   └── transaction.py
│   ├── schemas/job.py         # Pydantic response schemas
│   ├── services/
│   │   ├── cleaner.py         # Data cleaning + anomaly detection
│   │   └── llm.py             # Gemini integration + retry logic
│   ├── worker/
│   │   ├── celery_app.py      # Celery configuration
│   │   └── tasks.py           # process_csv_job task
│   └── main.py                # FastAPI app + lifespan
├── transactions.csv            # Sample dirty dataset
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
└── .env.example
```

---

## Scalability Notes (for the video review)

**Where it breaks at 100× traffic:**
- Single Celery worker → worker concurrency becomes the bottleneck
- PostgreSQL connection pool exhaustion under high write load
- Gemini API rate limits (free tier: 15 req/min)
- Single Redis instance as SPOF

**Next iteration for enterprise scale:**
- Horizontal Celery workers behind a load balancer; `--autoscale=10,2`
- PgBouncer connection pooler in front of PostgreSQL
- Kafka instead of Redis for durable, replayable job queues
- Read replicas + caching layer (Redis) for the results endpoints
- Kubernetes with HPA for worker autoscaling
- LLM request batching + caching identical merchant → category results
