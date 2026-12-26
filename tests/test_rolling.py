"""Real SQLite in every test. The in-process SDK double only checks controller wiring."""

import contextlib
import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import pennyglass as pg
import rolling as r
import rolling_guest as guest

HIDDEN = "overwrite-commit-tmbbbb"


class Matrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = r.local()

    def test_sweep(self):
        self.assertEqual(90, len(r.catalog()))
        result = r.verify(self.doc)
        self.assertEqual(
            [2, 24, 30], [result[name]["pass_count"] for name in guest.COPY]
        )
        self.assertEqual([6, 0, 0], [result[name]["hidden"] for name in guest.COPY])
        saved = json.loads((r.HERE / "examples/rolling.json").read_text())
        self.assertEqual(self.doc, saved)

    def test_every_order_once(self):
        import itertools

        expected = {
            "".join(p)
            for p in itertools.permutations("BBBBTM")
            if p.index("T") < p.index("M")
        }
        for p in guest.COPY:
            for end in ("commit", "rollback"):
                self.assertEqual(
                    expected,
                    {s for a, b, s in r.catalog().values() if a == p and b == end},
                )

    def test_balanced_and_every_account_wrong(self):
        cell = self.doc["branches"][HIDDEN]
        self.assertEqual(0, cell["checks"]["01-total"]["failed"])
        self.assertEqual(4, cell["checks"]["02-wallet"]["failed"])
        self.assertEqual(
            [[1, 863], [3, 2941], [4, 6196]], cell["trace"]["steps"][-1]["wallet"]
        )
        self.assertEqual(r.INITIAL, cell["trace"]["steps"][-1]["shadow"])

    def test_deleted_wallet(self):
        cell = self.doc["branches"]["ignore-commit-tmbbbb"]
        self.assertEqual(
            [{"id": 2, "expected": None, "actual": 2000}],
            cell["checks"]["02-wallet"]["examples"],
        )

    def test_wal_control(self):
        self.assertFalse(self.doc["control"]["pending_commit"])
        self.assertEqual(0, self.doc["control"]["temp_tables"])
        for cell in self.doc["branches"].values():
            self.assertEqual([1, 0], cell["trace"]["checkpoint_busy"])

    def test_fail_closed(self):
        for part in [
            "missing",
            "stage",
            "balance",
            "release",
            "type",
            "pin",
            "cold",
            "program",
            "provenance",
        ]:
            with self.subTest(part=part), self.assertRaises(ValueError):
                doc = copy.deepcopy(self.doc)
                cell = doc["branches"][HIDDEN]
                if part == "missing":
                    del doc["branches"][HIDDEN]
                if part == "pin":
                    cell["trace"]["checkpoint_busy"] = [0, 0]
                if part == "stage":
                    cell["trace"]["steps"][3]["shadow"][0][1] += 1
                if part == "release":
                    cell["trace"]["steps"][0]["action"] = "rollback"
                if part == "type":
                    cell["checks"]["01-total"]["failed"] = False
                if part == "balance":
                    cell["checks"]["02-wallet"]["failed"] = 0
                if part == "cold":
                    doc["control"]["pending_commit"] = True
                if part == "program":
                    doc["program"] = "changed"
                if part == "provenance":
                    doc["point"] = "pnt_synthetic"
                r.verify(doc)

    def test_gate_uses_worst_schedule(self):
        for policy, expect in [("ignore", 2), ("retired", 0), ("overwrite", 2)]:
            p = subprocess.run(
                [
                    sys.executable,
                    "rolling.py",
                    "verify",
                    "--receipt",
                    "examples/rolling.json",
                    "--require",
                    policy,
                ],
                check=False,
                cwd=r.HERE,
                capture_output=True,
                text=True,
            )
            self.assertEqual(expect, p.returncode, p.stderr)

    def test_source_and_branch_are_exclusive(self):
        with tempfile.TemporaryDirectory() as root:
            s = guest.Rolling(Path(root) / "db")
            try:
                status = s.call(
                    {"op": "seed", "seed": guest.SEED, "freeze": guest.FREEZE}
                )
                msg = {
                    "op": "try",
                    "expected": status,
                    "candidate": json.dumps(["ignore", "commit", "MBBBBT"]),
                    "checks": guest.CHECKS,
                }
                with self.assertRaisesRegex(ValueError, "Bad schedule"):
                    s.call(msg)
                source = s.call({"op": "advance", "run": "x"})
                self.assertEqual(status["memory"], source["memory"])
                self.assertNotEqual(status["file"], source["file"])
                self.assertFalse(source["pending"])
                self.assertFalse(source["pinned"])
                with self.assertRaisesRegex(ValueError, "Spent session"):
                    s.call(msg)
            finally:
                s.close()


