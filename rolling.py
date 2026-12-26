"""Enumerate every legal order for a bounded WAL backfill race. Local by default."""

import argparse
import itertools
import json
import sqlite3
import tempfile
from pathlib import Path

import resident
import rolling_guest as guest

HERE = Path(__file__).resolve().parent
LOCAL = "local-sqlite-reseed-v1"
INITIAL = [[1, 1000], [2, 2000], [3, 3000], [4, 4000]]
OPEN = [[1, 863], [2, 2137], [3, 3000], [4, 4000]]


def demand(ok, reason):
    if not ok:
        raise ValueError(reason)


def equal(actual, expected, reason):
    # JSON equality also distinguishes True from 1 and 1.0 from 1.
    demand(
        json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
        reason,
    )


def catalog():
    result = {}
    for policy in guest.COPY:
        for release in ["commit", "rollback"]:
            for a, b in itertools.combinations(range(6), 2):
                order = "".join(
                    "T" if i == a else "M" if i == b else "B" for i in range(6)
                )
                result[f"{policy}-{release}-{order.lower()}"] = [policy, release, order]
    return result


def program():
    """Package the original resident transport and this experiment in one OCI command."""
    core = (HERE / "resident.py").read_text()
    extra = (HERE / "rolling_guest.py").read_text()
    return (
        "import sys,types\n"
        "resident=types.ModuleType('resident')\n"
        "sys.modules['resident']=resident\n"
        f"exec({core!r},vars(resident))\n"
        f"exec({extra!r})\n"
        "resident.Session=Rolling\n"
        "resident.serve()\n"
    )


def files():
    return {
        "seed.sql": guest.SEED,
        "freeze.sql": guest.FREEZE,
        **{"checks/" + k: v for k, v in guest.CHECKS.items()},
        **{"candidates/" + k: json.dumps(v) for k, v in catalog().items()},
    }


def model(policy, release, order):
    """Pure Python reference. Compare every post-event state, including intermediate ones."""
    source = dict(INITIAL)
    shadow = {}
    retired = set()
    steps = []
    next_id = 1

    def save(action):
        steps.append(
            {
                "action": action,
                "wallet": sorted(source.items()),
                "shadow": sorted(shadow.items()),
                "retired": sorted(retired),
            }
        )

    def move(x, y, n):
        source[x] -= n
        source[y] += n
        shadow[x] = source[x]
        shadow[y] = source[y]

    if release == "commit":
        move(1, 2, 137)
    save(release)
    for ev in order:
        if ev == "T":
            move(3, 4, 59)
        elif ev == "M":
            source[4] += source.pop(2)
            shadow[4] = source[4]
            retired.add(2)
            shadow.pop(2, None)
        else:
            i = next_id
            if policy == "overwrite" or (
                i not in shadow and (policy == "ignore" or i not in retired)
            ):
                shadow[i] = dict(INITIAL)[i]
            next_id += 1
            ev += str(i)
        save(ev)
    total = sum(shadow.values())
    mismatch = [
        {"id": i, "expected": source.get(i), "actual": shadow.get(i)}
        for i in sorted(set(source) | set(shadow))
        if source.get(i) != shadow.get(i)
    ]
    return {
        "trace": {"cursor": INITIAL, "checkpoint_busy": [1, 0], "steps": steps},
        "checks": {
            "01-total": {
                "failed": int(total != 10000),
                "examples": []
                if total == 10000
                else [{"expected": 10000, "actual": total}],
            },
            "02-wallet": {"failed": len(mismatch), "examples": mismatch[:3]},
        },
    }


def preflight(status):
    for key, expected in {
        "pinned": True,
        "pending": True,
        "visible": INITIAL,
        "private": OPEN,
        "prefetched": INITIAL[0],
        "role": "ready",
    }.items():
        equal(status[key], expected, "Wrong pre-capture " + key)


def validate_cell(key, case, cell):
    expected = model(*case)
    for field in ["trace", "checks"]:
        equal(
            cell[field],
            expected[field],
            f"{key} disagrees with independent model ({field})",
        )
    if "after" in cell:
        final = expected["trace"]["steps"][-1]["wallet"]
        for name, value in {
            "visible": final,
            "private": final,
            "pending": False,
            "pinned": False,
        }.items():
            equal(cell["after"][name], value, f"{key} wrong final {name}")
    return cell["checks"]["02-wallet"]["failed"] == 0


