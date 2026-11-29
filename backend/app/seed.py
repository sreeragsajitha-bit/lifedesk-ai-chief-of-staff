"""Synthetic demo data loader for LifeDesk ('Arun's Week' fictional narrative).

All data is synthetic and fictional.
- Normal seed_database() is NON-DESTRUCTIVE: it ensures tables exist and only
  populates empty domain tables without touching existing conversations, drafts,
  events, bills, pending actions, or activity logs.
- Destructive reset requires explicit opt-in: reset=True AND force=True
  (CLI: `python -m app.seed --reset --force`).
"""

import argparse
import asyncio
import sys
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from app.database import SCHEMA_SQL, immediate_transaction

TABLES_DROP_ORDER = (
    "activity_log",
    "pending_actions",
    "messages",
    "conversations",
    "bills",
    "calendar_events",
    "email_drafts",
    "emails",
    "user_profile",
)


def _iso_dt(day: date, hour: int, minute: int = 0) -> str:
    return datetime.combine(day, time(hour=hour, minute=minute)).isoformat()


def _iso_utc(day: date, hour: int, minute: int = 0) -> str:
    return datetime.combine(day, time(hour=hour, minute=minute), tzinfo=timezone.utc).isoformat()


def _build_demo_records(today: date) -> dict[str, Any]:
    now_iso = _iso_utc(today, 8, 0)

    emails_data = [
        (
            "Mr. Sharma <landlord@example.com>",
            "arun.mehta@example.com",
            "Urgent: Apartment Lease Renewal Confirmation",
            "Hi Arun, your current 11-month lease ends next month. Please confirm by Friday whether you plan to renew at the same rent so I can prepare the agreement.",
            "unread",
            "urgent",
            "personal",
            _iso_utc(today, 7, 45),
            None,
        ),
        (
            "Campus Library <library@example.edu>",
            "arun.mehta@example.com",
            "Overdue Book Fine Notice — Statistical Learning",
            "Hello Arun, 'An Introduction to Statistical Learning' is 3 days overdue. A late fee of INR 150.00 has been posted to your student account.",
            "unread",
            "urgent",
            "bills",
            _iso_utc(today, 7, 15),
            None,
        ),
        (
            "City Electricity Board <billing@example-power.test>",
            "arun.mehta@example.com",
            "Electricity Bill Reminder — INR 1,850.00 Due Tomorrow",
            "Dear Customer, your monthly electricity bill (#EB-4092) for INR 1,850.00 is due tomorrow. Please review your statement in your local billing tracker.",
            "unread",
            "normal",
            "bills",
            _iso_utc(today - timedelta(days=1), 18, 30),
            None,
        ),
        (
            "Prof. Kapoor <prof.kapoor@example.edu>",
            "arun.mehta@example.com",
            "Data Science Capstone: Project Deadline Extended",
            "Hi everyone, the checkpoint submission for the Data Science capstone has been extended by 48 hours to Wednesday 5:00 PM. Please coordinate with your project partners.",
            "unread",
            "normal",
            "work",
            _iso_utc(today - timedelta(days=1), 15, 10),
            None,
        ),
        (
            "Exam Cell <exams@example.edu>",
            "arun.mehta@example.com",
            "End-Semester Exam Timetable Published",
            "The tentative timetable for Semester IV examinations (Linear Algebra, Applied Statistics, Machine Learning Systems) is now posted on the student portal.",
            "unread",
            "normal",
            "work",
            _iso_utc(today - timedelta(days=1), 11, 0),
            None,
        ),
        (
            "Riya Verma <riya@example.com>",
            "arun.mehta@example.com",
            "Saturday birthday dinner plans!",
            "Hey Arun! Are we still on for the birthday dinner this Saturday at 7:30 PM near Indiranagar? Let me know if you want to carpool.",
            "unread",
            "low",
            "personal",
            _iso_utc(today - timedelta(days=2), 20, 5),
            None,
        ),
        (
            "FiberNet ISP <support@example-net.test>",
            "arun.mehta@example.com",
            "Monthly Broadband Invoice — INR 999.00",
            "Your FiberNet 200 Mbps invoice for INR 999.00 has been generated and is due in 5 days.",
            "read",
            "normal",
            "bills",
            _iso_utc(today - timedelta(days=2), 10, 0),
            _iso_utc(today - timedelta(days=2), 12, 30),
        ),
        (
            "PyData Weekly <digest@example-news.test>",
            "arun.mehta@example.com",
            "PyData Digest: SQLite Concurrency Patterns in Python",
            "This week's issue covers WAL mode, BEGIN IMMEDIATE locking, and building fast local-first tools with Python and FastAPI.",
            "read",
            "low",
            "newsletters",
            _iso_utc(today - timedelta(days=3), 9, 0),
            _iso_utc(today - timedelta(days=3), 13, 0),
        ),
        (
            "AI Builders Weekly <newsletter@example-ai.test>",
            "arun.mehta@example.com",
            "Structured Outputs with Local LLMs",
            "Learn how JSON Schema constraints improve tool-calling accuracy on 8B parameter local models.",
            "read",
            "low",
            "newsletters",
            _iso_utc(today - timedelta(days=4), 8, 30),
            _iso_utc(today - timedelta(days=4), 19, 15),
        ),
        (
            "Kabir Nair <kabir@example.com>",
            "arun.mehta@example.com",
            "Re: Group Project Meeting Slides",
            "I uploaded the cleaned EDA notebooks and charts to our shared project folder before today's sync.",
            "read",
            "normal",
            "work",
            _iso_utc(today - timedelta(days=2), 16, 40),
            _iso_utc(today - timedelta(days=2), 17, 0),
        ),
        (
            "Dr. Sen Dental Clinic <appointments@example-clinic.test>",
            "arun.mehta@example.com",
            "Appointment Confirmation: Routine Checkup",
            "Your dental checkup is confirmed for tomorrow at 4:00 PM at City Dental Clinic.",
            "read",
            "normal",
            "personal",
            _iso_utc(today - timedelta(days=3), 14, 20),
            _iso_utc(today - timedelta(days=3), 14, 45),
        ),
        (
            "Hostel & Rent Portal <accounts@example-housing.test>",
            "arun.mehta@example.com",
            "Upcoming Monthly Rent Statement — INR 12,000.00",
            "Reminder: Monthly rent of INR 12,000.00 will be due in 10 days.",
            "read",
            "normal",
            "bills",
            _iso_utc(today - timedelta(days=5), 9, 30),
            _iso_utc(today - timedelta(days=5), 11, 0),
        ),
        (
            "Student Clubs Council <clubs@example.edu>",
            "arun.mehta@example.com",
            "Hackathon Orientation Slides (Archived)",
            "Thank you for attending last week's orientation session. Slides are attached for your reference.",
            "archived",
            "low",
            "work",
            _iso_utc(today - timedelta(days=7), 17, 0),
            _iso_utc(today - timedelta(days=6), 10, 0),
        ),
    ]

    events_data = [
        (
            "Applied Data Science Lecture",
            "Week 9 lecture on probabilistic graphical models.",
            _iso_dt(today, 9, 30),
            _iso_dt(today, 11, 0),
            "Room B-204, Science Block",
            "scheduled",
            "user",
            now_iso,
        ),
        (
            "Capstone Group Project Sync",
            "Review feature engineering pipeline with Kabir and Meera.",
            _iso_dt(today, 14, 0),
            _iso_dt(today, 15, 0),
            "Library Study Room 3",
            "scheduled",
            "user",
            now_iso,
        ),
        (
            "Dentist Appointment",
            "Routine 6-month checkup and cleaning.",
            _iso_dt(today + timedelta(days=1), 16, 0),
            _iso_dt(today + timedelta(days=1), 17, 0),
            "City Dental Clinic",
            "scheduled",
            "user",
            now_iso,
        ),
        (
            "Statistical Computing Lab",
            "Hands-on lab session on Bayesian inference.",
            _iso_dt(today + timedelta(days=2), 10, 0),
            _iso_dt(today + timedelta(days=2), 12, 0),
            "CS Lab 2",
            "scheduled",
            "user",
            now_iso,
        ),
        (
            "Riya's Birthday Dinner",
            "Dinner with college friends.",
            _iso_dt(today + timedelta(days=3), 19, 30),
            _iso_dt(today + timedelta(days=3), 21, 30),
            "Indiranagar",
            "scheduled",
            "user",
            now_iso,
        ),
        (
            "Exam Prep Study Session",
            "Linear algebra problem set walkthrough.",
            _iso_dt(today + timedelta(days=5), 15, 0),
            _iso_dt(today + timedelta(days=5), 16, 30),
            "Central Library",
            "scheduled",
            "user",
            now_iso,
        ),
        (
            "Cancelled Club Meetup",
            "Rescheduled for next month.",
            _iso_dt(today + timedelta(days=1), 18, 0),
            _iso_dt(today + timedelta(days=1), 19, 0),
            "Student Centre",
            "cancelled",
            "user",
            now_iso,
        ),
    ]

    bills_data = [
        (
            "Campus Library Late Fine",
            15000,
            "INR",
            (today - timedelta(days=2)).isoformat(),
            "overdue",
            "education",
            "Overdue book: An Introduction to Statistical Learning (3 days).",
            now_iso,
            None,
        ),
        (
            "City Electricity Board",
            185000,
            "INR",
            (today + timedelta(days=1)).isoformat(),
            "due",
            "utilities",
            "Account #EB-4092 — monthly apartment electricity usage.",
            now_iso,
            None,
        ),
        (
            "FiberNet Broadband",
            99900,
            "INR",
            (today + timedelta(days=5)).isoformat(),
            "upcoming",
            "utilities",
            "200 Mbps student apartment plan.",
            now_iso,
            None,
        ),
        (
            "Apartment Rent (Mr. Sharma)",
            1200000,
            "INR",
            (today + timedelta(days=10)).isoformat(),
            "upcoming",
            "rent",
            "Monthly apartment rent.",
            now_iso,
            None,
        ),
        (
            "StreamFlix Student Plan",
            19900,
            "INR",
            (today + timedelta(days=12)).isoformat(),
            "upcoming",
            "subscriptions",
            "Monthly student media subscription.",
            now_iso,
            None,
        ),
        (
            "Campus Mess Fee (Previous Month)",
            350000,
            "INR",
            (today - timedelta(days=15)).isoformat(),
            "paid_simulated",
            "education",
            "Simulated payment recorded for demo history.",
            now_iso,
            _iso_utc(today - timedelta(days=15), 12, 0),
        ),
    ]

    return {
        "now_iso": now_iso,
        "profile": ("Arun Mehta", "arun.mehta@example.com", "+91-90000-00001", now_iso),
        "emails": emails_data,
        "events": events_data,
        "bills": bills_data,
    }


