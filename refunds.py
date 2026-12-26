"""Capture a split request, fork five interruption points, explore six responses to each."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import tempfile
import time
from pathlib import Path

from refund_guest import CUTS, MODES, Refund, require
from resident import digest

HERE = Path(__file__).resolve().parent
KIND = "pennyglass-refunds-v1"


def boot():
    code = (HERE / "refund_guest.py").read_text()
    transport = (HERE / "resident.py").read_text()
    return (
        "import types\nr=types.ModuleType('resident')\nexec("
        + repr(transport)
        + ",vars(r))\n"
        + code
        + "\nr.Session=Refund\nr.serve()\n"
    )


def eq(a, b, label):
    require(json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True), label)


def valid_key(x):
    require(
        isinstance(x, str) and re.fullmatch("[0-9a-f]{24}", x), "Invalid intent key"
    )


def check_state(root, s, i):
    # Independent of the database. Reconstruct what can be pending, visible
    # through a new connection and observable on each side of the byte stream.
    k = root["clerk"]["key"]
    valid_key(k)
    n = root["clerk"]["cents"]
    require(type(n) is int and 0 < n < 100000000, "Invalid refund")
    require(re.fullmatch("[0-9a-f]{32}", root["heap"]), "Process witness")
    require(root["transport"] in ("tcp-loopback", "unix-stream"), "Transport")
    pid = root["service"]["pid"]
    require(type(pid) is int and pid > 0, "Child pid")
    backup = s["sqlite_backup"]["sha256"]
    require(re.fullmatch("[0-9a-f]{64}", backup), "Backup hash")
    require(
        (root["sqlite_backup"]["sha256"] == backup) == (i < 2),
        "Backup and commit disagree",
    )
    response = f"RECEIPT:{k}{n:08d}"
    eq(
        s,
        {
            "cut": CUTS[i],
            "heap": root["heap"],
            "transport": root["transport"],
            "service": {
                "pid": pid,
                "received": k[:7],
                "pending": i == 1,
                "staged": 0 if i == 0 else n,
            },
            "clerk": {
                "key": k,
                "cents": n,
                "phase": "pending",
                "read": response[:11] if i >= 3 else "",
            },
            "rows": [[k, n]] if i >= 2 else [],
            "queued": response[11:] if i == 4 else "",
            "sqlite_backup": {
                "sha256": backup,
                "open_transaction": False,
                "rows": [[k, n]] if i >= 2 else [],
            },
        },
        "Cut state " + CUTS[i],
    )


def exact(data, keys):
    require(
        type(data) is dict and set(data) == set(keys.split()),
        "Unexpected keys: " + keys,
    )


def check_result(root, before, arm, mode):
    exact(arm, "before mode receipt rows overlap")
    eq(arm["mode"], mode, "Wrong policy")
    eq(arm["before"], before, "Wrong point")
    i = CUTS.index(before["cut"])
    k = root["clerk"]["key"]
    n = root["clerk"]["cents"]
    keys = {k} if (i >= 2 or mode in ("repeat", "deliver")) else set()
    expected = ""
    if mode != "abandon":
        retry = k if mode not in ("renumber", "split") else arm["receipt"][8:32]
        valid_key(retry)
        require(
            (retry != k) == (mode in ("renumber", "split")), "Unexpected intent key"
        )
        expected = f"RECEIPT:{retry}{n:08d}"
        keys.add(retry)
    if mode in ("parallel", "split"):
        pair = arm["overlap"]
        exact(pair, "first second lock receipt")
        require(
            pair["lock"] == "SQLITE_BUSY"
            and type(pair["first"]) is int
            and type(pair["second"]) is int
            and pair["first"] != pair["second"]
            and min(pair["first"], pair["second"]) > 0,
            "Expected two contending processes",
        )
        second = pair["receipt"][8:32]
        valid_key(second)
        require(
            second == k if mode == "parallel" else second not in (k, retry),
            "Second intent",
        )
        eq(pair["receipt"], f"RECEIPT:{second}{n:08d}", "Second acknowledgment")
        keys.add(second)
    else:
        eq(arm["overlap"], None, "Unexpected second worker")
    eq(arm["receipt"], expected, "Response")
    eq(arm["rows"], [[key, n] for key in sorted(keys)], "Ledger")
    return len(keys) == 1 and bool(expected)


def local(n):
    # Independent SQLite and socket control for every trial. No snapshots.
    data = {}
    for i, cut in enumerate(CUTS):
        data[cut] = {}
        for m in MODES:
            with tempfile.TemporaryDirectory() as t, Refund(Path(t) / "orders.db") as r:
                root = r.call({"op": "seed", "cents": n})
                check_state(root, root, 0)
                state = r.call({"op": "cut", "at": cut})
                check_state(root, state, i)
                arm = r.call({"op": "settle", "mode": m})
                check_result(root, state, arm, m)
                data[cut][m] = arm
    return data


def verify(r):
    exact(r, "format run image guest cents tree initial remaining ms")
    require(type(r["ms"]) is int and r["ms"] > 0, "Runtime")
    operation_ms = []
    require(
        r["format"] == KIND and re.fullmatch("[0-9a-f]{16}", r["run"]), "Run identity"
    )
    require(r["guest"] == digest(boot().encode()), "Guest program has changed")
    require(r["image"] == "docker.io/library/python:3.13-alpine", "Guest image")
    root = r["initial"]
    check_state(root, root, 0)
    eq(r["cents"], root["clerk"]["cents"], "Amount")
    proof = r["tree"]
    machine_ids = set()
    disk_ids = set()
    point_ids = set()

    def unique(item, pool):
        prefix = (
            "mch_" if pool is machine_ids else "dsk_" if pool is disk_ids else "pnt_"
        )
        require(
            isinstance(item, str) and re.fullmatch(prefix + r"[a-f0-9]{20}", item),
            "Invalid resource ID",
        )
        require(
            isinstance(item, str) and item.strip() and item not in pool,
            "Duplicate or missing ID",
        )
        pool.add(item)

    def node(a, src=None, *, snap=True):
        shape = "machine disk"
        if src is not None:
            shape += " copy origin fork_ms"
            operation_ms.append(a["fork_ms"])
        if snap:
            operation_ms.append(a["snapshot_ms"])
            shape += " point image snapshot_ms control after children"
            if src is not None:
                shape += " state resume"
        else:
            shape += " observation"
        exact(a, shape)
        unique(a["machine"], machine_ids)
        unique(a["disk"], disk_ids)
        if src is not None:
            eq(a["origin"], src["point"], "Parent point")
            eq(a["copy"], src["image"], "Parent boot disk")
            require(type(a["fork_ms"]) is int and a["fork_ms"] >= 0, "Fork time")
        if snap:
            unique(a["point"], point_ids)
            unique(a["image"], disk_ids)
            require(
                type(a["snapshot_ms"]) is int and a["snapshot_ms"] >= 0, "Point time"
            )

    node(proof)

    def intact(a, base):
        check_result(root, base, a["control"], "deliver")
        eq(
            a["after"],
            {k: a["control"][k] for k in ("rows", "receipt")},
            "Parent changed",
        )

    intact(proof, root)
    eq(sorted(proof["children"]), sorted(CUTS), "Missing cuts")
    result = {}
    for i, k in enumerate(CUTS):
        p = proof["children"][k]
        node(p, proof)
        eq(p["resume"], root, "Root resume")
        state = p["state"]
        check_state(root, state, i)
        intact(p, state)
        eq(sorted(p["children"]), sorted(MODES), "Missing interventions")
        result[k] = {}
        for mode in MODES:
            b = p["children"][mode]
            node(b, p, snap=False)
            result[k][mode] = check_result(root, state, b["observation"], mode)
    hashes = [
        proof["children"][cut]["state"]["sqlite_backup"]["sha256"] for cut in CUTS
    ]
    eq(hashes, [hashes[0]] * 2 + [hashes[2]] * 3, "SQL backup control")
    eq(r["remaining"], {"machine": [], "point": [], "disk": []}, "Cleanup")
    require(
        len(point_ids) == 6 and len(machine_ids) == 36 and len(disk_ids) == 42,
        "Tree shape",
    )
    # These operations are serial. Allow nearest-ms rounding per call.
    require(
        sum(operation_ms) <= r["ms"] + len(operation_ms),
        "Durations exceed elapsed time",
    )
    return result


def run(path, n):
    import pennyglass as pg
    import virtax as vx

    token = secrets.token_hex(8)
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.touch(exist_ok=False)
    start = time.monotonic()
    script = boot()
    r = {
        "format": KIND,
        "run": token,
        "image": pg.IMAGE,
        "guest": digest(script.encode()),
        "cents": n,
        "tree": {},
    }

    def note(*args):
        r["ms"] = round((time.monotonic() - start) * 1000)
        print(f"{r['ms']:6d} ms", *args, flush=True)
        tmp = path.with_name(path.name + "." + token + ".pending")
        with tmp.open("x") as out:
            json.dump(r, out, indent=2, sort_keys=True)
        tmp.replace(path)

    def tag(s):
        return {"name": "pg-" + token[:8] + "-" + s, "labels": pg.labels(token)}

    note("RUN", token)
    with vx.Client() as c:

        def invoke(a, op, **opts):
            return pg.rpc(c, a["machine"], dict(op=op, **opts))

        def point(a, name):
            t = time.monotonic()
            p = c.machine.capture(a["machine"], wait=True, **tag(name))
            a.update(
                point=str(p.id),
                image=str(next(d.disk for d in p.disks if d.name == "boot")),
                snapshot_ms=round((time.monotonic() - t) * 1000),
                children={},
            )
            note("CAPTURE", name, a["point"])

        def fork(p, name, label):
            t = time.monotonic()
            d = c.disk.copy(p["image"], wait=True, **tag(name))
            m = c.machine.create(
                vx.FromPoint(point=p["point"], disk=d.id), wait=True, **tag(name)
            ).machine
            v = {
                "origin": p["point"],
                "copy": p["image"],
                "disk": str(d.id),
                "machine": str(m.id),
                "fork_ms": round((time.monotonic() - t) * 1000),
            }
            p["children"][label] = v
            return v

        def done(v):
            c.machine.stop(v["machine"], force=True, wait=True)
            c.machine.remove(v["machine"], disks="boot")

        try:
            image = c.image.oci(pg.IMAGE, **tag("root"))
            m = c.machine.create(
                image,
                command=["python3", "-u", "-c", script],
                cpus=1,
                memory=384 * vx.MiB,
                wait=True,
                **tag("root"),
            ).machine
            a = r["tree"]
            a.update(machine=str(m.id), disk=str(image.disk))
            initial = r["initial"] = invoke(a, "seed", cents=n)
            check_state(initial, initial, 0)
            note("PENDING", initial["transport"], initial["heap"])
            point(a, "anchor")
            a["control"] = invoke(a, "settle", mode="deliver")
            for i, cut in enumerate(CUTS):
                p = fork(a, "step-" + cut, cut)
                p["resume"] = invoke(p, "check")
                eq(p["resume"], initial, "Root not resumed")
                state = p["state"] = invoke(p, "cut", at=cut)
                check_state(initial, state, i)
                point(p, "stop-" + cut)
                p["control"] = invoke(p, "settle", mode="deliver")
                for mode in MODES:
                    b = fork(p, cut + "-" + mode, mode)
                    out = b["observation"] = invoke(b, "settle", mode=mode)
                    cleared = check_result(initial, state, out, mode)
                    note(
                        "RELEASE" if cleared else "HOLD",
                        cut,
                        mode,
                        len(out["rows"]),
                        "postings",
                        b["machine"],
                    )
                    done(b)
                p["after"] = invoke(p, "final")
                done(p)
            a["after"] = invoke(a, "final")
        finally:
            r["remaining"] = pg.retire(c, token)
            note("RETIRED", r["remaining"])
    print(verify(r))
    return r


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["run", "verify", "local"])
    ap.add_argument(
        "--cents",
        type=int,
        help="Amount for a new run (default 2196) or expected value on verify",
    )
    ap.add_argument("--receipt", type=Path)
    args = ap.parse_args()
    if args.action != "verify" and args.cents is None:
        args.cents = 2196
    if args.cents is not None and not 0 < args.cents < 100000000:
        ap.error("Expected 1 to 99999999 cents")
    if args.action != "local" and not args.receipt:
        ap.error("--receipt required")
    if args.action == "run":
        run(args.receipt, args.cents)
    elif args.action == "verify":
        saved = json.loads(args.receipt.read_text())
        results = verify(saved)
        if args.cents is not None:
            eq(saved["cents"], args.cents, "Requested amount mismatch")
        for k, v in results.items():
            print(k, v)
    else:
        evidence = local(args.cents)
        for cut, modes in evidence.items():
            print(cut, {m: len(v["rows"]) for m, v in modes.items()})
