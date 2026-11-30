# routers/debts.py
from fastapi import APIRouter, Query, HTTPException
from typing import List, Optional
from db import get_db

router = APIRouter(prefix="/api/debts", tags=["Debts"])

def _exec(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur

# Get all debts for a user
@router.get("/", response_model=List[dict])
def list_debts(user_id: str = Query(...)):
    with get_db() as conn:
        cur = _exec(conn, "SELECT * FROM debts WHERE user_id=?", (user_id,))
        rows = cur.fetchall()
        return [dict(r) for r in rows]

# Create a debt (given or taken)
@router.post("/", response_model=dict)
def create_debt(
    user_id: str = Query(...),
    person_name: str = Query(...),
    debt_type: str = Query(..., description="'given' or 'taken'"),
    amount: float = Query(..., gt=0),
    taken_at: str = Query(...),
    due_date: str = Query(...),
    note: Optional[str] = None,
):
    if debt_type not in {"given", "taken"}:
        raise HTTPException(status_code=400, detail="Invalid debt_type")
    with get_db() as conn:
        cur = _exec(conn,
            "INSERT INTO debts (user_id, person_name, debt_type, amount, taken_at, due_date, note) VALUES (?,?,?,?,?,?,?)",
            (user_id, person_name, debt_type, amount, taken_at, due_date, note),
        )
        conn.commit()
        debt_id = cur.lastrowid
        cur = _exec(conn, "SELECT * FROM debts WHERE id=?", (debt_id,))
        return dict(cur.fetchone())

# Repay part of a debt (creates payment record, updates remaining amount)
@router.post("/{debt_id}/repay", response_model=dict)
def repay_debt(
    debt_id: int,
    amount: float = Query(..., gt=0),
    user_id: str = Query(...),
):
    with get_db() as conn:
        # verify ownership
        cur = _exec(conn, "SELECT user_id, amount FROM debts WHERE id=?", (debt_id,))
        row = cur.fetchone()
        if not row or row[0] != user_id:
            raise HTTPException(status_code=404, detail="Debt not found")
        original = row[1]
        # Insert payment record
        _exec(conn, "INSERT INTO debt_payments (debt_id, amount, paid_at) VALUES (?,?,CURRENT_DATE)", (debt_id, amount))
        # Update remaining amount (store as amount - sum(payments))
        # For simplicity, we reduce the principal directly
        new_amount = max(original - amount, 0)
        _exec(conn, "UPDATE debts SET amount=? WHERE id=?", (new_amount, debt_id))
        conn.commit()
        cur = _exec(conn, "SELECT * FROM debts WHERE id=?", (debt_id,))
        return dict(cur.fetchone())

# Delete a debt
@router.delete("/{debt_id}")
def delete_debt(debt_id: int, user_id: str = Query(...)):
    with get_db() as conn:
        cur = _exec(conn, "SELECT user_id FROM debts WHERE id=?", (debt_id,))
        row = cur.fetchone()
        if not row or row[0] != user_id:
            raise HTTPException(status_code=404, detail="Debt not found")
        _exec(conn, "DELETE FROM debt_payments WHERE debt_id=?", (debt_id,))
        _exec(conn, "DELETE FROM debts WHERE id=?", (debt_id,))
        conn.commit()
    return {"detail": "Debt deleted"}
