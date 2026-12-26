"""Rehearse competing SQL migrations on branches of the same live microVM."""

import argparse
import concurrent.futures
import datetime
import json
import re
import secrets
import threading
import time
from pathlib import Path

import virtax as vx

import audit
import resident

HERE = Path(__file__).resolve().parent
IMAGE = "docker.io/library/python:3.13-alpine"
LOCK = threading.Lock()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def case_files(root):
    files = {}
    for name in ("seed.sql", "freeze.sql"):
        files[name] = (root / name).read_text()
    for folder in ("checks", "candidates"):
        paths = sorted((root / folder).glob("*.sql"))
        require(0 < len(paths) <= 12, "Provide 1–12 SQL files in " + folder)
        for p in paths:
            require(
                re.fullmatch("[a-z0-9-]{1,32}", p.stem),
                "Use short lowercase SQL file names",
            )
            files[folder + "/" + p.stem] = p.read_text()
    require(all(v.strip() for v in files.values()), "Empty SQL file")
    require(len(json.dumps(files)) < 450000, "Case exceeds the 450 KB budget")
    return files


def group(files, folder):
    return {k.split("/")[1]: v for k, v in files.items() if k.startswith(folder + "/")}


def labels(run):
    require(re.fullmatch("[a-f0-9]{16}", run), "Invalid run ID")
    return {"app": "pennyglass", "run": run}


def inventory(c, run):
    return {
        kind: [str(obj.id) for obj in getattr(c, kind).list(labels=labels(run))]
        for kind in ("machine", "point", "disk")
    }


def retire(c, run):
    """Re-list each type after removing its dependents. Never delete by a human name."""
    for _ in range(3):
        for kind in ("machine", "point", "disk"):
            service = getattr(c, kind)
            for obj in service.list(labels=labels(run)):
                try:
                    if kind == "machine" and obj.phase != "stopped":
                        c.machine.stop(obj.id, force=True, wait=True)
                    service.remove(obj.id)
                except (vx.Missing, vx.Conflict):
                    pass
        left = inventory(c, run)
        if not any(left.values()):
            return left
        time.sleep(0.5)
    raise RuntimeError("Resources still live: " + json.dumps(left))


def rpc(c, mid, msg):
    output, err = bytearray(), bytearray()
    code = None
    with c.inside.exec(
        mid, ["python3", "-c", resident.PROBE], timeout=datetime.timedelta(seconds=22)
    ) as stream:
        stream.send(vx.Chunk(bytes=json.dumps(msg).encode()))
        stream.end()
        for packet in stream:
            if isinstance(packet, vx.Output):
                output.extend(packet.bytes)
            elif isinstance(packet, vx.Errors):
                err.extend(packet.bytes)
            elif isinstance(packet, vx.Exited):
                code = packet.code
    require(code == 0, f"Guest returned {code}: " + err.decode(errors="replace")[:200])
    result = json.loads(output)
    if "error" in result:
        raise ValueError(result["error"])
    return result


def verify_events(report, accepted, complete):
    """Match the measured replay to resource IDs, the SQL checks and the final gate."""
    rows = report["events"]
    expect = {
        "RUN": report["run"],
        "LIVE": report["source"],
        "HEAP WITNESS": report["base"]["heap"],
        "CAPTURE": report["point"],
        "SOURCE COMMIT": report["source_after"]["file"][:16],
        "SOURCE INTACT": report["source_final"]["file"][:16],
        "RETIRED": "0 machines / 0 points / 0 disks",
    }
    for name, b in report["branches"].items():
        expect["FORK " + name] = b["machine"]
        expect[b["verdict"].upper() + " " + name] = "   ".join(
            k + "=" + str(v["failed"]) for k, v in sorted(b["checks"].items())
        )
    if complete:
        expect["ACCEPTED"] = ", ".join(accepted) or "none"
    require(
        len(rows) == len(expect) and {r["action"]: r["detail"] for r in rows} == expect,
        "Replay disagrees with evidence",
    )
    stamps = [r["ms"] for r in rows]
    require(
        all(type(v) is int and v >= 0 for v in stamps) and stamps == sorted(stamps),
        "Invalid replay clock",
    )
    order = [r["action"] for r in rows]
    require(
        order[:5] == ["RUN", "LIVE", "HEAP WITNESS", "CAPTURE", "SOURCE COMMIT"],
        "Invalid capture order",
    )
    end = ["SOURCE INTACT", "RETIRED"] + (["ACCEPTED"] if complete else [])
    require(order[-len(end) :] == end, "Invalid cleanup order")
    for name, b in report["branches"].items():
        require(
            order.index("FORK " + name)
            < order.index(b["verdict"].upper() + " " + name),
            "Verdict before fork",
        )


