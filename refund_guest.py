"""Synthetic refunds. Two userspace processes on a private in-guest byte stream.
The only fault target is the specific child that this fixture started.
"""

import hashlib
import json
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

CUTS = ("request", "writing", "committed", "reply", "unread")
MODES = ("deliver", "abandon", "renumber", "repeat", "split", "parallel")
SERVICE = r"""
import sys,socket,sqlite3,json,os
from pathlib import Path
fd,path=sys.argv[1:]
s=socket.socket(fileno=int(fd))
s.settimeout(4)
db=sqlite3.connect(path, isolation_level=None)
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA synchronous=FULL")
db.execute("CREATE TABLE IF NOT EXISTS refunds(k TEXT PRIMARY KEY,cents INTEGER NOT NULL) STRICT")
def emit(**fields):
    print(json.dumps(fields),flush=True)
def total():
    return db.execute("SELECT COALESCE(sum(cents),0) FROM refunds").fetchone()[0]
def read(n):
    v=b""
    while len(v)<n:
        p=s.recv(n-len(v))
        if not p:raise EOFError()
        v+=p
    return v
emit(pid=os.getpid())
fragment=b""
ack=b""
for line in sys.stdin:
    op=line.strip()
    if op=="start":
        fragment=read(7)
    elif op=="contend":
        db.execute("PRAGMA busy_timeout=0")
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode!=sqlite3.SQLITE_BUSY:raise
            emit(pid=os.getpid(),blocked=error.sqlite_errorname)
            continue
        raise ValueError("Expected overlapping writers")
    elif op=="write":
        frame=fragment+read(32-len(fragment))
        req,amount=frame[:24].decode(),int(frame[24:])
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO refunds VALUES (?,?) ON CONFLICT(k) DO NOTHING",(req,amount))
        if db.execute("SELECT cents FROM refunds WHERE k=?",(req,)).fetchone()!=(amount,):
            raise ValueError("Amount changed on retry")
        ack=b"RECEIPT:"+frame
    elif op=="commit":
        db.commit()
    elif op=="prefix":
        s.sendall(ack[:11])
    elif op=="suffix":
        s.sendall(ack[11:])
    elif op!="look":
        raise ValueError("Unknown instruction")
    emit(received=fragment.decode(),pending=db.in_transaction,staged=total(),pid=os.getpid())
"""


def require(ok, why):
    if not ok:
        raise ValueError(why)


def wire():
    # A loopback stream stays entirely inside this one microVM. Some minimal
    # guests have no configured loopback address, so support AF_UNIX as well.
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(3)
            a = socket.create_connection(listener.getsockname(), timeout=3)
            b, _ = listener.accept()
            for s in (a, b):
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return "tcp-loopback", a, b
    except OSError:
        return "unix-stream", *socket.socketpair()


