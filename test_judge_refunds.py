"""No live SDK calls. Run from the source directory with python -m unittest test_judge_refunds."""

import copy
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import judge_refunds as judge


class Judge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = Path(__file__).resolve().parent / "examples" / "refunds.json"
        cls.record = json.loads(cls.path.read_text())

    def call(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            result = judge.main(list(args))
        return result, out.getvalue()

    def test_local_bounds(self):
        for cents in ("1", "99999999"):
            status, log = self.call("local", "--cents", cents, "--require", "parallel")
            self.assertEqual(status, 0, log)
            self.assertIn("17/30", log)
        for cents in ("0", "-1", "100000000"):
            self.assertEqual(self.call("local", "--cents", cents)[0], 1)

    def test_receipt_and_policy(self):
        base = (
            "verify",
            "--receipt",
            str(self.path),
            "--expect-cents",
            str(self.record["cents"]),
        )
        self.assertEqual(self.call(*base, "--require", "repeat")[0], 0)
        self.assertEqual(self.call(*base, "--require", "parallel")[0], 0)
        for mode in ("split", "renumber", "abandon"):
            self.assertEqual(self.call(*base, "--require", mode)[0], 2)
        self.assertEqual(self.call(*base[:-1], "0")[0], 1)
        self.assertEqual(self.call("verify", "--receipt", str(self.path.parent))[0], 1)

    def test_reject_changed_evidence(self):
        path = ["tree", "children", "unread", "children", "split"]
        for keys, value in [
            (["ms"], 0),
            (["ms"], 1),
            (["tree", "machine"], "worker"),
            (["tree", "children", "writing", "origin"], "pnt_invalid"),
            (["remaining", "point"], ["pnt_leak"]),
            (path + ["children"], {}),
            (path + ["observation", "rows"], []),
            (path + ["observation", "before", "queued"], ""),
            (path + ["observation", "overlap", "lock"], "no lock"),
        ]:
            with self.subTest(keys=keys):
                sample = copy.deepcopy(self.record)
                cursor = sample
                for key in keys[:-1]:
                    cursor = cursor[key]
                cursor[keys[-1]] = value
                with self.assertRaises(ValueError):
                    judge.refunds.verify(sample)

    def test_fallback_must_not_claim_tcp(self):
        with patch("socket.create_connection", side_effect=OSError("loopback absent")):
            status, log = self.call("local", "--require-tcp")
            self.assertEqual(status, 1)
            self.assertIn("unix-stream", log)

    def test_no_credentials(self):
        with patch.dict("os.environ", {"VIRTAX_API": "", "VIRTAX_API_KEY": ""}):
            self.assertEqual(self.call("preflight")[0], 1)

    def test_preflight_conditions(self):
        worker = SimpleNamespace(
            kind="worker",
            membership="serving",
            health="alive",
            held=None,
            placement="included",
        )
        nodes = SimpleNamespace(leader="test", members=[worker])
        with redirect_stdout(io.StringIO()):
            judge.readiness(nodes)
        nodes.members = []
        with self.assertRaises(judge.JudgeFailure):
            judge.readiness(nodes)
        nodes.members = [worker, worker]
        with self.assertRaises(judge.JudgeFailure):
            judge.readiness(nodes)
        nodes.members = [worker]
        worker.health = "dead"
        with self.assertRaises(judge.JudgeFailure):
            judge.readiness(nodes)


if __name__ == "__main__":
    unittest.main()
