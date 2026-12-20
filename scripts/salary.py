"""Format explicitly disclosed compensation, without currency or period assumptions."""
from decimal import Decimal, InvalidOperation
import re

PERIODS = {
    "year":"year", "yearly":"year", "annual":"year", "annually":"year", "per-year":"year",
    "per-year-salary":"year", "month":"month", "monthly":"month", "per-month":"month",
    "per-month-salary":"month", "hour":"hour", "hourly":"hour", "per-hour":"hour",
    "per-hour-wage":"hour", "per-hour-salary":"hour", "day":"day", "daily":"day",
    "per-day":"day", "per-day-salary":"day", "week":"week", "weekly":"week", "per-week":"week",
    "per-week-salary":"week",
}

def amount(value):
    if isinstance(value,bool) or value is None:
        return None
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0 or number > Decimal("1000000000000"):
            return None
        if number < Decimal("0.01"):
            return None
        return number
    except (InvalidOperation, ValueError):
        return None

def format_range(low, high, currency, period):
    currency = str(currency or "").strip().upper()
    period = PERIODS.get(str(period or "").strip().lower())
    if not re.fullmatch(r"[A-Z]{3}", currency) or not period:
        return ""
    lo, hi = amount(low), amount(high)
    if lo is not None and hi is not None and lo > hi:
        return ""
    prefix = "₹" if currency == "INR" else currency+" "
    def fmt(n):
        return f"{n:,.2f}".rstrip("0").rstrip(".")
    if lo is not None and hi is not None:
        text = prefix+fmt(lo)
        if hi != lo:
            text += "–"+prefix+fmt(hi)
    elif lo is not None:
        text = "From "+prefix+fmt(lo)
    elif hi is not None:
        text = "Up to "+prefix+fmt(hi)
    else:
        return ""
    return text+"/"+period

def lever_salary(row):
    value = row.get("salaryRange")
    if not isinstance(value,dict):
        return ""
    return format_range(value.get("min"),value.get("max"),value.get("currency"),value.get("interval"))

def jobicy_salary(row):
    if row.get("salaryMin") is not None or row.get("salaryMax") is not None:
        return format_range(row.get("salaryMin"),row.get("salaryMax"),row.get("salaryCurrency"),row.get("salaryPeriod"))
    return format_range(row.get("annualSalaryMin"),row.get("annualSalaryMax"),row.get("salaryCurrency"),"year")
