import copy
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import pennyglass as pg
import resident

FILES = pg.case_files(pg.HERE / "case")
RECEIPT = json.loads((pg.HERE / "examples/receipt.json").read_text())


class Engine(unittest.TestCase):
    def setUp(self):
        self.reset()

    def reset(self):
        self.session = resident.Session(":memory:")
        self.addCleanup(self.session.db.close)
        self.base = self.session.call(
            {"op": "seed", "seed": FILES["seed.sql"], "freeze": FILES["freeze.sql"]}
        )

    def try_sql(self, sql):
        return self.session.call(
            {
                "op": "try",
                "expected": self.base,
                "candidate": sql,
                "checks": pg.group(FILES, "checks"),
            }
        )

    def test_batch_passes_even_with_corruption(self):
        checks = self.try_sql(FILES["candidates/02-balance"])["checks"]
        self.assertEqual(0, checks["01-batch"]["failed"])
        self.assertEqual(4719, checks["02-invoice"]["failed"])
        self.assertEqual(
            {"id": 1, "expected": 8919, "actual": 8922},
            checks["02-invoice"]["examples"][0],
        )
        with self.assertRaises(ValueError):
            self.try_sql(FILES["candidates/03-apportion"])

    def test_signed_apportionment(self):
        result = self.try_sql(FILES["candidates/03-apportion"])
        self.assertTrue(all(x["failed"] == 0 for x in result["checks"].values()))

    def test_compare_all_sql_to_actual_receipt(self):
        for name, sql in pg.group(FILES, "candidates").items():
            with self.subTest(name=name):
                self.reset()
                self.assertEqual(
                    RECEIPT["branches"][name]["checks"], self.try_sql(sql)["checks"]
                )

    def test_parent_wont_accept_migration(self):
        self.session.call({"op": "advance", "run": "test"})
        with self.assertRaises(ValueError):
            self.try_sql(FILES["candidates/03-apportion"])

    def test_frozen_table_cannot_be_changed(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.try_sql("UPDATE original SET cents=1;")

    def test_fails_on_missing_relation(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.try_sql("SELECT * FROM missing;")

    def test_requires_closed_transaction(self):
        with self.assertRaises(ValueError):
            self.try_sql("BEGIN; CREATE TABLE extra(id);")


class Receipt(unittest.TestCase):
    def test_real_receipt(self):
        self.assertEqual(["03-apportion"], pg.proof(RECEIPT, FILES))

    def test_fail_closed(self):
        for key in (
            "heap",
            "file",
            "verdict",
            "checks",
            "missing",
            "leak",
            "duplicate",
            "sql",
            "parent",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                r = copy.deepcopy(RECEIPT)
                b = r["branches"]["01-truncate"]
                if key in ("heap", "file"):
                    b["before"][key] = "different"
                elif key == "verdict":
                    b[key] = "pass"
                elif key == "checks":
                    del b["checks"]["02-invoice"]
                elif key == "missing":
                    del r["branches"]["03-apportion"]
                elif key == "leak":
                    r["remaining"]["disk"] = ["leftover"]
                elif key == "duplicate":
                    b["machine"] = r["source"]
                elif key == "sql":
                    r["files"]["seed.sql"] = "changed"
                else:
                    r["source_final"]["file"] = "broken"
                pg.proof(r, FILES)

    def test_sweep_is_scoped(self):
        c = Mock()
        with self.assertRaises(ValueError):
            pg.retire(c, "")
        self.assertFalse(c.machine.list.called)
        c.machine.list.side_effect = [[SimpleNamespace(id="x", phase="running")], []]
        c.point.list.return_value = []
        c.disk.list.return_value = []
        pg.retire(c, "1234567812345678")
        c.machine.list.assert_called_with(
            labels={"app": "pennyglass", "run": "1234567812345678"}
        )
        c.machine.stop.assert_called_once_with("x", force=True, wait=True)
        c.machine.remove.assert_called_once_with("x")


class Tenants(unittest.TestCase):
    def test_other_case(self):
        files = pg.case_files(pg.HERE / "tenants")
        report = json.loads((pg.HERE / "examples/tenants.json").read_text())
        self.assertEqual(pg.proof(report, files), ["03-composite"])
        for name, sql in pg.group(files, "candidates").items():
            with self.subTest(name=name):
                session = resident.Session(":memory:")
                self.addCleanup(session.db.close)
                base = session.call(
                    {
                        "op": "seed",
                        "seed": files["seed.sql"],
                        "freeze": files["freeze.sql"],
                    }
                )
                result = session.call(
                    {
                        "op": "try",
                        "expected": base,
                        "candidate": sql,
                        "checks": pg.group(files, "checks"),
                    }
                )
                self.assertEqual(result["checks"], report["branches"][name]["checks"])

    def test_changed_guest_refused(self):
        report = copy.deepcopy(RECEIPT)
        report["resident_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "Guest code changed"):
            pg.proof(report, FILES)

    def test_reused_disk_refused(self):
        report = copy.deepcopy(RECEIPT)
        report["branches"]["02-balance"]["disk"] = report["branches"]["01-truncate"][
            "disk"
        ]
        with self.assertRaisesRegex(ValueError, "Machine or disk reused"):
            pg.proof(report, FILES)


class CompleteAudit(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((pg.HERE / "examples/ledger.json").read_text())

    def test_all_installments(self):
        self.assertEqual(pg.proof(self.report, FILES), ["03-apportion"])

    def test_same_charge_different_schedule(self):
        b = self.report["branches"]["03-apportion"]
        rows = json.loads(b["ledger"])
        rows[1][2], rows[1][4] = rows[1][4], rows[1][2]
        b["ledger"] = json.dumps(rows)
        with self.assertRaisesRegex(ValueError, "independent calculation"):
            pg.proof(self.report, FILES)

    def test_truncated_replay(self):
        self.report["events"].pop()
        with self.assertRaisesRegex(ValueError, "Replay"):
            pg.proof(self.report, FILES)
        self.assertEqual(pg.proof(self.report, FILES, complete=False), ["03-apportion"])

    def test_false_event_details(self):
        self.report["events"][3]["detail"] = "pnt_wrong"
        with self.assertRaisesRegex(ValueError, "Replay"):
            pg.proof(self.report, FILES)

    def test_invalid_event_order(self):
        self.report["events"][2]["ms"] = 1
        with self.assertRaisesRegex(ValueError, "clock"):
            pg.proof(self.report, FILES)

    def test_invalid_boolean_count(self):
        self.report["branches"]["03-apportion"]["checks"]["01-batch"]["failed"] = False
        with self.assertRaisesRegex(ValueError, "violation"):
            pg.proof(self.report, FILES)


if __name__ == "__main__":
    unittest.main()
