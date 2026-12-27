"""Transactional outbox: ledger writes queue an event; a worker refreshes summaries."""
import signal
import time
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import case, event, func, select

from app.extensions import db
from app.models import Account, AccountSummary, LedgerEntry, OutboxEvent, utcnow
from app.observability import emit
from app.redis_tools import safely

MAX_ATTEMPTS = 5


@event.listens_for(LedgerEntry, "after_insert")
def publish(mapper, connection, entry):
    # Same database transaction as the ledger row: both commit, or neither does.
    connection.execute(OutboxEvent.__table__.insert().values(
        user_id=entry.user_id, account_id=entry.account_id
    ))


def refresh_summary(account_id):
    """Recompute from the ledger, so handling an event twice is harmless."""
    # Lock the account so two workers cannot overwrite each other with older totals.
    account = db.session.execute(
        select(Account).where(Account.id == account_id).with_for_update()
    ).scalar_one()
    amount = LedgerEntry.signed_amount
    balance, income, expense = db.session.execute(
        select(
            func.coalesce(func.sum(amount), 0),
            func.coalesce(func.sum(case((LedgerEntry.entry_type == "income", amount), else_=0)), 0),
            func.coalesce(func.sum(case((LedgerEntry.entry_type == "expense", -amount), else_=0)), 0),
        ).where(LedgerEntry.account_id == account_id)
    ).one()
    row = db.session.get(AccountSummary, account_id) or AccountSummary(
        account_id=account_id, user_id=account.user_id
    )
    row.balance, row.income, row.expense = (Decimal(str(v)) for v in (balance, income, expense))
    row.updated_at = utcnow()
    db.session.add(row)


def process_one(now=None):
    now = now or utcnow()
    item = db.session.execute(
        select(OutboxEvent)
        .where(
            OutboxEvent.processed_at.is_(None),
            OutboxEvent.attempts < MAX_ATTEMPTS,
            OutboxEvent.available_at <= now,
        )
        .order_by(OutboxEvent.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if item is None:
        db.session.rollback()
        return False

    event_id, user_id = item.id, item.user_id
    try:
        with db.session.begin_nested():
            refresh_summary(item.account_id)
        item.processed_at = now
        db.session.commit()
        safely(lambda r: r.incr(f"summary-version:{user_id}"))
    except Exception as exc:
        item.attempts += 1
        item.available_at = now + timedelta(seconds=2 ** item.attempts)
        dead = item.attempts >= MAX_ATTEMPTS
        db.session.commit()
        emit("event_failed", {"DeadEvents": (int(dead), "Count")},
             event_id=event_id, error=type(exc).__name__)
    return True


def run_worker():
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    heartbeat = 0.0
    while not stopping:
        try:
            if time.monotonic() - heartbeat >= 60:
                emit("worker_heartbeat", {"WorkerHeartbeat": (1, "Count")})
                heartbeat = time.monotonic()
            if not process_one():
                time.sleep(1)
        except Exception as exc:
            db.session.rollback()
            emit("worker_error", error=type(exc).__name__)
            time.sleep(5)
        finally:
            db.session.remove()
