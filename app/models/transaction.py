from sqlalchemy import Column, Integer, String, DateTime, Boolean, Text, Numeric, ForeignKey, JSON
from sqlalchemy.orm import relationship
from app.db.session import Base


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True)
    txn_id = Column(String(100), nullable=True)
    date = Column(String(20), nullable=True)
    merchant = Column(String(255), nullable=True)
    amount = Column(Numeric(14, 2), nullable=True)
    currency = Column(String(10), nullable=True)
    status = Column(String(20), nullable=True)
    category = Column(String(100), nullable=True)
    account_id = Column(String(100), nullable=True)
    notes = Column(Text, nullable=True)

    # Anomaly fields
    is_anomaly = Column(Boolean, default=False)
    anomaly_reason = Column(Text, nullable=True)

    # LLM fields
    llm_category = Column(String(100), nullable=True)
    llm_raw_response = Column(Text, nullable=True)
    llm_failed = Column(Boolean, default=False)

    job = relationship("Job", back_populates="transactions")


class JobSummary(Base):
    __tablename__ = "job_summaries"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, unique=True)
    total_spend_inr = Column(Numeric(16, 2), default=0)
    total_spend_usd = Column(Numeric(16, 2), default=0)
    top_merchants = Column(JSON, default=list)
    anomaly_count = Column(Integer, default=0)
    narrative = Column(Text, nullable=True)
    risk_level = Column(String(10), nullable=True)  # low/medium/high
    llm_failed = Column(Boolean, default=False)

    job = relationship("Job", back_populates="summary")