class OfflineTransport(unittest.TestCase):
    def test_packaged_guest_and_wire(self):
        """Only a Python subprocess in a fresh directory. Relocate both socket and DB."""
        with tempfile.TemporaryDirectory() as root:
            relocate = lambda s: s.replace(
                "/tmp/pennyglass.sock", root + "/p.sock"
            ).replace("/tmp/accounts.db", root + "/db")
            p = subprocess.Popen(
                [sys.executable, "-I", "-c", relocate(r.program())], cwd=root
            )
            try:

                def rpc(msg):
                    return json.loads(
                        subprocess.check_output(
                            [sys.executable, "-I", "-c", relocate(pg.resident.PROBE)],
                            cwd=root,
                            input=json.dumps(msg).encode(),
                            timeout=10,
                        )
                    )

                base = rpc({"op": "seed", "seed": guest.SEED, "freeze": guest.FREEZE})
                r.preflight(base)
                case = r.catalog()[HIDDEN]
                data = rpc(
                    {
                        "op": "try",
                        "expected": base,
                        "candidate": json.dumps(case),
                        "checks": guest.CHECKS,
                    }
                )
                self.assertFalse(r.validate_cell(HIDDEN, case, data))
            finally:
                p.terminate()
                p.wait(5)

    def test_run_case_contract(self):
        """The fake provider reseeds each local session. No memory clone or SDK calls."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sessions = {}
            live = set()

            def new(name):
                s = guest.Rolling(root / name)
                sessions[name] = s
                live.add(name)
                return s

            def create(boot, **options):
                if "command" in options:
                    self.assertEqual(r.program(), options["command"][-1])
                    new("mch_source")
                    return NS(machine=NS(id="mch_source"))
                self.assertEqual(boot.point, "pnt_0")
                name = "mch_" + boot.disk
                s = new(name)
                # The double reproduces the guest seed with a shared marker only.
                s.handle = sessions["mch_source"].handle
                s.call({"op": "seed", "seed": guest.SEED, "freeze": guest.FREEZE})
                return NS(machine=NS(id=name))

            def copy_disk(boot, **options):
                self.assertEqual("dsk_point", boot)
                return NS(id="dsk_" + options["name"])

            def clean(*args, **kwargs):
                self.assertEqual(live, {"mch_source"})
                return {"machine": [], "point": [], "disk": []}

            client = NS(
                image=NS(oci=lambda *a, **kw: NS(disk="dsk_root")),
                machine=NS(
                    create=create,
                    capture=lambda *a, **kw: NS(
                        id="pnt_0", disks=[NS(name="boot", disk="dsk_point")]
                    ),
                    stop=lambda *a, **kw: None,
                    remove=lambda mid, **kw: live.remove(mid),
                ),
                disk=NS(copy=copy_disk),
            )
            path = root / "matrix.json"

            @contextlib.contextmanager
            def provider():
                yield client

            def invoke(_, mid, msg):
                try:
                    return sessions[mid].call(msg)
                finally:
                    if mid != "mch_source":
                        sessions.pop(mid).close()

            try:
                with (
                    patch.object(pg.vx, "Client", provider),
                    patch.object(pg, "rpc", invoke),
                    patch.object(pg, "retire", clean),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    result = pg.run_case(r.files(), path, 3, guest=r.program())
                self.assertEqual(56, len(result))
                doc = json.loads(path.read_text())
                self.assertEqual(30, r.verify(doc)["retired"]["pass_count"])
                doc["branches"][HIDDEN]["trace"]["steps"][3]["wallet"][0][1] += 1
                with self.assertRaisesRegex(ValueError, "independent model"):
                    r.verify(doc)
            finally:
                sessions["mch_source"].close()


if __name__ == "__main__":
    unittest.main()


class LiveEvidence(unittest.TestCase):
    def test_all_three_receipts_and_replay(self):
        doc, runs = r.benchmark()
        self.assertEqual([3, 1, 3], [x["peak"] for x in runs])
        self.assertEqual([24774, 56914, 24771], [x["window"] for x in runs])
        self.assertEqual([32936, 64189, 32018], [x["elapsed"] for x in runs])
        self.assertEqual([70, 45, 67], [x["p50"] for x in runs])
        self.assertEqual([109, 62, 101], [x["p95"] for x in runs])
        self.assertEqual(
            r.render_html(doc, runs), (r.HERE / "examples/rolling.html").read_text()
        )

    def test_reject_impossible_metadata(self):
        base = json.loads((r.HERE / "examples/matrix-1.json").read_text())
        for field in [
            "duration",
            "ready",
            "before",
            "after",
            "point",
            "reused",
            "missing",
            "cursor",
        ]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                doc = copy.deepcopy(base)
                b = doc["branches"][HIDDEN]
                if field == "duration":
                    doc["capture_ms"] = 999999999
                if field == "ready":
                    b["ready_ms"] = -1
                if field == "before":
                    b["before"]["pending"] = False
                if field == "after":
                    b["after"]["pinned"] = True
                if field == "point":
                    b["point"] = "pnt_mismatch"
                if field == "reused":
                    b["disk"] = doc["disk"]
                if field == "missing":
                    del doc["branches"][HIDDEN]
                if field == "cursor":
                    b["trace"]["cursor"][0][1] += 137
                r.measurement(doc)
