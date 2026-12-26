"""Offline refund checks. No provider SDK or pre-existing guest is used."""

import copy
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import refund_guest as guest
import refunds
import resident

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "refunds.json"
CUTS = ("request", "writing", "committed", "reply", "unread")
# Columns follow CUTS. Counts come from the intended effect on the ledger.
POSTINGS = {
    "deliver": (1, 1, 1, 1, 1),
    "abandon": (0, 0, 1, 1, 1),
    "renumber": (1, 1, 2, 2, 2),
    "repeat": (1, 1, 1, 1, 1),
    "split": (2, 2, 3, 3, 3),
    "parallel": (1, 1, 1, 1, 1),
}


class Matrix(unittest.TestCase):
    def check_outcome(self, index, mode, observation, cents):
        before = observation["before"]
        key = before["clerk"]["key"]
        self.assertEqual(before["cut"], CUTS[index])
        self.assertEqual(observation["mode"], mode)
        rows = observation["rows"]
        keys = {k for k, n in rows if n == cents}
        self.assertEqual(len(rows), POSTINGS[mode][index])
        self.assertEqual(len(keys), len(rows))
        self.assertEqual(
            key in keys, index >= 2 or mode in ("deliver", "repeat", "parallel")
        )
        receipt = observation["receipt"]
        if mode == "abandon":
            self.assertEqual(receipt, "")
        else:
            self.assertIn(receipt, {f"RECEIPT:{k}{cents:08d}" for k in keys})
            self.assertEqual(receipt[8:32] == key, mode not in ("split", "renumber"))
        pair = observation["overlap"]
        if mode in ("parallel", "split"):
            self.assertEqual(pair["lock"], "SQLITE_BUSY")
            self.assertNotEqual(pair["first"], pair["second"])
            self.assertEqual(pair["receipt"] == receipt, mode == "parallel")
            self.assertIn(pair["receipt"], {f"RECEIPT:{k}{cents:08d}" for k in keys})
        else:
            self.assertIsNone(pair)

    def test_all_local_processes(self):
        self.assertEqual(guest.CUTS, CUTS)
        self.assertEqual(set(guest.MODES), set(POSTINGS))
        # Fresh SQLite database and actual child process per arm. No VM state.
        evidence = refunds.local(2196)
        self.assertEqual(set(evidence), set(CUTS))
        for i, cut in enumerate(CUTS):
            self.assertEqual(set(evidence[cut]), set(POSTINGS))
            for mode, arm in evidence[cut].items():
                with self.subTest(cut=cut, mode=mode):
                    self.check_outcome(i, mode, arm, 2196)

    @unittest.skipUnless(EXAMPLE.is_file(), "Optional public receipt missing")
    def test_public_outcomes(self):
        receipt = json.loads(EXAMPLE.read_text())
        verdict = refunds.verify(receipt)
        self.assertEqual(sum(sum(row.values()) for row in verdict.values()), 17)
        for i, cut in enumerate(CUTS):
            for mode, counts in POSTINGS.items():
                with self.subTest(cut=cut, mode=mode):
                    p = receipt["tree"]["children"][cut]
                    arm = p["children"][mode]["observation"]
                    self.check_outcome(i, mode, arm, receipt["cents"])
                    self.assertIs(
                        verdict[cut][mode], counts[i] == 1 and mode != "abandon"
                    )