def proof(report, files, *, complete=True, guest=None):
    """Offline consistency checks. These do not authenticate statements from the host."""
    labels(report["run"])
    require(report["files"] == digests(files), "SQL files changed")
    require(
        report["resident_sha256"]
        == resident.digest(
            guest.encode() if guest is not None else (HERE / "resident.py").read_bytes()
        ),
        "Guest code changed",
    )
    base = report["base"]
    fresh = report["source_after"]
    require(
        base["role"] == "ready" and fresh["role"] == "source", "Parent did not advance"
    )
    require(
        base["file"] != fresh["file"]
        and base["heap"] == fresh["heap"]
        and base["memory"] == fresh["memory"],
        "Source witness failed",
    )
    require(fresh == report["source_final"], "Candidate write reached source")
    require(
        report["remaining"] == {"machine": [], "disk": [], "point": []},
        "Cleanup incomplete",
    )
    require(report["point"].startswith("pnt_"), "Missing point")
    branches = report["branches"]
    require(
        sorted(branches) == sorted(group(files, "candidates")),
        "Incomplete candidate set",
    )
    ids = {report["source"], report["disk"], report["point_disk"]}
    require(
        len(ids) == 3
        and report["source"].startswith("mch_")
        and all(report[k].startswith("dsk_") for k in ("disk", "point_disk")),
        "Invalid source references",
    )
    for b in branches.values():
        require(
            b["point"] == report["point"] and b["copied_from"] == report["point_disk"],
            "Unexpected fork parent",
        )
        require(
            b["machine"].startswith("mch_") and b["disk"].startswith("dsk_"),
            "Invalid branch references",
        )
        require(
            b["machine"] not in ids and b["disk"] not in ids, "Machine or disk reused"
        )
        ids.update([b["machine"], b["disk"]])
        require(b["before"] == base, "Different fork input")
        require(
            b["after"]["file"] != fresh["file"],
            "Branch unexpectedly matches source-only write",
        )
        require(
            b["after"]["heap"] == base["heap"]
            and b["after"]["memory"] == base["memory"]
            and b["after"]["role"] == "spent",
            "Reference state changed",
        )
        require(sorted(b["checks"]) == sorted(group(files, "checks")), "Missing check")
        for check in b["checks"].values():
            require(
                type(check["failed"]) is int
                and check["failed"] >= 0
                and len(check["examples"]) == min(3, check["failed"]),
                "Invalid violation count",
            )
        expected = (
            "pass" if all(x["failed"] == 0 for x in b["checks"].values()) else "fail"
        )
        require(expected == b["verdict"], "Verdict inconsistent")
    if "audit_sql" in report or any("ledger" in b for b in branches.values()):
        require(report.get("audit_sql") == audit.SIGNATURE, "Audit SQL changed")
        audit.verify(branches)
    accepted = [
        name for name in sorted(branches) if branches[name]["verdict"] == "pass"
    ]
    verify_events(report, accepted, complete)
    return accepted


def digests(files):
    return {k: resident.digest(v.encode()) for k, v in files.items()}