def cold_control(session, path):
    """A SQLite backup from the observer while the other connection is writing."""
    cold = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        session.db.backup(cold)
        try:
            cold.execute("COMMIT")
        except sqlite3.OperationalError as exc:
            if "no transaction" not in str(exc):
                raise
            can_commit = False
        else:
            can_commit = True
        return {
            "visible": guest.accounts(cold),
            "pending_commit": can_commit,
            "temp_tables": cold.execute(
                "SELECT count(*) FROM sqlite_temp_schema WHERE type='table'"
            ).fetchone()[0],
            "checkpoint_busy": cold.execute(
                "PRAGMA wal_checkpoint(TRUNCATE)"
            ).fetchone()[0],
        }
    finally:
        cold.close()


def local():
    doc = {
        "mode": LOCAL,
        "program": resident.digest(program().encode()),
        "branches": {},
    }
    for name, candidate in catalog().items():
        with tempfile.TemporaryDirectory() as root:
            session = guest.Rolling(Path(root) / "db")
            try:
                base = session.call(
                    {"op": "seed", "seed": guest.SEED, "freeze": guest.FREEZE}
                )
                preflight(base)
                if "control" not in doc:
                    doc["control"] = cold_control(session, Path(root) / "control")
                cell = session.call(
                    {
                        "op": "try",
                        "expected": base,
                        "candidate": json.dumps(candidate),
                        "checks": guest.CHECKS,
                    }
                )
                validate_cell(name, candidate, cell)
                doc["branches"][name] = {k: cell[k] for k in ["trace", "checks"]}
            finally:
                session.close()
    return doc


def verify(doc):
    cases = catalog()
    demand(set(doc["branches"]) == set(cases), "Incomplete schedule matrix")
    if doc.get("mode") == LOCAL:
        demand(
            set(doc) == {"mode", "program", "branches", "control"},
            "Unexpected local fields",
        )
        demand(
            doc["program"] == resident.digest(program().encode()), "Changed experiment"
        )
        equal(
            doc["control"],
            {
                "visible": INITIAL,
                "pending_commit": False,
                "temp_tables": 0,
                "checkpoint_busy": 0,
            },
            "Cold control mismatch",
        )
        demand(
            all(set(b) == {"trace", "checks"} for b in doc["branches"].values()),
            "Unexpected local branch fields",
        )
    else:
        import pennyglass as pg

        pg.proof(doc, files(), guest=program())
        preflight(doc["base"])
        source = doc["source_final"]
        for k, v in {
            "visible": INITIAL,
            "private": INITIAL,
            "pending": False,
            "pinned": False,
        }.items():
            equal(source[k], v, "Source diverged in " + k)
    summary = {p: {"pass_count": 0, "hidden": 0, "wrong": 0} for p in guest.COPY}
    for key, case in cases.items():
        cell = doc["branches"][key]
        passes = validate_cell(key, case, cell)
        bucket = summary[case[0]]
        bucket["pass_count"] += int(passes)
        bucket["wrong"] += int(not passes)
        bucket["hidden"] += int(
            not passes and cell["checks"]["01-total"]["failed"] == 0
        )
    return summary


def measurement(doc):
    """Derive all published timings from a complete event log, without wall-clock dates."""
    verify(doc)
    demand("mode" not in doc, "Expected a Virtax receipt")
    times = {event["action"]: event["ms"] for event in doc["events"]}
    demand(times["RUN"] == 0, "Nonzero start")
    capture = doc["capture_ms"]
    demand(
        type(capture) is int
        and 0 <= capture <= times["CAPTURE"] - times["HEAP WITNESS"] + 1,
        "Impossible capture duration",
    )
    rows = {}
    for name, cell in doc["branches"].items():
        ready = cell["ready_ms"]
        fork = times["FORK " + name]
        end = times[cell["verdict"].upper() + " " + name]
        demand(
            type(ready) is int and 0 <= ready <= fork - times["SOURCE COMMIT"] + 1,
            "Impossible ready duration",
        )
        demand(
            cell["before"]["sqlite"]
            == cell["after"]["sqlite"]
            == doc["base"]["sqlite"],
            "SQLite version changed",
        )
        rows[name] = {
            "machine": cell["machine"],
            "disk": cell["disk"],
            "ready": ready,
            "fork": fork,
            "end": end,
        }
    active = peak = 0
    for event in doc["events"]:
        name = event["action"]
        if name.startswith("FORK "):
            active += 1
        if name.startswith(("PASS ", "FAIL ")):
            active -= 1
        peak = max(peak, active)
    ready = sorted(r["ready"] for r in rows.values())
    # Nearest-rank percentiles. 'window' includes per-fork checks and retirement.
    return {
        "run": doc["run"],
        "point": doc["point"],
        "marker": doc["base"]["heap"],
        "capture": capture,
        "p50": ready[44],
        "p95": ready[85],
        "peak": peak,
        "elapsed": times["ACCEPTED"],
        "window": max(r["end"] for r in rows.values()) - times["SOURCE COMMIT"],
        "rows": rows,
    }


