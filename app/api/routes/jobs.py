import os
import uuid
import logging
from typing import Optional
from datetime import datetime, timezone

from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db
from app.models.job import Job
from app.models.transaction import Transaction, JobSummary
from app.schemas.job import JobStatusResponse, JobListItem, JobResultsResponse, TransactionOut
from app.core.config import settings

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)


@router.post("/upload")
async def upload_csv(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Accept CSV upload, create Job, enqueue processing."""
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are accepted.")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    # Validate it looks like a CSV
    try:
        decoded = content.decode("utf-8-sig")
        first_line = decoded.splitlines()[0] if decoded.splitlines() else ""
        if "," not in first_line:
            raise HTTPException(status_code=400, detail="File does not appear to be a valid CSV.")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded.")

    # Save to disk
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}_{file.filename}"
    filepath = os.path.join(settings.UPLOAD_DIR, safe_name)
    with open(filepath, "wb") as f:
        f.write(content)

    # Create Job record
    job = Job(filename=file.filename, status="pending")
    db.add(job)
    await db.commit()
    await db.refresh(job)

    # Enqueue Celery task
    from app.worker.tasks import process_csv_job
    process_csv_job.delay(job.id, filepath)

    return {"job_id": job.id, "status": job.status}


@router.get("", response_model=list[JobListItem])
async def list_jobs(
    status: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """List all jobs, optionally filtered by status."""
    stmt = select(Job).order_by(Job.created_at.desc())
    if status:
        stmt = stmt.where(Job.status == status)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{job_id}/status", response_model=JobStatusResponse)
async def get_job_status(job_id: int, db: AsyncSession = Depends(get_db)):
    """Return job status; if completed, include high-level summary stats."""
    result = await db.execute(select(Job).where(Job.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    response = JobStatusResponse(
        job_id=job.id,
        status=job.status,
        filename=job.filename,
        row_count_raw=job.row_count_raw,
        row_count_clean=job.row_count_clean,
        created_at=job.created_at,
        completed_at=job.completed_at,
        error_message=job.error_message,
    )

    if job.status == "completed":
        summary_result = await db.execute(
            select(JobSummary).where(JobSummary.job_id == job_id)
        )
        summary = summary_result.scalar_one_or_none()
        if summary:
            response.summary = {
                "total_spend_inr": float(summary.total_spend_inr or 0),
                "total_spend_usd": float(summary.total_spend_usd or 0),
                "anomaly_count": summary.anomaly_count,
                "risk_level": summary.risk_level,
                "top_merchants": summary.top_merchants,
                "narrative": summary.narrative,
            }

    return response


@router.get("/{job_id}/results", response_model=JobResultsResponse)
async def get_job_results(job_id: int, db: AsyncSession = Depends(get_db)):
    """Return full results: cleaned transactions, anomalies, breakdown, summary."""
    result = await db.execute(select(Job).where(Job.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    if job.status not in ("completed", "failed"):
        raise HTTPException(
            status_code=202,
            detail=f"Job is still {job.status}. Poll /jobs/{job_id}/status."
        )

    txn_result = await db.execute(
        select(Transaction).where(Transaction.job_id == job_id)
    )
    transactions = txn_result.scalars().all()

    anomalies = [t for t in transactions if t.is_anomaly]

    # Category breakdown
    cat_breakdown: dict = {}
    for t in transactions:
        cat = t.category or "Uncategorised"
        cat_breakdown[cat] = cat_breakdown.get(cat, 0) + float(t.amount or 0)
    cat_breakdown = {k: round(v, 2) for k, v in cat_breakdown.items()}

    # Summary
    summary_result = await db.execute(
        select(JobSummary).where(JobSummary.job_id == job_id)
    )
    summary_obj = summary_result.scalar_one_or_none()
    summary_dict = None
    if summary_obj:
        summary_dict = {
            "total_spend_inr": float(summary_obj.total_spend_inr or 0),
            "total_spend_usd": float(summary_obj.total_spend_usd or 0),
            "top_merchants": summary_obj.top_merchants,
            "anomaly_count": summary_obj.anomaly_count,
            "narrative": summary_obj.narrative,
            "risk_level": summary_obj.risk_level,
        }

    return JobResultsResponse(
        job_id=job.id,
        status=job.status,
        cleaned_transactions=[TransactionOut.model_validate(t) for t in transactions],
        anomalies=[TransactionOut.model_validate(t) for t in anomalies],
        category_breakdown=cat_breakdown,
        summary=summary_dict,
    )
