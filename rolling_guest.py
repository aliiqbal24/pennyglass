"""SQLite backfill with an open read cursor and an uncommitted transfer.

This module is the same in local rehearsals and in the optional Virtax guest.
All SQL is fixed here. No free-form candidate code runs in this experiment.
"""

import json
import sqlite3

import resident

SEED = """
PRAGMA journal_mode=WAL;
PRAGMA wal_autocheckpoint=0;
CREATE TABLE wallet(id INTEGER PRIMARY KEY, cents INTEGER NOT NULL) STRICT;
INSERT INTO wallet VALUES (1,1000),(2,2000),(3,3000),(4,4000);
CREATE TABLE shadow(id INTEGER PRIMARY KEY, cents INTEGER NOT NULL) STRICT;
CREATE TABLE retired(id INTEGER PRIMARY KEY) STRICT;
CREATE TRIGGER mirror AFTER UPDATE ON wallet BEGIN
 INSERT INTO shadow VALUES (new.id,new.cents)
 ON CONFLICT(id) DO UPDATE SET cents=excluded.cents;
END;
CREATE TRIGGER closure AFTER DELETE ON wallet BEGIN
 DELETE FROM shadow WHERE id=old.id;
 INSERT INTO retired VALUES(old.id);
END;
"""
FREEZE = """
PRAGMA temp_store=MEMORY;
CREATE TEMP TABLE original AS SELECT * FROM wallet ORDER BY id;
"""
COPY = {
    "overwrite": "INSERT OR REPLACE INTO shadow VALUES(?,?)",
    "ignore": "INSERT OR IGNORE INTO shadow VALUES(?,?)",
    "retired": """INSERT OR IGNORE INTO shadow
 SELECT ?1,?2 WHERE NOT EXISTS (SELECT 1 FROM retired WHERE id=?1)""",
}
STAGED = """
BEGIN IMMEDIATE;
UPDATE wallet SET cents=cents-137 WHERE id=1;
UPDATE wallet SET cents=cents+137 WHERE id=2;
"""
TRANSFER = """
BEGIN IMMEDIATE;
UPDATE wallet SET cents=cents-59 WHERE id=3;
UPDATE wallet SET cents=cents+59 WHERE id=4;
COMMIT;
"""
MERGE = """
BEGIN IMMEDIATE;
UPDATE wallet SET cents=cents+(SELECT cents FROM wallet WHERE id=2) WHERE id=4;
DELETE FROM wallet WHERE id=2;
COMMIT;
"""
CHECKS = {
    "01-total": """SELECT sum(cents) AS expected, (SELECT sum(cents) FROM shadow) AS actual
 FROM wallet HAVING expected IS NOT actual""",
    "02-wallet": """WITH ids AS (SELECT id FROM wallet UNION SELECT id FROM shadow)
 SELECT id,w.cents AS expected,s.cents AS actual FROM ids
 LEFT JOIN wallet w USING(id) LEFT JOIN shadow s USING(id)
 WHERE w.cents IS NOT s.cents ORDER BY id""",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def accounts(conn, table="wallet"):
    return [
        list(row) for row in conn.execute(f"SELECT id,cents FROM {table} ORDER BY id")
    ]


class Rolling(resident.Session):
    def __init__(self, path):
        super().__init__(path)
        self.db.execute("PRAGMA busy_timeout=0")
        self.reader = sqlite3.connect(path, isolation_level=None, timeout=0)
        self.writer = sqlite3.connect(path, isolation_level=None, timeout=0)
        self.history = []

    def close(self):
        for conn in [self.reader, self.writer, self.db]:
            conn.close()

    def status(self):
        snapshot = super().status()
        snapshot.update(
            pinned=self.reader.in_transaction,
            pending=self.writer.in_transaction,
            visible=accounts(self.db),
            private=accounts(self.writer),
            prefetched=self.first,
        )
        return snapshot

    def record(self, action):
        self.history.append(
            {
                "action": action,
                "wallet": accounts(self.db),
                "shadow": accounts(self.db, "shadow"),
                "retired": [
                    r[0] for r in self.db.execute("SELECT id FROM retired ORDER BY id")
                ],
            }
        )

    def call(self, msg):
        op = msg["op"]
        if op == "seed" and self.role == "empty":
            require(
                (msg["seed"], msg["freeze"]) == (SEED, FREEZE), "Unexpected fixture"
            )
            self.db.executescript(SEED + FREEZE)
            self.reader.execute("BEGIN")
            self.cursor = self.reader.execute("SELECT id,cents FROM wallet ORDER BY id")
            self.first = list(self.cursor.fetchone())
            self.writer.executescript(STAGED)
            self.role = "ready"
            self.baseline = self.status()
            require(
                self.baseline["visible"] != self.baseline["private"],
                "Lost pending transaction",
            )
            return self.baseline
        if op == "observe":
            return self.status()
        if op == "advance" and self.role == "ready":
            self.writer.rollback()
            self.cursor.close()
            self.reader.rollback()
            return super().call(msg)
        require(op == "try" and self.role == "ready", "Spent session")
        before = self.status()
        require(before == msg["expected"] == self.baseline, "Fork preflight mismatch")
        require(msg["checks"] == CHECKS, "Unexpected checks")
        policy, release, sequence = json.loads(msg["candidate"])
        require(
            policy in COPY and release in ("commit", "rollback"),
            "Unknown policy or release",
        )
        require(
            sequence.replace("B", "") == "TM" and sequence.count("B") == 4,
            "Bad schedule",
        )
        self.role = "spent"
        self.writer.execute(release)
        self.record(release)
        progress = []
        for action in sequence:
            if action == "B":
                row = self.first if not progress else list(self.cursor.fetchone())
                self.db.execute(COPY[policy], row)
                progress.append(row)
                self.record("B" + str(row[0]))
            else:
                self.writer.executescript(TRANSFER if action == "T" else MERGE)
                self.record(action)
        require(
            self.cursor.fetchone() is None
            and progress == accounts(self.db, "original"),
            "Stale cursor did not resume",
        )
        # The read transaction remains open even after the last row is fetched.
        busy = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        self.reader.rollback()
        clean = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        require(
            (busy, clean) == (1, 0), "Expected a pinned WAL reader followed by release"
        )
        self.db.execute("PRAGMA query_only=ON")
        checks = {}
        for name, sql in CHECKS.items():
            cur = self.db.execute(sql)
            failures = [dict(zip((c[0] for c in cur.description), row)) for row in cur]
            checks[name] = {"failed": len(failures), "examples": failures[:3]}
        return {
            "before": before,
            "after": self.status(),
            "checks": checks,
            "trace": {
                "steps": self.history,
                "cursor": progress,
                "checkpoint_busy": [busy, clean],
            },
        }
