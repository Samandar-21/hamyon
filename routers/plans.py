from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Optional
from pydantic import BaseModel, Field
from datetime import date

from db import get_db, IS_POSTGRES

router = APIRouter(prefix="/api/plans", tags=["Plans"])

# ---------- Pydantic models ----------
class GoalBase(BaseModel):
    name: str = Field(..., example="Mashina uchun jamg‘arma")
    category: str = Field(..., example="Avtomobil")
    icon: str = Field(..., example="car")
    target_amount: float = Field(..., gt=0, example=5000000)
    initial_amount: float = Field(0, ge=0, example=0)
    start_date: date
    end_date: date
    note: Optional[str] = None

class GoalCreate(GoalBase):
    pass

class GoalUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    icon: Optional[str] = None
    target_amount: Optional[float] = None
    initial_amount: Optional[float] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    note: Optional[str] = None

class GoalResponse(GoalBase):
    id: int
    user_id: str
    created_at: str
    updated_at: str

# ---------- Helper ----------
def _execute(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur

# ---------- Endpoints ----------
@router.get("/overview", response_model=dict)
def get_overview(user_id: str = Query(..., alias="user_id")):
    """Umumiy oylik budjet, sarflangan, qolgan summa va progress."""
    with get_db() as conn:
        # Budjet summary (monthly)
        cur = _execute(conn,
            "SELECT IFNULL(SUM(limit_amount),0) FROM budgets WHERE user_id=? AND period='monthly'", (user_id,))
        total = cur.fetchone()[0]
        cur = _execute(conn,
            "SELECT IFNULL(SUM(spent_amount),0) FROM budget_categories bc JOIN budgets b ON bc.budget_id=b.id WHERE b.user_id=? AND b.period='monthly'", (user_id,))
        spent = cur.fetchone()[0]
        remaining = max(total - spent, 0)
        progress = (spent / total * 100) if total else 0
        return {
            "monthly_budget": total,
            "spent": spent,
            "remaining": remaining,
            "progress": round(progress, 2),
        }

@router.post("/goals", response_model=GoalResponse)
def create_goal(goal: GoalCreate, user_id: str = Query(..., alias="user_id")):
    with get_db() as conn:
        cur = _execute(conn,
            "INSERT INTO savings_goals (user_id, name, category, icon, target_amount, initial_amount, start_date, end_date, note) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (user_id, goal.name, goal.category, goal.icon, goal.target_amount, goal.initial_amount, goal.start_date.isoformat(), goal.end_date.isoformat(), goal.note),)
        goal_id = cur.lastrowid
        conn.commit()
        cur = _execute(conn, "SELECT * FROM savings_goals WHERE id=?", (goal_id,))
        row = cur.fetchone()
        return GoalResponse(**row)

@router.patch("/goals/{goal_id}", response_model=GoalResponse)
def update_goal(goal_id: int, payload: GoalUpdate, user_id: str = Query(..., alias="user_id")):
    fields = []
    values = []
    for field, val in payload.dict(exclude_unset=True).items():
        fields.append(f"{field}=?")
        values.append(val)
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")
    values.append(goal_id)
    with get_db() as conn:
        sql = f"UPDATE savings_goals SET {', '.join(fields)}, updated_at=CURRENT_TIMESTAMP WHERE id=?"
        _execute(conn, sql, tuple(values))
        conn.commit()
        cur = _execute(conn, "SELECT * FROM savings_goals WHERE id=?", (goal_id,))
        row = cur.fetchone()
        return GoalResponse(**row)

@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, user_id: str = Query(..., alias="user_id")):
    with get_db() as conn:
        _execute(conn, "DELETE FROM savings_goals WHERE id=? AND user_id=?", (goal_id, user_id))
        conn.commit()
    return {"detail": "Goal deleted"}

@router.post("/goals/{goal_id}/deposit")
def deposit(goal_id: int, amount: float = Query(..., gt=0), user_id: str = Query(..., alias="user_id")):
    with get_db() as conn:
        # Verify ownership
        cur = _execute(conn, "SELECT user_id FROM savings_goals WHERE id=?", (goal_id,))
        row = cur.fetchone()
        if not row or row[0] != user_id:
            raise HTTPException(status_code=404, detail="Goal not found")
        # Insert transaction
        _execute(conn,
            "INSERT INTO savings_transactions (goal_id, amount, type) VALUES (?,?,'deposit')",
            (goal_id, amount))
        # Update current amount
        _execute(conn,
            "UPDATE savings_goals SET initial_amount = initial_amount + ? WHERE id=?",
            (amount, goal_id))
        conn.commit()
    return {"detail": "Deposit added"}

@router.post("/goals/{goal_id}/withdraw")
def withdraw(goal_id: int, amount: float = Query(..., gt=0), user_id: str = Query(..., alias="user_id")):
    with get_db() as conn:
        cur = _execute(conn, "SELECT user_id, initial_amount FROM savings_goals WHERE id=?", (goal_id,))
        row = cur.fetchone()
        if not row or row[0] != user_id:
            raise HTTPException(status_code=404, detail="Goal not found")
        current = row[1]
        if amount > current:
            raise HTTPException(status_code=400, detail="Insufficient amount")
        _execute(conn,
            "INSERT INTO savings_transactions (goal_id, amount, type) VALUES (?,?,'withdraw')",
            (goal_id, amount))
        _execute(conn,
            "UPDATE savings_goals SET initial_amount = initial_amount - ? WHERE id=?",
            (amount, goal_id))
        conn.commit()
    return {"detail": "Withdrawal recorded"}

# Additional routers for budgets, debts, scheduled payments would follow similar pattern.
