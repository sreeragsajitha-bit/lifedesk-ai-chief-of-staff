"""SQLite bill tracking read and approved simulated payment helpers."""

from datetime import datetime, timezone
from typing import Any

import aiosqlite

from app.database import get_db
from app.tools.schemas import ListBillsArgs, PayBillArgs


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_paise_inr(amount_paise: int) -> str:
    """Format integer paise into a human-readable INR string."""
    rupees, paise = divmod(amount_paise, 100)
    return f"INR {rupees:,}.{paise:02d}"


async def list_bills(args: ListBillsArgs, db_path: str | None = None) -> dict[str, Any]:
    """List tracked bills filtered by status using parameterised SQLite queries."""
    conditions: list[str] = []
    params: list[Any] = []

    if args.status != "all":
        conditions.append("status = ?")
        params.append(args.status)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    async with get_db(db_path=db_path) as conn:
        cursor = await conn.execute(
            f"""
            SELECT id, payee, amount_paise, currency, due_date, status, category, notes, paid_at
            FROM bills
            {where_sql}
            ORDER BY due_date ASC, id ASC
            """,
            tuple(params),
        )
        rows = await cursor.fetchall()

    bills = [
        {
            "id": int(row["id"]),
            "payee": row["payee"],
            "amount_paise": int(row["amount_paise"]),
            "amount_display": format_paise_inr(int(row["amount_paise"])),
            "currency": row["currency"],
            "due_date": row["due_date"],
            "status": row["status"],
            "category": row["category"],
            "notes": row["notes"],
            "paid_at": row["paid_at"],
        }
        for row in rows
    ]

    total_unpaid_paise = sum(
        b["amount_paise"] for b in bills if b["status"] != "paid_simulated"
    )

    return {
        "tool": "list_bills",
        "filters": args.model_dump(mode="json"),
        "count": len(bills),
        "total_unpaid_paise": total_unpaid_paise,
        "total_unpaid_display": format_paise_inr(total_unpaid_paise),
        "simulated_notice": "Financial payments in LifeDesk are always simulated.",
        "bills": bills,
    }


async def execute_pay_bill(
    conn: aiosqlite.Connection,
    args: PayBillArgs,
) -> dict[str, Any]:
    """Record a clearly simulated bill payment inside an approved BEGIN IMMEDIATE transaction."""
    row = await (
        await conn.execute(
            "SELECT id, payee, amount_paise, currency, status FROM bills WHERE id = ?",
            (args.bill_id,),
        )
    ).fetchone()
    if row is None:
        raise ValueError(f"Bill #{args.bill_id} not found")
    if row["status"] == "paid_simulated":
        raise ValueError(f"Bill #{args.bill_id} is already marked paid_simulated")
    if int(row["amount_paise"]) != args.amount_paise:
        raise ValueError(
            f"Bill #{args.bill_id} amount ({row['amount_paise']} paise) does not match approved amount ({args.amount_paise} paise)"
        )

    paid_at = _utc_now_iso()
    await conn.execute(
        "UPDATE bills SET status = 'paid_simulated', paid_at = ? WHERE id = ?",
        (paid_at, args.bill_id),
    )

    return {
        "tool": "pay_bill",
        "bill_id": args.bill_id,
        "payee": row["payee"],
        "amount_paise": args.amount_paise,
        "amount_display": format_paise_inr(args.amount_paise),
        "currency": row["currency"],
        "status": "paid_simulated",
        "simulated": True,
        "notice": "SIMULATED PAYMENT — no real money was transferred.",
        "paid_at": paid_at,
    }
