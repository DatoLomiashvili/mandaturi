"""Control's state tables (everything except the audit log) and small typed accessors.

All writes happen inside Database.transaction(), usually together with an audit entry.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from .db import Database, LockedConnection
from .mandates import TrustedUserKey, jwk_to_public_key, jwk_thumbprint
from .models import EcPublicJwk

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_keys (
    kid        TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    jwk        TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agents (
    kid        TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    jwk        TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS mandates (
    mandate_id TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    agent_kid  TEXT NOT NULL,
    token      TEXT NOT NULL,
    claims     TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('active', 'revoked')),
    created_at INTEGER NOT NULL,
    revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS decisions (
    cart_hash      TEXT PRIMARY KEY,
    mandate_id     TEXT NOT NULL,
    merchant       TEXT NOT NULL,
    checkout_id    TEXT NOT NULL,
    total          INTEGER NOT NULL,
    payment_method TEXT NOT NULL,
    decision       TEXT NOT NULL CHECK (decision IN ('allow', 'ask', 'block')),
    reason_code    TEXT NOT NULL,
    reason_text    TEXT NOT NULL,
    closed_token   TEXT NOT NULL,
    checkout_json  TEXT NOT NULL,
    decided_at     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id   TEXT PRIMARY KEY,
    cart_hash     TEXT NOT NULL UNIQUE REFERENCES decisions(cart_hash),
    mandate_id    TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'failed')),
    created_at    INTEGER NOT NULL,
    expires_at    INTEGER NOT NULL,
    resolved_at   INTEGER,
    resolution    TEXT,
    failure_code  TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    order_id       TEXT PRIMARY KEY,
    cart_hash      TEXT NOT NULL UNIQUE REFERENCES decisions(cart_hash),
    mandate_id     TEXT NOT NULL,
    merchant       TEXT NOT NULL,
    amount         INTEGER NOT NULL CHECK (amount >= 0),
    currency       TEXT NOT NULL,
    payment_method TEXT NOT NULL,
    provider       TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('charging', 'approved', 'declined', 'unknown')),
    provider_ref   TEXT,
    detail         TEXT,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS quarantine (
    id         INTEGER PRIMARY KEY,
    merchant   TEXT NOT NULL,
    sku        TEXT,
    rules      TEXT NOT NULL,
    sample     TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS refunds (
    refund_id   TEXT PRIMARY KEY,
    order_id    TEXT NOT NULL REFERENCES payments(order_id),
    mandate_id  TEXT NOT NULL,
    amount      INTEGER NOT NULL CHECK (amount > 0),
    status      TEXT NOT NULL CHECK (status IN ('requested', 'refunded', 'refused', 'unknown')),
    reason      TEXT NOT NULL DEFAULT '',
    statement   TEXT NOT NULL,
    detail      TEXT,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS permission_requests (
    request_id  TEXT PRIMARY KEY,
    agent_kid   TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('exact', 'broad')),
    task        TEXT NOT NULL,
    body        TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'denied')),
    mandate_id  TEXT,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_kid  TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('lookup', 'lookup_failed', 'web_search', 'note')),
    data       TEXT NOT NULL,
    request_id TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS activity_open ON activity (agent_kid, request_id, created_at);
-- where each assistant's current search begins: activity up to after_id belongs to an earlier one
CREATE TABLE IF NOT EXISTS search_starts (
    agent_kid  TEXT PRIMARY KEY,
    after_id   INTEGER NOT NULL,
    started_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    ts   REAL NOT NULL,
    data TEXT NOT NULL
);
"""

def items_of(checkout: dict[str, Any]) -> list[dict[str, Any]]:
    """What a person needs to recognise a cart: names, quantities, prices."""
    return [{"title": line["title"], "quantity": line["quantity"], "unit_price": line["unit_price"],
             "options": line.get("options") or {}}
            for line in checkout.get("lines", [])]


# Money counted against the budget: anything that is, or may be, charged.
SPENDING_STATUSES = ("charging", "approved", "unknown")


@dataclass(frozen=True)
class MandateRecord:
    mandate_id: str
    user_id: str
    agent_kid: str
    token: str
    claims: dict[str, Any]
    status: str
    created_at: int
    revoked_at: int | None
    # The agent's run for this mandate: pending (not handed over yet), running, finished,
    # unreachable (the agent did not answer), interrupted (the agent restarted mid-run).
    run_status: str = "pending"
    run_summary: str | None = None
    run_updated_at: int | None = None