def benchmark(root=HERE / "examples"):
    baseline = json.loads((root / "rolling.json").read_text())
    demand(baseline.get("mode") == LOCAL, "Expected local baseline")
    verify(baseline)
    records = []
    identities = set()
    for n in range(1, 4):
        doc = json.loads((root / f"matrix-{n}.json").read_text())
        stats = measurement(doc)
        for key in ["point", "run", "marker"]:
            demand(stats[key] not in identities, "Duplicate run identity")
            identities.add(stats[key])
        for k, cell in doc["branches"].items():
            for field in ["machine", "disk"]:
                demand(cell[field] not in identities, "Repeated branch identity")
                identities.add(cell[field])
            equal(
                {f: cell[f] for f in ["trace", "checks"]},
                baseline["branches"][k],
                "Local and restored states disagree",
            )
        records.append(stats)
    return doc, records


def render_html(doc, records=None):
    template = (HERE / "rolling.html").read_text()
    data = {
        "local": doc.get("mode") == LOCAL,
        "summary": verify(doc),
        "records": records
        if records is not None
        else ([] if doc.get("mode") == LOCAL else [measurement(doc)]),
        "copy": guest.COPY,
        "cases": catalog(),
        "branches": {
            k: {field: v[field] for field in ["checks", "trace"]}
            for k, v in doc["branches"].items()
        },
    }
    packed = json.dumps(data, separators=(",", ":"), sort_keys=True).replace(
        "<", "\\u003c"
    )
    return template.replace("/* MATRIX */", packed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["local", "verify", "run", "benchmark"])
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--html", type=Path)
    parser.add_argument("--jobs", type=int, choices=[1, 2, 3], default=3)
    parser.add_argument("--require", choices=list(guest.COPY), default="retired")
    args = parser.parse_args()
    if args.mode in ("run", "verify") and args.receipt is None:
        parser.error("Provide --receipt")
    if args.html and (args.html.exists() or args.html.suffix != ".html"):
        parser.error("Use a fresh .html file")
    if (
        args.mode in ("run", "local")
        and args.receipt
        and (args.receipt.exists() or args.receipt.suffix != ".json")
    ):
        parser.error("Choose a new .json file")
    if args.mode == "run":
        import pennyglass as pg

        pg.run_case(files(), args.receipt, args.jobs, guest=program())
    records = None
    if args.mode == "benchmark":
        if args.receipt:
            parser.error("benchmark reads the bundled runs")
        doc, records = benchmark()
        print(
            "270 distinct forks · 1,890 recorded states agree with local SQLite and the independent model"
        )
        print("  run ID          peak  capture   p50    p95   matrix   total")
        for r in records:
            print(
                f"{r['run']}  {r['peak']:>2}  {r['capture']:>4} ms  {r['p50']:>3}ms  {r['p95']:>3}ms  {r['window'] / 1000:.3f}s  {r['elapsed'] / 1000:.3f}s"
            )
    elif args.mode == "local":
        doc = local()
    else:
        doc = json.loads(args.receipt.read_text())
    summary = verify(doc)
    if args.mode == "local" and args.receipt:
        with args.receipt.open("x") as out:
            json.dump(doc, out, sort_keys=True, separators=(",", ":"))
    if args.html:
        with args.html.open("x") as out:
            out.write(render_html(doc, records))
    print(
        "Local SQLite · fresh fixture per schedule"
        if doc.get("mode") == LOCAL
        else "Virtax · recorded fork matrix"
    )
    for policy, s in summary.items():
        print(
            f"{policy:10} {s['pass_count']:2}/30 passed    {s['hidden']:2} wrong despite matching totals"
        )
    if summary[args.require]["wrong"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
