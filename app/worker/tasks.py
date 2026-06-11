import logging
import os
from datetime import datetime, timezone
from collections import Counter

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.worker.celery_app import celery_app
from app.core.config import settings
from app.services.cleaner import clean_rows, detect_anomalies
from app.services.llm import classify_merchants_batch, generate_summary

logger = logging.getLogger(__name__)

# Use sync SQLAlchemy in Celery worker (no asyncio)
sync_engine = create_engine(settings.SYNC_DATABASE_URL)
SyncSession = sessionmaker(bind=sync_engine)


def get_session() -> Session:
    return SyncSession()


@celery_app.task(bind=True, name="process_csv_job")
def process_csv_job(self, job_id: int, filepath: str):
    from app.models.job import Job
    from app.models.transaction import Transaction, JobSummary

    db = get_session()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            logger.error(f"Job {job_id} not found")
            return

        # ── Mark as processing ──────────────────────────────────────────
        job.status = "processing"
        db.commit()

        # ── Read CSV ────────────────────────────────────────────────────
        with open(filepath, "r", encoding="utf-8-sig") as f:
            content = f.read()

        # ── Step a: Data Cleaning ───────────────────────────────────────
        rows, raw_count = clean_rows(content)
        job.row_count_raw = raw_count

        # ── Step b: Anomaly Detection ───────────────────────────────────
        rows = detect_anomalies(rows)

        # ── Step c: LLM Classification ──────────────────────────────────
        # Collect merchants without a real category
        uncategorised_merchants = [
            r["merchant"] for r in rows
            if r.get("category") in ("Uncategorised", "", None) and r.get("merchant")
        ]

        llm_mapping: dict = {}
        llm_batch_failed = False

        if uncategorised_merchants:
            try:
                llm_mapping = classify_merchants_batch(uncategorised_merchants)
            except Exception as e:
                logger.warning(f"LLM classification failed after retries: {e}")
                llm_batch_failed = True

        # Assign categories
        for row in rows:
            merchant = row.get("merchant", "")
            if row.get("category") in ("Uncategorised", "", None):
                if merchant in llm_mapping:
                    row["llm_category"] = llm_mapping[merchant]
                    row["category"] = llm_mapping[merchant]
                    row["llm_failed"] = False
                else:
                    row["llm_category"] = None
                    row["llm_failed"] = llm_batch_failed

        # ── Persist transactions ────────────────────────────────────────
        db.query(Transaction).filter(Transaction.job_id == job_id).delete()
        for row in rows:
            t = Transaction(
                job_id=job_id,
                txn_id=row.get("txn_id") or None,
                date=row.get("date") or None,
                merchant=row.get("merchant") or None,
                amount=row.get("amount"),
                currency=row.get("currency") or None,
                status=row.get("status") or None,
                category=row.get("category") or "Uncategorised",
                account_id=row.get("account_id") or None,
                notes=row.get("notes") or None,
                is_anomaly=row.get("is_anomaly", False),
                anomaly_reason=row.get("anomaly_reason"),
                llm_category=row.get("llm_category"),
                llm_failed=row.get("llm_failed", False),
            )
            db.add(t)
        db.commit()

        # ── Step d: LLM Narrative Summary ──────────────────────────────
        total_inr = sum(
            float(r["amount"] or 0) for r in rows
            if r.get("currency") == "INR" and r.get("amount")
        )
        total_usd = sum(
            float(r["amount"] or 0) for r in rows
            if r.get("currency") == "USD" and r.get("amount")
        )
        anomaly_count = sum(1 for r in rows if r.get("is_anomaly"))
        merchant_counter = Counter(r["merchant"] for r in rows if r.get("merchant"))
        top_merchants = [m for m, _ in merchant_counter.most_common(3)]
        cat_breakdown = {}
        for r in rows:
            cat = r.get("category") or "Uncategorised"
            amt = float(r.get("amount") or 0)
            cat_breakdown[cat] = cat_breakdown.get(cat, 0) + amt

        stats = {
            "total_inr": round(total_inr, 2),
            "total_usd": round(total_usd, 2),
            "top_merchants": top_merchants,
            "anomaly_count": anomaly_count,
            "category_breakdown": {k: round(v, 2) for k, v in cat_breakdown.items()},
            "total_transactions": len(rows),
        }

        summary_llm_failed = False
        narrative_data = {"risk_level": "medium", "narrative": "Summary unavailable."}
        try:
            narrative_data = generate_summary(stats)
        except Exception as e:
            logger.warning(f"LLM summary generation failed after retries: {e}")
            summary_llm_failed = True

        # Upsert JobSummary
        existing_summary = db.query(JobSummary).filter(JobSummary.job_id == job_id).first()
        if existing_summary:
            db.delete(existing_summary)
            db.commit()

        job_summary = JobSummary(
            job_id=job_id,
            total_spend_inr=total_inr,
            total_spend_usd=total_usd,
            top_merchants=top_merchants,
            anomaly_count=anomaly_count,
            narrative=narrative_data.get("narrative"),
            risk_level=narrative_data.get("risk_level", "medium"),
            llm_failed=summary_llm_failed,
        )
        db.add(job_summary)

        # ── Finalize ────────────────────────────────────────────────────
        job.status = "completed"
        job.row_count_clean = len(rows)
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
        logger.info(f"Job {job_id} completed. {len(rows)} transactions processed.")

    except Exception as e:
        logger.exception(f"Job {job_id} failed: {e}")
        try:
            job = db.query(Job).filter(Job.id == job_id).first()
            if job:
                job.status = "failed"
                job.error_message = str(e)
                db.commit()
        except Exception:
            pass
        raise
    finally:
        db.close()
        # Cleanup uploaded file
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
        except Exception:
            pass
