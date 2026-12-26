"""Runs inside a single application microVM. Never listens on a network."""

import hashlib
import json
import secrets
import socket
import sqlite3
import time

SOCKET = "/tmp/pennyglass.sock"
# One-shot control probe used through the authenticated Virtax guest channel.
PROBE = """
import sys,socket
s=socket.socket(socket.AF_UNIX)
s.settimeout(18)
import time
for attempt in range(101):
    try:
        s.connect('/tmp/pennyglass.sock')
        break
    except (FileNotFoundError,ConnectionRefusedError):
        if attempt==100: raise
        time.sleep(.05)
s.sendall(sys.stdin.buffer.read())
s.shutdown(socket.SHUT_WR)
sys.stdout.buffer.write(s.makefile('rb').read())
"""


def digest(value):
    return hashlib.sha256(value).hexdigest()


class Session:
    def __init__(self, path):
        self.handle = secrets.token_hex(16)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.role = "empty"
        self.baseline = None

    def status(self):
        return {
            "role": self.role,
            "heap": self.handle,
            "file": digest(self.db.serialize()),
            "memory": digest(self.db.serialize(name="temp")),
            "sqlite": sqlite3.sqlite_version,
        }

    def call(self, msg):
        op = msg["op"]
        if op == "seed" and self.role == "empty":
            self.db.executescript(msg["seed"])
            self.db.executescript(msg["freeze"])
            self.role = "ready"
            self.baseline = self.status()
            return self.baseline
        if op == "observe":
            return self.status()
        if op == "advance" and self.role == "ready":
            # A source-only transaction AFTER capture. Every fork must miss it.
            self.db.execute("CREATE TABLE _after_capture(source TEXT NOT NULL)")
            self.db.execute("INSERT INTO _after_capture VALUES(?)", (msg["run"],))
            self.role = "source"
            return self.status()
        if op != "try" or self.role != "ready" or self.status() != msg["expected"]:
            raise ValueError("Session does not match the captured parent")
        before = self.status()
        self.role = "spent"
        deadline = time.monotonic() + 8
        self.db.set_progress_handler(lambda: time.monotonic() > deadline, 1000)

        def authorize(action, a, b, db, source):
            if action in (
                sqlite3.SQLITE_ATTACH,
                sqlite3.SQLITE_DETACH,
                sqlite3.SQLITE_PRAGMA,
            ):
                return sqlite3.SQLITE_DENY
            if db == "temp" and action != sqlite3.SQLITE_READ:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        start = time.monotonic_ns()
        try:
            self.db.set_authorizer(authorize)
            self.db.executescript(msg["candidate"])
            if self.db.in_transaction:
                raise ValueError("Migration left a transaction open")
            self.db.set_authorizer(None)
            self.db.execute("PRAGMA query_only=ON")
            checks = {}
            for name, sql in msg["checks"].items():
                rows = self.db.execute(sql)
                if rows.description is None:
                    raise ValueError("Expected a check returning rows")
                count = 0
                examples = []
                for values in rows:
                    if count < 3:
                        examples.append(
                            dict(zip([d[0] for d in rows.description], values))
                        )
                    count += 1
                checks[name] = {"failed": count, "examples": examples}
            after = self.status()
            if before["memory"] != after["memory"]:
                raise ValueError("Frozen reference changed")
            return {
                "before": before,
                "after": after,
                "checks": checks,
                "elapsed_us": (time.monotonic_ns() - start) // 1000,
            }
        finally:
            self.db.set_progress_handler(None, 0)
            self.db.set_authorizer(None)


def serve():
    daemon = Session("/tmp/accounts.db")
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(SOCKET)
        s.listen()
        while True:
            conn, _ = s.accept()
            with conn:
                try:
                    req = json.loads(conn.makefile("rb").read(512 * 1024))
                    result = json.dumps(daemon.call(req))
                except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as e:
                    result = json.dumps({"error": str(e)[:300]})
                try:
                    conn.sendall(result.encode())
                except OSError:
                    pass


if __name__ == "__main__":
    serve()