def run_case(files, path, jobs, *, invoices=False, guest=None):
    boot = guest if guest is not None else (HERE / "resident.py").read_text()
    run = secrets.token_hex(8)
    report = {
        "run": run,
        "image": IMAGE,
        "resident_sha256": resident.digest(boot.encode()),
        "files": digests(files),
        "branches": {},
        "events": [],
        "utc": datetime.datetime.now(datetime.UTC).isoformat(),
    }
    checks = group(files, "checks")
    if invoices:
        require(
            files == case_files(HERE / "case"),
            "Invoice audit requires the bundled case",
        )
        report["audit_sql"] = audit.SIGNATURE
        checks[audit.KEY] = audit.QUERY
    start = time.monotonic()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)

    def log(action, detail):
        with LOCK:
            ms = round((time.monotonic() - start) * 1000)
            print(f"{ms / 1000:7.3f}s   {action:<16} {detail}", flush=True)
            report["events"].append({"ms": ms, "action": action, "detail": detail})
            tmp = path.with_name(path.name + "." + run + ".pending")
            with tmp.open("x") as out:
                out.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            tmp.replace(path)

    def tag(suffix):
        return {"name": "pg-" + run[:8] + "-" + suffix, "labels": labels(run)}

    log("RUN", run)
    with vx.Client() as c:
        try:
            image = c.image.oci(IMAGE, **tag("source"))
            report["disk"] = str(image.disk)
            source = c.machine.create(
                image,
                command=["python3", "-u", "-c", boot],
                cpus=1,
                memory=384 * vx.MiB,
                wait=True,
                **tag("source"),
            ).machine
            mid = report["source"] = str(source.id)
            log("LIVE", mid)
            base = report["base"] = rpc(
                c,
                mid,
                {
                    "op": "seed",
                    "seed": files["seed.sql"],
                    "freeze": files["freeze.sql"],
                },
            )
            log("HEAP WITNESS", base["heap"])
            t = time.monotonic()
            snap = c.machine.capture(mid, wait=True, **tag("anchor"))
            report["capture_ms"] = round(1000 * (time.monotonic() - t))
            pid = report["point"] = str(snap.id)
            boot_disk = report["point_disk"] = str(
                next(d.disk for d in snap.disks if d.name == "boot")
            )
            log("CAPTURE", pid)
            report["source_after"] = rpc(c, mid, {"op": "advance", "run": run})
            log("SOURCE COMMIT", report["source_after"]["file"][:16])

            def branch(item):
                name, sql = item
                with vx.Client() as arm:
                    begin = time.monotonic()
                    disk = arm.disk.copy(boot_disk, wait=True, **tag(name))
                    fork = arm.machine.create(
                        vx.FromPoint(point=pid, disk=disk.id), wait=True, **tag(name)
                    ).machine
                    elapsed = round(1000 * (time.monotonic() - begin))
                    log("FORK " + name, str(fork.id))
                    result = rpc(
                        arm,
                        str(fork.id),
                        {
                            "op": "try",
                            "expected": base,
                            "candidate": sql,
                            "checks": checks,
                        },
                    )
                    if invoices:
                        audit.extract(result)
                    passed = all(x["failed"] == 0 for x in result["checks"].values())
                    result.update(
                        verdict="pass" if passed else "fail",
                        machine=str(fork.id),
                        disk=str(disk.id),
                        point=pid,
                        copied_from=boot_disk,
                        ready_ms=elapsed,
                    )
                    with LOCK:
                        report["branches"][name] = result
                    arm.machine.stop(fork.id, force=True, wait=True)
                    arm.machine.remove(fork.id, disks="boot")
                    log(
                        result["verdict"].upper() + " " + name,
                        "   ".join(
                            k + "=" + str(v["failed"])
                            for k, v in result["checks"].items()
                        ),
                    )

            with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
                list(pool.map(branch, group(files, "candidates").items()))
            report["source_final"] = rpc(c, mid, {"op": "observe"})
            require(report["source_after"] == report["source_final"], "Source changed")
            log("SOURCE INTACT", report["source_final"]["file"][:16])
        finally:
            report["remaining"] = retire(c, run)
            log("RETIRED", "0 machines / 0 points / 0 disks")
    accepted = proof(report, files, complete=False, guest=guest)
    log("ACCEPTED", ", ".join(accepted) or "none")
    return accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["run", "verify", "sweep"])
    parser.add_argument("--case", type=Path, default=HERE / "case")
    parser.add_argument("--receipt", type=Path, default=Path("run.json"))
    parser.add_argument("--jobs", choices=(1, 2, 3), default=3, type=int)
    parser.add_argument("--run-id")
    parser.add_argument(
        "--audit-invoices",
        action="store_true",
        help="Retain every installment for the bundled invoice case",
    )
    parser.add_argument(
        "--html", type=Path, help="Write an interactive offline inspection page."
    )
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--require", help="Exit 2 unless this candidate passed.")
    args = parser.parse_args()
    if args.mode == "sweep":
        if not args.run_id:
            parser.error("Supply the 16-digit run ID")
        with vx.Client() as c:
            print((retire if args.apply else inventory)(c, args.run_id))
        return
    files = case_files(args.case)
    if args.html and (args.html.suffix != ".html" or args.html.exists()):
        parser.error("Choose a new .html output")
    if args.mode == "run":
        if args.receipt.exists():
            parser.error("Choose a new receipt path")
        require(args.receipt.suffix == ".json", "Choose a .json receipt")
        accepted = run_case(
            files, args.receipt, args.jobs, invoices=args.audit_invoices
        )
    else:
        recorded = json.loads(args.receipt.read_text())
        if args.audit_invoices:
            require("audit_sql" in recorded, "Receipt has no invoice evidence")
        accepted = proof(recorded, files)
        print("Receipt consistent. Passing:", ", ".join(accepted) or "none")
    if args.html:
        require(args.html.suffix == ".html", "Choose an .html output")
        require(not args.html.exists(), "Choose a new .html output")
        payload = json.dumps(
            {"report": json.loads(args.receipt.read_text()), "files": files},
            ensure_ascii=True,
        ).replace("<", r"\u003c")
        args.html.write_text(
            (HERE / "glass.html").read_text().replace("/* CASE DATA */", payload)
        )
    if not accepted or args.require and args.require not in accepted:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