class Refund:
    def __init__(self, path):
        self.path = Path(path)
        self.stage = -1
        self.tail = b""
        self.p = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self, crash=False):
        if self.p is not None:
            p, self.p = self.p, None
            try:
                if crash:
                    p.kill()
                p.stdin.close()
                p.wait(timeout=6)
                require(
                    p.returncode == (-signal.SIGKILL if crash else 0),
                    "Unexpected child exit",
                )
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                self.client.close()
                p.stdout.close()

    def receive(self):
        line = self.p.stdout.readline()
        require(line, "Service exited")
        return json.loads(line)

    def ask(self, op):
        self.p.stdin.write(op.encode() + b"\n")
        self.p.stdin.flush()
        return self.receive()

    def begin(self, key):
        self.key = key
        self.frame = (key + f"{self.cents:08d}").encode()
        self.transport, self.client, peer = wire()
        with peer:
            self.p = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-c",
                    SERVICE,
                    str(peer.fileno()),
                    str(self.path),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                pass_fds=(peer.fileno(),),
            )
        self.pid = self.receive()["pid"]
        self.client.settimeout(4)
        self.client.sendall(self.frame)
        self.ask("start")
        self.stage = 0
        self.tail = b""

    def advance(self, target):
        require(self.stage <= target < 5, "Invalid cut")
        while self.stage < target:
            self.ask(("write", "commit", "prefix", "suffix")[self.stage])
            self.stage += 1
            if self.stage == 3:
                self.tail = self.read(11)
        return self.observe()

    def read(self, n):
        out = b""
        while len(out) < n:
            v = self.client.recv(n - len(out))
            require(v, "Incomplete stream")
            out += v
        return out

    def rows(self):
        db = sqlite3.connect(self.path)
        try:
            return [
                list(r) for r in db.execute("SELECT k,cents FROM refunds ORDER BY k")
            ]
        finally:
            db.close()

    def backup(self):
        db = sqlite3.connect(self.path)
        copy = sqlite3.connect(":memory:")
        try:
            db.backup(copy)
            return {
                "sha256": hashlib.sha256(copy.serialize()).hexdigest(),
                "open_transaction": copy.in_transaction,
                "rows": [
                    list(r)
                    for r in copy.execute("SELECT k,cents FROM refunds ORDER BY k")
                ],
            }
        finally:
            db.close()
            copy.close()

    def observe(self):
        witness = self.ask("look")
        # MSG_PEEK leaves the bytes in the kernel. No request is resent.
        queued = (
            self.client.recv(29, socket.MSG_PEEK).decode() if self.stage == 4 else ""
        )
        return {
            "cut": CUTS[self.stage],
            "heap": self.heap,
            "transport": self.transport,
            "clerk": {
                "key": self.key,
                "cents": self.cents,
                "phase": "pending",
                "read": self.tail.decode(),
            },
            "service": witness,
            "rows": self.rows(),
            "queued": queued,
            "sqlite_backup": self.backup(),
        }

    def consume(self):
        self.advance(4)
        response = self.tail + self.read(29)
        require(response == b"RECEIPT:" + self.frame, "Wrong receipt")
        self.close()
        return response.decode()

    def call(self, msg):
        op = msg["op"]
        if op == "seed":
            require(
                self.stage == -1 and not self.path.exists(), "Fresh database required"
            )
            self.cents = msg["cents"]
            require(
                type(self.cents) is int and 0 < self.cents < 100000000, "Invalid amount"
            )
            self.heap = secrets.token_hex(16)
            self.original = secrets.token_hex(12)
            self.begin(self.original)
            return self.observe()
        if op == "check":
            return self.observe()
        if op == "cut":
            require(self.stage == 0, "Root required")
            return self.advance(CUTS.index(msg["at"]))
        if op == "final":
            return {"rows": self.rows(), "receipt": self.receipt}
        require(op == "settle" and self.p, "No pending request")
        mode = msg["mode"]
        require(mode in MODES, "Unknown strategy")
        before = self.observe()
        overlap = None
        self.receipt = ""
        if mode == "deliver":
            self.receipt = self.consume()
        else:
            # The service goes away and the client discards any incomplete reply.
            # Neither side can consult the privileged measurements above.
            self.close(crash=True)
            if mode in ("parallel", "split"):
                # Issue two recovery requests on independent connections. A
                # barrier forces the second to try while the first owns WAL.
                # Verify contention happened rather than assuming a race.
                def retry_key():
                    return (
                        self.original if mode == "parallel" else secrets.token_hex(12)
                    )

                with Refund(self.path) as peer:
                    peer.cents = self.cents
                    peer.heap = self.heap
                    self.begin(retry_key())
                    peer.begin(retry_key())
                    self.advance(1)
                    lock = peer.ask("contend")
                    require(lock["blocked"] == "SQLITE_BUSY", "No lock contention")
                    self.receipt = self.consume()
                    overlap = {
                        "first": self.pid,
                        "second": lock["pid"],
                        "lock": lock["blocked"],
                        "receipt": peer.consume(),
                    }
            elif mode != "abandon":
                key = self.original if mode == "repeat" else secrets.token_hex(12)
                self.begin(key)
                self.receipt = self.consume()
        return {
            "before": before,
            "mode": mode,
            "overlap": overlap,
            "receipt": self.receipt,
            "rows": self.rows(),
        }
