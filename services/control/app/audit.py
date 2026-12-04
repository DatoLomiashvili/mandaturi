"""Append-only audit log with a hash chain.

Each row stores prev_hash (the previous row's hash) and its own hash:

    hash = sha256(canonical_json({seq, ts, actor, action, decision, reason_code,
                                  reason_text, mandate_id, ref, prev_hash}))

The first row's prev_hash is 64 zeros. Changing, inserting or deleting any row
breaks the chain from that row on, and verify_chain() reports the first bad seq.

Two layers of protection:
- SQLite triggers reject UPDATE and DELETE, so the application cannot rewrite
  history by accident or through a bug.
- The hash chain detects tampering by anyone who bypasses the triggers (for
  example by editing the file directly).
Limit: someone with write access to the file could rebuild the entire chain, or
cut rows off the end. Detecting that needs the latest hash (head()) stored
somewhere else (see DECISIONS D14).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .canonical import canonical_json, sha256_hex
from .db import Database

GENESIS_HASH = "0" * 64

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    seq         INTEGER PRIMARY KEY,
    ts          TEXT NOT NULL,
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL,
    decision    TEXT,
    reason_code TEXT,
    reason_text TEXT,
    mandate_id  TEXT,
    ref         TEXT,
    prev_hash   TEXT NOT NULL,
    hash        TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""

_FIELDS = (
    "seq", "ts", "actor", "action", "decision", "reason_code",
    "reason_text", "mandate_id", "ref", "prev_hash", "hash",
)


@dataclass(frozen=True)
class AuditEntry:
    seq: int
    ts: str
    actor: str
    action: str
    decision: str | None
    reason_code: str | None
    reason_text: str | None
    mandate_id: str | None
    ref: str | None
    prev_hash: str
    hash: str


@dataclass(frozen=True)
class ChainCheck:
    ok: bool
    entries_checked: int
    first_bad_seq: int | None = None
    problem: str | None = None


def compute_hash(entry_without_hash: dict) -> str:
    return sha256_hex(canonical_json(entry_without_hash))


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class AuditLog:
    def __init__(self, db: Database, clock: Callable[[], str] = utc_now_iso) -> None:
        self.db = db
        self.clock = clock
        db.conn.executescript(SCHEMA)

    def append(
        self,
        actor: str,
        action: str,
        *,
        decision: str | None = None,
        reason_code: str | None = None,
        reason_text: str | None = None,
        mandate_id: str | None = None,
        ref: str | None = None,
    ) -> AuditEntry:
        with self.db.transaction() as conn:
            last = conn.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
            seq = 1 if last is None else last["seq"] + 1
            prev_hash = GENESIS_HASH if last is None else last["hash"]
            body = {
                "seq": seq,
                "ts": self.clock(),
                "actor": actor,
                "action": action,
                "decision": decision,
                "reason_code": None if reason_code is None else str(reason_code),
                "reason_text": reason_text,
                "mandate_id": mandate_id,
                "ref": ref,
                "prev_hash": prev_hash,
            }
            entry = AuditEntry(**body, hash=compute_hash(body))
            conn.execute(
                f"INSERT INTO audit_log ({', '.join(_FIELDS)}) VALUES ({', '.join('?' * len(_FIELDS))})",
                tuple(asdict(entry)[f] for f in _FIELDS),
            )
            return entry

    def entries(self) -> Iterator[AuditEntry]:
        cur = self.db.conn.execute(f"SELECT {', '.join(_FIELDS)} FROM audit_log ORDER BY seq")
        for row in cur:
            yield AuditEntry(**{f: row[f] for f in _FIELDS})

    def verify_chain(self) -> ChainCheck:
        expected_prev = GENESIS_HASH
        expected_seq = 1
        count = 0
        for e in self.entries():
            count += 1
            if e.seq != expected_seq:
                return ChainCheck(False, count, e.seq, f"seq gap: expected {expected_seq}")
            if e.prev_hash != expected_prev:
                return ChainCheck(False, count, e.seq, "prev_hash does not match previous row")
            body = {k: v for k, v in asdict(e).items() if k != "hash"}
            if compute_hash(body) != e.hash:
                return ChainCheck(False, count, e.seq, "row content does not match its hash")
            expected_prev = e.hash
            expected_seq += 1
        return ChainCheck(True, count)

    def head(self) -> str:
        """Hash of the newest row (or the genesis hash). Publish this to anchor the chain."""
        row = self.db.conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        return GENESIS_HASH if row is None else row["hash"]