class Guest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(tmp) / "local.db"
        self.fixture = self.enterContext(guest.Refund(self.db))

    def test_pending_wal_and_nonconsuming_observation(self):
        f = self.fixture
        root = f.call({"op": "seed", "cents": 1})
        key = root["clerk"]["key"]
        receipt = "RECEIPT:" + key + "00000001"
        self.assertEqual(root["service"]["received"], key[:7])
        self.assertEqual(root["service"]["pid"], f.p.pid)
        if root["transport"] == "tcp-loopback":
            self.assertEqual(f.client.getpeername()[0], "127.0.0.1")
        else:
            self.assertEqual(f.client.family, socket.AF_UNIX)
        with closing(
            sqlite3.connect(self.db, timeout=0, isolation_level=None)
        ) as reader:
            self.assertEqual(reader.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            for i, cut in enumerate(CUTS):
                with self.subTest(cut=cut):
                    state = f.advance(i)
                    self.assertEqual(state, f.call({"op": "check"}))
                    self.assertEqual(state["cut"], cut)
                    self.assertEqual(state["heap"], root["heap"])
                    self.assertEqual(state["service"]["pid"], f.p.pid)
                    self.assertIs(state["service"]["pending"], i == 1)
                    self.assertEqual(state["service"]["staged"], int(i != 0))
                    visible = reader.execute("SELECT k,cents FROM refunds").fetchall()
                    self.assertEqual(visible, [(key, 1)] if i >= 2 else [])
                    backup = state["sqlite_backup"]
                    self.assertEqual(backup["rows"], [list(row) for row in visible])
                    self.assertIs(backup["open_transaction"], False)
                    self.assertEqual(
                        backup["sha256"] == root["sqlite_backup"]["sha256"], i < 2
                    )
                    self.assertEqual(
                        state["clerk"]["read"], receipt[:11] if i >= 3 else ""
                    )
                    self.assertEqual(state["queued"], receipt[11:] if i == 4 else "")
                    if cut == "writing":
                        with self.assertRaises(sqlite3.OperationalError) as busy:
                            reader.execute("BEGIN IMMEDIATE")
                        self.assertEqual(
                            busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY
                        )
        service = f.p
        result = f.call({"op": "settle", "mode": "deliver"})
        self.assertEqual(result["receipt"], receipt)
        self.assertEqual(service.returncode, 0)
        self.assertEqual(f.client.fileno(), -1)
        self.assertEqual(
            f.call({"op": "final"}), {"rows": [[key, 1]], "receipt": receipt}
        )

    def test_unix_fallback_and_maximum_amount(self):
        with patch.object(
            socket, "create_connection", side_effect=OSError("no loopback")
        ):
            s = self.fixture.call({"op": "seed", "cents": 99999999})
            self.assertEqual(s["transport"], "unix-stream")
            self.assertEqual(self.fixture.client.family, socket.AF_UNIX)
            self.fixture.call({"op": "cut", "at": "unread"})
            result = self.fixture.call({"op": "settle", "mode": "parallel"})
        self.assertEqual(result["receipt"], "RECEIPT:" + s["clerk"]["key"] + "99999999")
        self.assertEqual(result["rows"], [[s["clerk"]["key"], 99999999]])

    def test_bad_amounts_leave_no_database(self):
        for n in (0, -1, 100000000, True, False, 1.0, "01", None):
            with (
                self.subTest(n=n),
                self.assertRaisesRegex(ValueError, "Invalid amount"),
            ):
                self.fixture.call({"op": "seed", "cents": n})
            self.assertFalse(self.db.exists())
            self.assertIsNone(self.fixture.p)

    def test_state_machine_and_forced_rollback(self):
        f = self.fixture
        seed = {"op": "seed", "cents": 501}
        abandon = {"op": "settle", "mode": "abandon"}
        with self.assertRaises(ValueError):
            f.call(abandon)
        f.call(seed)
        f.call({"op": "cut", "at": "writing"})
        service = f.p
        for instruction in (
            seed,
            {"op": "cut", "at": "request"},
            {"op": "settle", "mode": "unknown"},
        ):
            with self.assertRaises(ValueError):
                f.call(instruction)
        f.call(abandon)
        self.assertLess(service.returncode, 0)
        self.assertEqual(f.call({"op": "final"}), {"rows": [], "receipt": ""})
        with self.assertRaises(ValueError):
            f.call(abandon)
        with (
            guest.Refund(self.db) as other,
            self.assertRaisesRegex(ValueError, "Fresh database"),
        ):
            other.call(seed)

    def test_amount_cannot_change_on_retry(self):
        # Exercise the service directly. The normal clerk deliberately keeps
        # the amount constant, so the negative path needs its own wire frame.
        f = self.fixture
        saved = f.call({"op": "seed", "cents": 417})
        key = saved["clerk"]["key"]
        f.call({"op": "settle", "mode": "deliver"})
        client, peer = socket.socketpair()
        with client, peer:
            client.sendall((key + "00000418").encode())
            fd = peer.fileno()
            result = subprocess.run(
                [sys.executable, "-I", "-c", guest.SERVICE, str(fd), str(self.db)],
                input=b"start\nwrite\n",
                capture_output=True,
                timeout=8,
                env={},
                pass_fds=(fd,),
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Amount changed on retry", result.stderr)
        self.assertEqual(f.rows(), [[key, 417]])

    def test_packaged_guest_over_private_control_socket(self):
        # Relocate both well-known paths so this test cannot talk to a running guest.
        path = str(self.db.with_suffix(".sock"))

        def relocate(text):
            return text.replace(resident.SOCKET, path).replace(
                "/tmp/accounts.db", str(self.db)
            )

        def call(**request):
            data = subprocess.check_output(
                [sys.executable, "-I", "-c", relocate(resident.PROBE)],
                input=json.dumps(request).encode(),
                timeout=10,
                cwd=self.db.parent,
                env={},
            )
            return json.loads(data)

        with subprocess.Popen(
            [sys.executable, "-I", "-c", relocate(refunds.boot())],
            cwd=self.db.parent,
            env={},
        ) as worker:
            try:
                self.assertEqual(call(op="seed", cents=0), {"error": "Invalid amount"})
                initial = call(op="seed", cents=42)
                self.assertEqual(initial, call(op="check"))
                prefix = call(op="cut", at="reply")
                arm = call(op="settle", mode="repeat")
                self.assertEqual(prefix["clerk"]["read"], arm["receipt"][:11])
                self.assertEqual(
                    call(op="final")["rows"], [[initial["clerk"]["key"], 42]]
                )
            finally:
                worker.terminate()
                worker.wait(5)


@unittest.skipUnless(EXAMPLE.is_file(), "Optional public receipt missing")
class Receipt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = json.loads(EXAMPLE.read_text())

    def test_public_envelope_and_lineage(self):
        # Exact shapes bound the metadata we publish, even if verify() gains
        # optional fields later. State fields are checked separately by verify.
        r = self.doc
        self.assertEqual(
            set(r),
            {
                "cents",
                "format",
                "guest",
                "image",
                "initial",
                "ms",
                "remaining",
                "run",
                "tree",
            },
        )
        self.assertIs(type(r["ms"]), int)
        self.assertGreater(r["ms"], 0)
        self.assertRegex(r["run"], r"^[a-f0-9]{16}$")
        self.assertEqual(r["remaining"], {"machine": [], "disk": [], "point": []})
        self.assertEqual(r["image"], "docker.io/library/python:3.13-alpine")
        refunds.verify(r)
        machines, disks, points = set(), set(), set()

        def visit(node, depth):
            fields = {"machine", "disk"}
            if depth:
                fields.update(("origin", "copy", "fork_ms"))
            if depth == 1:
                fields.update(("resume", "state"))
            if depth == 2:
                fields.add("observation")
            else:
                fields.update(
                    ("point", "image", "snapshot_ms", "children", "control", "after")
                )
            self.assertEqual(set(node), fields)
            self.assertRegex(node["machine"], r"^mch_[a-f0-9]{20}$")
            self.assertRegex(node["disk"], r"^dsk_[a-f0-9]{20}$")
            machines.add(node["machine"])
            disks.add(node["disk"])
            arm = node["observation"] if depth == 2 else node["control"]
            self.assertEqual(set(arm), {"before", "mode", "overlap", "receipt", "rows"})
            if arm["overlap"] is not None:
                self.assertEqual(
                    set(arm["overlap"]), {"first", "second", "lock", "receipt"}
                )
            if depth < 2:
                self.assertRegex(node["point"], r"^pnt_[a-f0-9]{20}$")
                self.assertRegex(node["image"], r"^dsk_[a-f0-9]{20}$")
                points.add(node["point"])
                disks.add(node["image"])
                for child in node["children"].values():
                    self.assertEqual(child["origin"], node["point"])
                    self.assertEqual(child["copy"], node["image"])
                    visit(child, depth + 1)

        visit(r["tree"], 0)
        self.assertEqual((len(machines), len(disks), len(points)), (36, 42, 6))

    def test_corrupted_receipts_are_rejected(self):
        root = self.doc["tree"]
        old = self.doc["initial"]["clerk"]["key"]
        anchor = "tree.children."
        branch = anchor + "unread.children."
        pair = branch + "split.observation.overlap."
        split = root["children"]["unread"]["children"]["split"]["observation"]
        cases = {
            "format": "different",
            "ms": -1,
            "notes": "unexpected free text",
            "tree.notes": "unexpected free text",
            "tree.machine": "arbitrary string",
            "tree.disk": root["point"],
            "tree.point": root["disk"],
            "tree.control.notes": "unexpected free text",
            "tree.control.overlap": {},
            anchor + "writing.extra": "unnecessary metadata",
            branch + "deliver.extra": "unnecessary metadata",
            branch + "parallel.fork_ms": self.doc["ms"] + 42,
            branch + "parallel.observation.extra": "unnecessary metadata",
            pair + "extra": "unnecessary metadata",
            "run": "unknown",
            "guest": "changed",
            "image": "wrong-image",
            "cents": float(self.doc["cents"]),
            "initial.clerk.cents": True,
            "initial.service.received": old[:6],
            "initial.transport": "unknown",
            "initial.sqlite_backup.open_transaction": True,
            "tree.snapshot_ms": False,
            "tree.after.rows": [],
            "tree.control.receipt": "",
            anchor + "request.resume.heap": "changed",
            anchor + "writing.state.service.pending": False,
            anchor + "writing.state.service.staged": 0,
            anchor + "writing.state.rows": [[old, self.doc["cents"]]],
            anchor + "committed.state.sqlite_backup.rows": [],
            anchor + "committed.state.sqlite_backup.sha256": self.doc["initial"][
                "sqlite_backup"
            ]["sha256"],
            anchor + "reply.state.clerk.read": "",
            anchor + "unread.state.queued": "",
            anchor + "unread.after.receipt": "",
            anchor + "unread.point": root["point"],
            branch + "repeat.machine": root["machine"],
            branch + "repeat.disk": root["image"],
            branch + "repeat.origin": root["point"],
            branch + "repeat.copy": root["image"],
            branch + "repeat.fork_ms": -1,
            branch + "repeat.observation.mode": "deliver",
            branch + "repeat.observation.before.queued": "",
            branch + "repeat.observation.rows": [],
            branch + "abandon.observation.receipt": split["receipt"],
            branch + "renumber.observation.receipt": root["after"]["receipt"],
            branch + "parallel.observation.overlap.receipt": split["receipt"],
            pair + "second": split["overlap"]["first"],
            pair + "lock": "SQLITE_OK",
            pair + "receipt": split["receipt"],
            "remaining.machine": [root["machine"]],
            "remaining.point": [root["point"]],
            "remaining.disk": [root["disk"]],
        }
        for path, value in cases.items():
            with self.subTest(path=path), self.assertRaises(ValueError):
                altered = copy.deepcopy(self.doc)
                *prefix, field = path.split(".")
                node = altered
                for part in prefix:
                    node = node[part]
                node[field] = value
                refunds.verify(altered)
        for cut, mode in (("unread", None), ("reply", "repeat")):
            altered = copy.deepcopy(self.doc)
            children = altered["tree"]["children"]
            if mode is None:
                del children[cut]
            else:
                del children[cut]["children"][mode]
            with self.subTest(missing=mode or cut), self.assertRaises(ValueError):
                refunds.verify(altered)


if __name__ == "__main__":
    unittest.main()