class Store:
    def __init__(self, db: Database) -> None:
        self.db = db
        db.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after the first release to an existing database."""
        cols = {r[1] for r in self.db.conn.execute("PRAGMA table_info(quarantine)")}
        for name in ("evidence", "mandate_id"):
            if name not in cols:
                self.db.conn.execute(f"ALTER TABLE quarantine ADD COLUMN {name} TEXT")
        cols = {r[1] for r in self.db.conn.execute("PRAGMA table_info(mandates)")}
        if "run_status" not in cols:
            # mandates from before runs were tracked: whatever happened, it is over
            self.db.conn.execute("ALTER TABLE mandates ADD COLUMN run_status TEXT NOT NULL DEFAULT 'finished'")
            self.db.conn.execute("ALTER TABLE mandates ADD COLUMN run_summary TEXT")
            self.db.conn.execute("ALTER TABLE mandates ADD COLUMN run_updated_at INTEGER")

    @property
    def conn(self) -> LockedConnection:
        return self.db.conn

    # ---------------- keys ----------------

    def trusted_user_keys(self) -> dict[str, TrustedUserKey]:
        out: dict[str, TrustedUserKey] = {}
        for row in self.conn.execute("SELECT kid, user_id, jwk FROM user_keys"):
            jwk = EcPublicJwk.model_validate_json(row["jwk"])
            out[row["kid"]] = TrustedUserKey(row["user_id"], jwk_to_public_key(jwk))
        return out

    def user_key_count(self, user_id: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM user_keys WHERE user_id = ?", (user_id,)).fetchone()[0]

    def has_user_key(self, user_id: str, kid: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM user_keys WHERE user_id = ? AND kid = ?", (user_id, kid)).fetchone() is not None

    def add_user_key(self, user_id: str, jwk: EcPublicJwk, now: int) -> str:
        kid = jwk_thumbprint(jwk)
        self.conn.execute(
            "INSERT OR IGNORE INTO user_keys (kid, user_id, jwk, created_at) VALUES (?, ?, ?, ?)",
            (kid, user_id, jwk.model_dump_json(), now),
        )
        return kid

    def user_keys(self) -> list[dict[str, Any]]:
        return [dict(r) | {"jwk": json.loads(r["jwk"])} for r in self.conn.execute(
            "SELECT kid, user_id, jwk, created_at FROM user_keys ORDER BY created_at")]

    def clear_user_keys(self) -> None:
        self.conn.execute("DELETE FROM user_keys")

    def upsert_agent(self, name: str, jwk: EcPublicJwk, now: int) -> str:
        kid = jwk_thumbprint(jwk)
        self.conn.execute(
            "INSERT INTO agents (kid, name, jwk, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(kid) DO UPDATE SET name = excluded.name",
            (kid, name, jwk.model_dump_json(), now),
        )
        return kid

    def agents(self) -> list[dict[str, Any]]:
        return [dict(r) | {"jwk": json.loads(r["jwk"])} for r in self.conn.execute(
            "SELECT kid, name, jwk, created_at FROM agents ORDER BY created_at DESC")]

    def agent_kids(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT kid FROM agents")}

    # ---------------- mandates ----------------

    def insert_mandate(self, mandate_id: str, user_id: str, agent_kid: str, token: str,
                       claims: dict[str, Any], now: int) -> None:
        self.conn.execute(
            "INSERT INTO mandates (mandate_id, user_id, agent_kid, token, claims, status, created_at, "
            "run_status, run_updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, 'pending', ?)",
            (mandate_id, user_id, agent_kid, token, json.dumps(claims, ensure_ascii=False), now, now),
        )

    def mandate(self, mandate_id: str) -> MandateRecord | None:
        row = self.conn.execute("SELECT * FROM mandates WHERE mandate_id = ?", (mandate_id,)).fetchone()
        if row is None:
            return None
        return MandateRecord(row["mandate_id"], row["user_id"], row["agent_kid"], row["token"],
                             json.loads(row["claims"]), row["status"], row["created_at"], row["revoked_at"],
                             row["run_status"], row["run_summary"], row["run_updated_at"])

    def mandates(self) -> list[MandateRecord]:
        rows = self.conn.execute("SELECT mandate_id FROM mandates ORDER BY created_at DESC").fetchall()
        return [m for r in rows if (m := self.mandate(r[0])) is not None]

    def revoke_mandate(self, mandate_id: str, now: int) -> None:
        self.conn.execute(
            "UPDATE mandates SET status = 'revoked', revoked_at = ? WHERE mandate_id = ? AND status = 'active'",
            (now, mandate_id),
        )

    def set_run(self, mandate_id: str, status: str, now: int, summary: str | None = None) -> None:
        self.conn.execute(
            "UPDATE mandates SET run_status = ?, run_updated_at = ?, run_summary = COALESCE(?, run_summary) "
            "WHERE mandate_id = ?", (status, now, summary, mandate_id))

    def mandates_with_run(self, statuses: tuple[str, ...]) -> list[MandateRecord]:
        marks = ",".join("?" * len(statuses))
        rows = self.conn.execute(
            f"SELECT mandate_id FROM mandates WHERE status = 'active' AND run_status IN ({marks})", statuses).fetchall()
        return [m for r in rows if (m := self.mandate(r[0])) is not None]

    # ---------------- money ----------------

    def auto_spent_since(self, mandate_id: str, merchant: str, since: int) -> int:
        """Money the agent spent at this shop WITHOUT asking, from `since` on: payments that are
        or may be charged and have no approval behind them."""
        marks = ",".join("?" * len(SPENDING_STATUSES))
        row = self.conn.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM payments WHERE mandate_id = ? AND merchant = ? "
            f"AND created_at >= ? AND status IN ({marks}) "
            "AND cart_hash NOT IN (SELECT cart_hash FROM approvals)",
            (mandate_id, merchant, since, *SPENDING_STATUSES),
        ).fetchone()
        return int(row[0])

    def spent(self, mandate_id: str) -> int:
        """What counts against the budget: everything that is or may be charged, minus what came back."""
        marks = ",".join("?" * len(SPENDING_STATUSES))
        row = self.conn.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM payments WHERE mandate_id = ? AND status IN ({marks})",
            (mandate_id, *SPENDING_STATUSES),
        ).fetchone()
        return int(row[0]) - self.refunded(mandate_id)

    def paid(self, mandate_id: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE mandate_id = ? AND status = 'approved'",
            (mandate_id,),
        ).fetchone()
        return int(row[0]) - self.refunded(mandate_id)

    def refunded(self, mandate_id: str) -> int:
        """Money the bank confirmed it returned. A refund nobody answered ('unknown') is not counted:
        until the bank says so, the money is still spent."""
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE mandate_id = ? AND status = 'refunded'",
            (mandate_id,),
        ).fetchone()
        return int(row[0])

    # ---------------- refunds ----------------

    def insert_refund(self, **row: Any) -> None:
        cols = ", ".join(row)
        self.conn.execute(f"INSERT INTO refunds ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def update_refund(self, refund_id: str, status: str, now: int, detail: str) -> None:
        self.conn.execute("UPDATE refunds SET status = ?, updated_at = ?, detail = ? WHERE refund_id = ?",
                          (status, now, detail, refund_id))

    def refund(self, refund_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM refunds WHERE refund_id = ?", (refund_id,)).fetchone()

    def refunds_for_order(self, order_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT refund_id, order_id, amount, status, reason, detail, created_at, updated_at FROM refunds "
            "WHERE order_id = ? ORDER BY created_at", (order_id,))
        return [dict(r) for r in rows]

    def refund_taken(self, order_id: str) -> int:
        """What is already returned or being returned on one payment; a new refund cannot exceed the rest."""
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE order_id = ? "
            "AND status IN ('requested', 'refunded', 'unknown')", (order_id,)).fetchone()
        return int(row[0])

    def unsettled_refunds(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM refunds WHERE status IN ('requested', 'unknown')").fetchall()

    # ---------------- decisions ----------------

    def decision(self, cart_hash: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM decisions WHERE cart_hash = ?", (cart_hash,)).fetchone()

    def insert_decision(self, **row: Any) -> None:
        cols = ", ".join(row)
        self.conn.execute(f"INSERT INTO decisions ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def decision_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]

    # ---------------- approvals ----------------

    def insert_approval(self, approval_id: str, cart_hash: str, mandate_id: str, now: int, ttl: int) -> None:
        self.conn.execute(
            "INSERT INTO approvals (approval_id, cart_hash, mandate_id, status, created_at, expires_at) "
            "VALUES (?, ?, ?, 'pending', ?, ?)",
            (approval_id, cart_hash, mandate_id, now, now + ttl),
        )

    def approval(self, approval_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()

    def approval_for_cart(self, cart_hash: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM approvals WHERE cart_hash = ?", (cart_hash,)).fetchone()

    def resolve_approval(self, approval_id: str, status: str, now: int, *,
                         resolution: str | None = None, failure_code: str | None = None) -> bool:
        cur = self.conn.execute(
            "UPDATE approvals SET status = ?, resolved_at = ?, resolution = ?, failure_code = ? "
            "WHERE approval_id = ? AND status = 'pending'",
            (status, now, resolution, failure_code, approval_id),
        )
        return cur.rowcount == 1

    def approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT a.*, d.merchant, d.checkout_id, d.total, d.payment_method, d.reason_code, d.reason_text, "
            "d.checkout_json FROM approvals a JOIN decisions d USING (cart_hash)"
        )
        args: tuple[Any, ...] = ()
        if status:
            sql += " WHERE a.status = ?"
            args = (status,)
        sql += " ORDER BY a.created_at DESC"
        out = []
        for r in self.conn.execute(sql, args):
            d = dict(r)
            d["checkout"] = json.loads(d.pop("checkout_json"))
            out.append(d)
        return out

    def expired_pending_approvals(self, now: int) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT approval_id FROM approvals WHERE status = 'pending' AND expires_at <= ?", (now,))]

    def pending_approvals_for_mandate(self, mandate_id: str) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT approval_id FROM approvals WHERE status = 'pending' AND mandate_id = ?", (mandate_id,))]

    # ---------------- payments ----------------

    def insert_payment(self, **row: Any) -> None:
        cols = ", ".join(row)
        self.conn.execute(f"INSERT INTO payments ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def update_payment(self, order_id: str, status: str, now: int, provider_ref: str | None, detail: str) -> None:
        self.conn.execute(
            "UPDATE payments SET status = ?, updated_at = ?, provider_ref = COALESCE(?, provider_ref), detail = ? "
            "WHERE order_id = ?",
            (status, now, provider_ref, detail, order_id),
        )

    def payment(self, order_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()

    def payment_by_ref(self, provider_ref: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM payments WHERE provider_ref = ?", (provider_ref,)).fetchone()

    def set_payment_ref(self, order_id: str, provider_ref: str, now: int) -> None:
        self.conn.execute("UPDATE payments SET provider_ref = ?, updated_at = ? WHERE order_id = ?",
                          (provider_ref, now, order_id))

    def payment_for_cart(self, cart_hash: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM payments WHERE cart_hash = ?", (cart_hash,)).fetchone()

    def payments(self, mandate_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT p.*, d.checkout_json FROM payments p JOIN decisions d USING (cart_hash)"
        if mandate_id:
            rows = self.conn.execute(sql + " WHERE p.mandate_id = ? ORDER BY p.created_at DESC", (mandate_id,))
        else:
            rows = self.conn.execute(sql + " ORDER BY p.created_at DESC")
        out = []
        for r in rows:
            d = dict(r)
            d["items"] = items_of(json.loads(d.pop("checkout_json")))
            d["refunds"] = self.refunds_for_order(d["order_id"])
            d["refunded"] = sum(x["amount"] for x in d["refunds"] if x["status"] == "refunded")
            out.append(d)
        return out

    def unsettled_payments(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM payments WHERE status IN ('charging', 'unknown') ORDER BY created_at").fetchall()

    # ---------------- quarantine ----------------

    def add_quarantine(self, merchant: str, sku: str | None, rules: list[str], sample: str, now: int,
                       evidence: list[str] | None = None, mandate_id: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO quarantine (merchant, sku, rules, sample, created_at, evidence, mandate_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (merchant, sku, json.dumps(rules), sample, now, json.dumps(evidence or [], ensure_ascii=False), mandate_id),
        )
        return int(cur.lastrowid or 0)

    def quarantine_id(self, merchant: str, sku: str | None, sample: str) -> int | None:
        """The earlier quarantine entry for exactly this shop item, if there is one."""
        row = self.conn.execute(
            "SELECT id FROM quarantine WHERE merchant = ? AND sku IS ? AND sample = ? ORDER BY id LIMIT 1",
            (merchant, sku, sample)).fetchone()
        return None if row is None else int(row[0])

    def is_quarantined(self, merchant: str, sku: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM quarantine WHERE merchant = ? AND sku = ? LIMIT 1", (merchant, sku)).fetchone() is not None

    def quarantine(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM quarantine ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) | {"rules": json.loads(r["rules"]), "evidence": json.loads(r["evidence"] or "[]")}
                for r in rows]

    # ---------------- permission requests (an assistant asks, the buyer signs or refuses) ----------------

    def insert_permission_request(self, request_id: str, agent_kid: str, kind: str, task: str,
                                  body: dict[str, Any], now: int) -> None:
        self.conn.execute(
            "INSERT INTO permission_requests (request_id, agent_kid, kind, task, body, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
            (request_id, agent_kid, kind, task, json.dumps(body, ensure_ascii=False), now, now))

    def permission_request(self, request_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM permission_requests WHERE request_id = ?", (request_id,)).fetchone()
        return None if row is None else dict(row) | {"body": json.loads(row["body"])}

    def permission_requests(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT request_id FROM permission_requests ORDER BY created_at DESC LIMIT ?", (limit,))
        return [r for x in rows.fetchall() if (r := self.permission_request(x[0])) is not None]

    def resolve_permission_request(self, request_id: str, status: str, now: int, mandate_id: str | None = None) -> bool:
        cur = self.conn.execute(
            "UPDATE permission_requests SET status = ?, mandate_id = ?, updated_at = ? "
            "WHERE request_id = ? AND status = 'pending'", (status, mandate_id, now, request_id))
        return cur.rowcount == 1

    def agent_name(self, kid: str) -> str | None:
        row = self.conn.execute("SELECT name FROM agents WHERE kid = ?", (kid,)).fetchone()
        return None if row is None else str(row[0])

    def agent_kid_by_name(self, name: str) -> str | None:
        row = self.conn.execute("SELECT kid FROM agents WHERE name = ? ORDER BY created_at DESC LIMIT 1", (name,)).fetchone()
        return None if row is None else str(row[0])

    # ---------------- activity (what an assistant looked at before it asked) ----------------

    def add_activity(self, agent_kid: str, kind: str, data: dict[str, Any], now: int) -> int:
        cur = self.conn.execute("INSERT INTO activity (agent_kid, kind, data, created_at) VALUES (?, ?, ?, ?)",
                                (agent_kid, kind, json.dumps(data, ensure_ascii=False), now))
        return int(cur.lastrowid or 0)

    @staticmethod
    def _activity_row(r: sqlite3.Row) -> dict[str, Any]:
        return {"id": r["id"], "agent_kid": r["agent_kid"], "kind": r["kind"], "at": r["created_at"]} | json.loads(r["data"])

    # Open activity: not yet attached to a permission request, recent, and after the point where the
    # assistant said a new search began, so an earlier, unrelated search is not shown as part of it.
    _OPEN = ("request_id IS NULL AND created_at >= ? AND id > COALESCE("
             "(SELECT s.after_id FROM search_starts s WHERE s.agent_kid = activity.agent_kid), 0)")

    def start_search(self, agent_kid: str, now: int) -> None:
        self.conn.execute(
            "INSERT INTO search_starts (agent_kid, after_id, started_at) "
            "VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM activity), ?) "
            "ON CONFLICT (agent_kid) DO UPDATE SET after_id = excluded.after_id, started_at = excluded.started_at",
            (agent_kid, now))

    def open_activity(self, since: int, agent_kid: str | None = None, limit: int = 300) -> list[dict[str, Any]]:
        """Open activity, oldest first."""
        sql = f"SELECT * FROM activity WHERE {self._OPEN}"
        args: list[Any] = [since]
        if agent_kid is not None:
            sql += " AND agent_kid = ?"
            args.append(agent_kid)
        rows = self.conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
        return [self._activity_row(r) for r in rows[::-1]]

    def claim_activity(self, agent_kid: str, request_id: str, since: int) -> None:
        self.conn.execute(f"UPDATE activity SET request_id = ? WHERE agent_kid = ? AND {self._OPEN}",
                          (request_id, agent_kid, since))

    def request_activity(self, request_id: str, limit: int = 300) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM activity WHERE request_id = ? ORDER BY id LIMIT ?", (request_id, limit))
        return [self._activity_row(r) for r in rows.fetchall()]

    # ---------------- events (what the UI's timeline is built from) ----------------

    def add_event(self, type_: str, ts: float, data: dict[str, Any]) -> int:
        cur = self.conn.execute("INSERT INTO events (type, ts, data) VALUES (?, ?, ?)",
                                (type_, ts, json.dumps(data, ensure_ascii=False)))
        return int(cur.lastrowid or 0)

    def events_since(self, last_id: int, limit: int) -> list[sqlite3.Row]:
        rows = self.conn.execute(
            "SELECT id, type, ts, data FROM events WHERE id > ? ORDER BY id DESC LIMIT ?", (last_id, limit)).fetchall()
        return rows[::-1]

    def last_event_id(self) -> int:
        return int(self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0])

    # ---------------- settings ----------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set_setting(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
