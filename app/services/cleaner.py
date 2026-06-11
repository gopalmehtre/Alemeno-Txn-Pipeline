import csv
import io
import re
from datetime import datetime
from typing import List, Dict, Any, Tuple
from statistics import median


# Assignment specifies these three explicitly; Zomato also appears with USD in the data
DOMESTIC_ONLY_MERCHANTS = {"swiggy", "ola", "irctc", "zomato"}


def parse_date(raw: str) -> str:
    """Normalize DD-MM-YYYY, YYYY/MM/DD, YYYY-MM-DD → ISO 8601 YYYY-MM-DD."""
    if not raw or not raw.strip():
        return ""
    raw = raw.strip()
    formats = [
        "%d-%m-%Y",     # 17-02-2024
        "%Y/%m/%d",     # 2024/02/05
        "%Y-%m-%d",     # 2024-07-15  (already ISO, still normalise)
        "%d/%m/%Y",
        "%m-%d-%Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw  # return as-is if still unparseable


def clean_amount(raw: str) -> float | None:
    """Strip $ and any other non-numeric chars, return float."""
    if raw is None or str(raw).strip() == "":
        return None
    cleaned = re.sub(r"[^\d.]", "", str(raw).strip())
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


def clean_rows(raw_csv_content: str) -> Tuple[List[Dict[str, Any]], int]:
    """
    Parse and clean the CSV.
    Returns (cleaned_rows, raw_row_count).
    """
    reader = csv.DictReader(io.StringIO(raw_csv_content))
    rows = list(reader)
    raw_count = len(rows)

    cleaned: List[Dict[str, Any]] = []
    seen_exact: set = set()

    for row in rows:
        # Normalize keys
        row = {k.strip().lower(): (v.strip() if v else "") for k, v in row.items()}

        # Clean fields
        row["date"]       = parse_date(row.get("date", ""))
        row["amount"]     = clean_amount(row.get("amount", ""))
        row["currency"]   = (row.get("currency") or "INR").upper().strip()
        row["status"]     = (row.get("status") or "").upper().strip()
        row["merchant"]   = (row.get("merchant") or "").strip()
        row["account_id"] = (row.get("account_id") or "").strip()
        row["txn_id"]     = (row.get("txn_id") or "").strip()
        row["notes"]      = (row.get("notes") or "").strip()
        # Keep original category if present; blank → Uncategorised (LLM will classify)
        raw_cat = (row.get("category") or "").strip()
        row["category"]   = raw_cat if raw_cat else "Uncategorised"

        # Exact duplicate removal (all core fields must match)
        dedup_key = (
            row["txn_id"],
            row["date"],
            str(row["amount"]),
            row["merchant"],
            row["currency"],
            row["account_id"],
        )
        if dedup_key in seen_exact:
            continue
        seen_exact.add(dedup_key)

        cleaned.append(row)

    return cleaned, raw_count


def detect_anomalies(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Flag two kinds of anomalies in-place:
      1. amount > 3× the account's median transaction amount
      2. USD currency used with a domestic-only Indian merchant
    """
    # Build per-account amount lists (exclude None)
    account_amounts: Dict[str, List[float]] = {}
    for row in rows:
        acct = row.get("account_id") or "unknown"
        amt  = row.get("amount")
        if amt is not None:
            account_amounts.setdefault(acct, []).append(float(amt))

    account_medians: Dict[str, float] = {
        acct: median(amounts)
        for acct, amounts in account_amounts.items()
        if amounts
    }

    for row in rows:
        row["is_anomaly"]    = False
        row["anomaly_reason"] = None

        amt      = row.get("amount")
        acct     = row.get("account_id") or "unknown"
        currency = (row.get("currency") or "").upper()
        merchant = (row.get("merchant") or "").lower().strip()

        # Rule 1: statistical outlier
        if amt is not None and acct in account_medians:
            med = account_medians[acct]
            if med > 0 and float(amt) > 3 * med:
                row["is_anomaly"]    = True
                row["anomaly_reason"] = (
                    f"Amount {amt} exceeds 3× account median "
                    f"({med:.2f}) for {acct}"
                )

        # Rule 2: USD with domestic-only merchant
        if not row["is_anomaly"] and currency == "USD":
            for dm in DOMESTIC_ONLY_MERCHANTS:
                if dm in merchant:
                    row["is_anomaly"]    = True
                    row["anomaly_reason"] = (
                        f"USD transaction with domestic-only merchant "
                        f"'{row['merchant']}'"
                    )
                    break

    return rows
