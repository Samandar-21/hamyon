# routers/budgets.py
from fastapi import APIRouter, Query, HTTPException
from typing import List, Optional
from datetime import date
from db import get_db

router = APIRouter(prefix="/api/budgets", tags=["Budgets"])

def _exec(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur

# Create a new budget (daily/weekly/monthly)
@router.post("/", response_model=dict)
def create_budget(
    period: str = Query(..., description="daily|weekly|monthly"),
    total_amount: float = Query(..., gt=0),
    user_id: str = Query(...),
):
    if period not in {"daily", "weekly", "monthly"}:
        raise HTTPException(status_code=400, detail="Invalid period")
    with get_db() as conn:
        cur = _exec(conn,
            "INSERT INTO budgets (user_id, period, total_amount, remaining_amount) VALUES (?,?,?,?)",
            (user_id, period, total_amount, total_amount),
        )
        conn.commit()
        budget_id = cur.lastrowid
        cur = _exec(conn, "SELECT * FROM budgets WHERE id=?", (budget_id,))
        return dict(cur.fetchone())

# Update budget total (and recompute remaining)
@router.patch("/{budget_id}")
def update_budget(
    budget_id: int,
    total_amount: Optional[float] = None,
    user_id: str = Query(...),
):
    with get_db() as conn:
        # verify ownership
        cur = _exec(conn, "SELECT user_id, remaining_amount FROM budgets WHERE id=?", (budget_id,))
        row = cur.fetchone()
        if not row or row[0] != user_id:
            raise HTTPException(status_code=404, detail="Budget not found")
        if total_amount is not None:
            # adjust remaining proportionally
            used = row[1]  # remaining_amount
            new_remaining = total_amount - (row[1] - used)
            _exec(conn, "UPDATE budgets SET total_amount=?, remaining_amount=? WHERE id=?",
                (total_amount, new_remaining, budget_id))
        conn.commit()
        cur = _exec(conn, "SELECT * FROM budgets WHERE id=?", (budget_id,))
        return dict(cur.fetchone())

# Get all budgets for a user
@router.get("/", response_model=List[dict])
def list_budgets(user_id: str = Query(...)):
    with get_db() as conn:
        cur = _exec(conn, "SELECT * FROM budgets WHERE user_id=?", (user_id,))
        rows = cur.fetchall()
        return [dict(r) for r in rows]

# Add / update budget categories (limits)
@router.post("/{budget_id}/categories", response_model=dict)
def add_category(
    budget_id: int,
    category: str = Query(...),
    limit_amount: float = Query(..., gt=0),
    user_id: str = Query(...),
):
    with get_db() as conn:
        # verify budget belongs to user
        cur = _exec(conn, "SELECT user_id FROM budgets WHERE id=?", (budget_id,))
        if not cur.fetchone() or cur.fetchone()[0] != user_id:
            raise HTTPException(status_code=404, detail="Budget not found")
        # upsert category
        _exec(conn,
            "INSERT INTO budget_categories (budget_id, category, limit_amount, spent_amount) VALUES (?,?,?,0) "
            "ON CONFLICT(budget_id, category) DO UPDATE SET limit_amount=excluded.limit_amount",
            (budget_id, category, limit_amount),
        )
        conn.commit()
        cur = _exec(conn, "SELECT * FROM budget_categories WHERE budget_id=? AND category=?", (budget_id, category))
        return dict(cur.fetchone())

# Get categories for a budget
@router.get("/{budget_id}/categories", response_model=List[dict])
def list_categories(budget_id: int, user_id: str = Query(...)):
    with get_db() as conn:
        cur = _exec(conn, "SELECT user_id FROM budgets WHERE id=?", (budget_id,))
        if not cur.fetchone() or cur.fetchone()[0] != user_id:
            raise HTTPException(status_code=404, detail="Budget not found")
        cur = _exec(conn, "SELECT * FROM budget_categories WHERE budget_id=?", (budget_id,))
        rows = cur.fetchall()
        return [dict(r) for r in rows]