async def _table_count(conn, table_name: str) -> int:
    row = await (await conn.execute(f"SELECT COUNT(*) AS cnt FROM {table_name}")).fetchone()
    return int(row["cnt"]) if row else 0


async def seed_database(
    db_path: str | None = None,
    reference_date: date | None = None,
    *,
    reset: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Populate synthetic demo data safely.

    By default (reset=False), preserves all existing records and only inserts
    demo rows into tables that are currently empty.
    Destructive reset requires BOTH reset=True and force=True.
    """
    if reset and not force:
        raise ValueError("Destructive database reset requires both reset=True and force=True")

    today = reference_date or date.today()
    demo = _build_demo_records(today)
    inserted_counts = {
        "user_profile": 0,
        "emails": 0,
        "calendar_events": 0,
        "bills": 0,
        "email_drafts": 0,
    }

    async with immediate_transaction(db_path=db_path) as conn:
        if reset and force:
            for table in TABLES_DROP_ORDER:
                await conn.execute(f"DROP TABLE IF EXISTS {table}")

        for statement in SCHEMA_SQL.strip().split(";"):
            stmt = statement.strip()
            if stmt:
                await conn.execute(stmt)

        if await _table_count(conn, "user_profile") == 0:
            await conn.execute(
                """
                INSERT INTO user_profile (name, email, phone, created_at)
                VALUES (?, ?, ?, ?)
                """,
                demo["profile"],
            )
            inserted_counts["user_profile"] = 1

        if await _table_count(conn, "emails") == 0:
            await conn.executemany(
                """
                INSERT INTO emails (
                    from_addr, to_addr, subject, body, status, priority, category, received_at, read_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                demo["emails"],
            )
            inserted_counts["emails"] = len(demo["emails"])

        if await _table_count(conn, "calendar_events") == 0:
            await conn.executemany(
                """
                INSERT INTO calendar_events (
                    title, description, start_time, end_time, location, status, created_by, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                demo["events"],
            )
            inserted_counts["calendar_events"] = len(demo["events"])

        if await _table_count(conn, "bills") == 0:
            await conn.executemany(
                """
                INSERT INTO bills (
                    payee, amount_paise, currency, due_date, status, category, notes, created_at, paid_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                demo["bills"],
            )
            inserted_counts["bills"] = len(demo["bills"])

        if await _table_count(conn, "email_drafts") == 0:
            prof_email = await (
                await conn.execute(
                    "SELECT id FROM emails WHERE from_addr LIKE 'Prof. Kapoor%' LIMIT 1"
                )
            ).fetchone()
            reply_id = int(prof_email["id"]) if prof_email else None
            await conn.execute(
                """
                INSERT INTO email_drafts (
                    reply_to_email_id, to_addr, subject, body, status, created_at, sent_at
                )
                VALUES (?, ?, ?, ?, 'draft', ?, NULL)
                """,
                (
                    reply_id,
                    "prof.kapoor@example.edu",
                    "Re: Data Science Capstone: Project Deadline Extended",
                    "Dear Prof. Kapoor,\n\nThank you for the extension. Our team will submit the updated checkpoint by Wednesday.\n\nBest regards,\nArun Mehta",
                    demo["now_iso"],
                ),
            )
            inserted_counts["email_drafts"] = 1

        total_counts = {
            table: await _table_count(conn, table)
            for table in ("user_profile", "emails", "calendar_events", "bills", "email_drafts")
        }

    return {
        "seeded": True,
        "reset_performed": bool(reset and force),
        "reference_date": today.isoformat(),
        "inserted_counts": inserted_counts,
        "counts": total_counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed LifeDesk SQLite database with synthetic demo data.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Drop and recreate all tables before seeding (destructive; requires --force).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Confirm destructive database reset when --reset is passed.",
    )
    args = parser.parse_args(argv)

    if args.reset and not args.force:
        print(
            "Refusing destructive reset: pass both --reset and --force to drop and recreate all tables.",
            file=sys.stderr,
        )
        return 2

    summary = asyncio.run(seed_database(reset=args.reset, force=args.force))
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
