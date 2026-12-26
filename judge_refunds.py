"""Judge a recorded refund tree or rebuild its outcomes with real local child processes.

Run beside refunds.py. Only the explicit 'preflight' command imports Virtax.
It issues a single read-only node-list call and never provisions a resource.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import refunds

CUTS = ("request", "writing", "committed", "reply", "unread")
MODES = ("deliver", "abandon", "renumber", "repeat", "split", "parallel")


class JudgeFailure(ValueError):
    pass


def check(condition, message):
    if not condition:
        raise JudgeFailure(message)


def local_requirements():
    check(sys.version_info >= (3, 11), "Use Python 3.11 or newer")
    check(sys.platform == "linux", "This example targets Linux")
    check(sqlite3.sqlite_version_info >= (3, 37), "SQLite 3.37 or newer required")
    check(hasattr(sqlite3.Connection, "serialize"), "SQLite serialization required")
    check(tuple(refunds.CUTS) == CUTS, "Cut catalogue changed")
    check(tuple(refunds.MODES) == MODES, "Policy catalogue changed")


def readiness(nodes):
    check(nodes.leader is not None, "No current control leader")
    workers = [x for x in nodes.members if x.kind == "worker"]
    check(len(workers) == 1, "Expected exactly one worker in this judge setup")
    w = workers[0]
    check(w.health == "alive" and w.membership == "serving", "Worker unavailable")
    check(w.placement == "included" and not w.held, "Worker unavailable for placement")
    print("One serving worker and a control leader. Capacity and image not tested.")


def preflight():
    check(
        all(os.environ.get(k) for k in ("VIRTAX_API", "VIRTAX_API_KEY")),
        "Set the two private SDK variables for this shell",
    )
    from importlib.metadata import version

    check(version("virtax") == "0.1.21", "Use the project's pinned Virtax SDK")
    import virtax as vx

    with vx.Client() as client:
        readiness(client.cluster.nodes())


def grade(arms, cents, require_tcp, verdicts=None):
    """Recompute row multiplicities independently from the five cut positions."""
    check(set(arms) == set(CUTS), "Missing or extra interruption point")
    passes = dict.fromkeys(MODES, 0)
    transports = set()
    print("Observed ledger row counts")
    print(f"{'Cut':<11}", *(f"{k:>9}" for k in MODES))
    for i, cut in enumerate(CUTS):
        observed = arms[cut]
        check(set(observed) == set(MODES), f"Wrong policies at {cut}")
        # Original request survives a service exit only after COMMIT.
        committed = int(i >= 2)
        expected = (1, committed, committed + 1, 1, committed + 2, 1)
        counts = []
        for mode, count in zip(MODES, expected):
            a = observed[mode]
            transports.add(a["before"]["transport"])
            check(a["before"]["clerk"]["cents"] == cents, "Wrong refund amount")
            check(len(a["rows"]) == count, f"Unexpected row count at {cut}/{mode}")
            check(all(n == cents for _, n in a["rows"]), f"Wrong cents at {cut}/{mode}")
            ack = bool(a["receipt"])
            check(ack == (mode != "abandon"), f"Unexpected receipt at {cut}/{mode}")
            success = ack and count == 1
            if verdicts is not None:
                check(verdicts[cut][mode] is success, "Independent outcome mismatch")
            passes[mode] += success
            counts.append(count)
        print(f"{cut:<11}", *(f"{n:>9}" for n in counts))
    check(transports.issubset({"unix-stream", "tcp-loopback"}), "Invalid transport")
    print("Transport at capture or cut:", ", ".join(sorted(transports)))
    if require_tcp:
        check(
            transports == {"tcp-loopback"},
            "Loopback TCP required. Unix fallback observed.",
        )
    print("Single posting with an acknowledgment, by policy")
    for mode in MODES:
        print(f"  {mode:>9}   {passes[mode]}/5")
    print(
        f"Total {sum(passes.values())}/30. A policy must pass all five cuts to release."
    )
    return passes


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "preflight", help="Read only. Check the one-worker judge environment."
    )
    for task in ("local", "verify"):
        q = sub.add_parser(task)
        q.add_argument("--require", choices=MODES)
        q.add_argument("--require-tcp", action="store_true")
        if task == "verify":
            q.add_argument("--receipt", type=Path, required=True)
            q.add_argument("--expect-cents", type=int)
        else:
            q.add_argument("--cents", type=int, default=2196)
    args = p.parse_args(argv)
    try:
        local_requirements()
        if args.command == "preflight":
            preflight()
            return 0
        if args.command == "local":
            check(1 <= args.cents <= 99_999_999, "Expected 1 to 99999999 cents")
            print("LOCAL • independent temporary databases, no VM or snapshot")
            passes = grade(refunds.local(args.cents), args.cents, args.require_tcp)
        else:
            record = json.loads(args.receipt.read_text())
            result = refunds.verify(record)
            cents = record["cents"]
            check(
                args.expect_cents is None or cents == args.expect_cents,
                "Receipt does not match requested refund amount",
            )
            arms = {
                c: {m: y["observation"] for m, y in x["children"].items()}
                for c, x in record["tree"]["children"].items()
            }
            print(
                f"RECORDED • {record['ms']} ms, six points, 36 machines, zero reported leftovers"
            )
            passes = grade(arms, cents, args.require_tcp, result)
        if args.require and passes[args.require] != 5:
            print(f"HOLD {args.require}", file=sys.stderr)
            return 2
        if args.require:
            print(f"RELEASE {args.require} for the five measured cuts")
        return 0
    except Exception as error:
        # Avoid writing SDK messages, endpoints or credentials to a terminal log.
        reason = type(error).__name__
        if isinstance(error, JudgeFailure) or (
            args.command != "preflight" and isinstance(error, ValueError)
        ):
            reason += f" — {error}"
        print(f"{args.command} failed ({reason})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
