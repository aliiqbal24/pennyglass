# Pennyglass

[Replay a refund](https://aliiqbal24.github.io/pennyglass/refunds.html) · [Watch the film · 2m40s](https://aliiqbal24.github.io/pennyglass/demo.mp4) · [Verify locally](REPLAY.md) · [Download the project](https://aliiqbal24.github.io/pennyglass/Pennyglass.zip)

**A $21.96 refund just cost $65.88.** The service committed the payment, then died before the app got a reply. Two workers tried to recover it. Each generated a new ID.

Open the [replay](https://aliiqbal24.github.io/pennyglass/refunds.html) and select **Reuse one key twice**. Both workers contend for a write lock. Each gets the same 40-byte receipt. Only $21.96 reaches the ledger. Now choose **One new key** and move the interruption between **Write open** and **Committed**. The caller sees silence either way. The ledger changes by $21.96.

Pennyglass lets you fork a running system at a decision, try different recoveries and fail a build if even one measured case breaks. The replay uses real microVM experiments and synthetic money. It never connects to a payment service.

![One pending request fans out to five interruption points and six recovery choices, with three resulting rows on the receipt](examples/refunds.png)

## What a database backup misses

The last three interruptions have **byte-identical SQLite backups**. At one stop the service has sent nothing. At the next, the app has read 11 bytes. At the last, the remaining 29 bytes are sitting in the kernel. Changing the recovery code on a static copy of the database cannot test what happens when the original connection resumes.

1. An app sends a 32-byte request to a separate process over TCP loopback. After seven bytes are read, the controller captures the entire running Virtax machine.
2. For each interruption it copies the point’s boot disk and restores a machine from the point. It checks the pending request, advances to the chosen stop, then **captures the restored machine again**.
3. Six more restores from each stop try different outcomes. In the two-worker cases, worker A holds an open transaction until B actually reports `SQLITE_BUSY`. Only then can A finish and B proceed. The lock order is deliberate. No random scheduler race is required.
4. All six parents, including the original, finish normally as controls. The verifier checks their final state, the disk and machine relationships, the message bytes, the SQLite snapshots, the two writers and the resource inventory. The guest has a local ledger. Nothing rolls back an outside payment.

| Amount | Successful outcomes | Elapsed incl. cleanup | Receipt |
|---|---:|---:|---|
| $21.96 | 17 / 30 | 31.588 s | [JSON](examples/refunds.json) · [log](examples/refunds-log.txt) |
| $0.01 | 17 / 30 | 30.095 s | [JSON](examples/refunds-cent.json) |
| $999,999.99 | 17 / 30 | 31.819 s | [JSON](examples/refunds-limit.json) |

Success requires one posting **and** an acknowledgment. The failures are the test finding unsafe policies. Three complete trials on one local nested-KVM worker produced 90 outcomes. Each created 36 machines, six points and 42 disk identities and reported no leftovers. A separate startup stalled before the upper-bound experiment began. We cleaned up and repeated it from a fresh worker. These times describe the completed runs only. Earlier development fixtures are excluded.

### Try it in a terminal

Linux, Python 3.11+ and SQLite 3.37+ with serialization. Run from the repository root. The first command checks evidence. The second re-creates the cases with local child processes and temporary ledgers. Neither needs cloud access or an SDK.

```sh
python3 judge_refunds.py verify --receipt examples/refunds.json --require-tcp --require parallel
python3 judge_refunds.py local --cents 1 --require repeat
```

Substitute `--require renumber` for a failing policy (exit 2). [Run a new Virtax experiment](REPLAY.md) or read the [controller](refunds.py), [guest](refund_guest.py) and [independent checks](judge_refunds.py). Rebuild with `python3 loom/build.py` and `python3 build_site.py ../site`. Tests run with `python3 -m unittest discover -s tests` and `python3 -m unittest test_judge_refunds`.

These are controlled interruption points inside a single guest. A short peek at the receive queue fails the check. The experiment does not cover a remote payment provider, host failure or arbitrary network partitions. Receipt validation checks consistency, without independently attesting the host.

## The invoice experiment

[Explore the invoices](https://aliiqbal24.github.io/pennyglass/) · [Replay 270 backfill forks](https://aliiqbal24.github.io/pennyglass/rolling.html)

A team splits 6,144 invoices into three installments each. The new plan totals exactly $2,588,788.25, down to the penny. It also gets **4,719 invoices wrong**. Invoice 1 picks up three extra cents that belong to other customers.

Pennyglass turns that mistake into a reproducible build failure. It captures a live SQLite process with Virtax, runs competing migrations in parallel on separate copy-on-write machines, and checks each customer's balance against a frozen reference. Every candidate starts with the same open connection and the same in-memory table.

[Inspect the run receipt](examples/receipt.json) · [Download the offline viewer](examples/report.html) · [Read the controller log](examples/controller.txt)

![Pennyglass mapping 6,144 actual guest records with invoice one selected](examples/preview.png)

**New evidence from 270 Virtax forks** · [Replay the backfill race](https://aliiqbal24.github.io/pennyglass/rolling.html) · [Verify all 1,890 states](#third-case--an-account-comes-back-from-the-dead)

## Try the recorded case

Use Python 3.11 or newer on Linux with SQLite serialization enabled. From the repository root, run the following in a fresh virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python pennyglass.py verify --receipt examples/receipt.json --require 03-apportion
```

The tests rerun the actual SQL locally and compare its results to the recorded run. The verifier checks the source files, fork ancestry, disk identities, process witness, parent commit, violation counts, verdicts and cleanup record offline. A receipt describes what the controller saw. It offers no independent attestation of the host.

Open `examples/report.html` locally. Select a candidate for its SQL and first mismatches, then open **Isolation** to compare machine state. The page has no external dependencies.

## Walk every installment

The film begins with the first run, which records up to three bad examples per check. A [second live invoice run](examples/ledger.json) adds a read-only audit query in each guest. The controller retrieves 6,144 signed invoice amounts and all 18,432 scheduled payments from each branch before teardown. It keeps this extra data out of the verdict calculation. Both runs found identical violation counts.

```sh
python pennyglass.py verify --audit-invoices --receipt examples/ledger.json
python build_site.py ../site
```

Open `../site/index.html` in a browser. Select an invoice on the map, choose **Try a refund**, and compare the three policies. The orange and blue dots on the second branch represent 1,994 scheduled balances too high and 2,725 too low. Those differences cancel out exactly at $40.88 on each side. Open **View SQL** to inspect the selected migration. Each point in the map is a row from a guest.

The offline audit independently rebuilds the seed and all 55,296 payments in Python using integer arithmetic, then compares them to the raw guest rows. A change to installment order fails even if every total is preserved. The event verifier also ties the replay to the resource IDs, actual check outcomes and final build decision.

To reproduce the expanded receipt on a live cluster, add `--audit-invoices` to the run command below. This optional flag is specific to the included invoice fixture. The general runner retains only summary examples by default to keep receipts small. The static walkthrough bundles Barlow and IBM Plex Mono under their [included font licenses](web/fonts/).

## Run it on Virtax

[Install one server](https://docs.virtax.dev/setup/one-server) or use a development cluster. Configure the official SDK's `VIRTAX_API` and `VIRTAX_API_KEY` through your environment. Use a dedicated test cluster and a credential allowed to manage its machines, disks and points. The worker needs access to the Python OCI image. The application guests have no network device.

```sh
python pennyglass.py run --case case --receipt run.json --html run.html --require 03-apportion
python pennyglass.py verify --receipt run.json --require 02-balance
```

The first command should pass. The second deliberately exits 2. Each live run needs a fresh output path. Three workers in the Python thread pool can create up to three forks beside the source machine, each with one vCPU and 384 MiB. Use `--jobs 1` for a smaller host.

## What crossed the point

1. **Boot once.** The controller uses `image.oci` and `machine.create` to boot a dedicated test guest. A resident process holds an open connection to an on-disk SQLite database. `inside.exec` sends JSON via a local Unix socket. No inbound TCP ports or database passwords are needed.
2. **Freeze an independent reference.** The session creates a connection-local TEMP table in memory. A random process marker and SHA-256 digests of the serialized main and TEMP databases record the starting state. A cold boot from the disk alone would lose the table and marker.
3. **Capture and diverge.** After `machine.capture` returns a ready point, the source writes a new table and the run identifier. Its new main-database fingerprint must differ from the snapshot.
4. **Fork in parallel.** Each candidate receives its own labeled `disk.copy` of the point's boot disk. `machine.create(FromPoint(...))` restores the process. The guest refuses the SQL unless its full preflight witness matches the state at capture. The later source commit must be absent.
5. **Check and retire.** Run SQL, switch the connection to read-only checks, count violating rows, and keep three examples per check. Confirm the frozen reference survived, then remove each branch. Read back the source commit and sweep the run's remaining machines, point and disks. A failed SQL operation aborts the run and triggers the same final sweep.

## One measured run

The original invoice receipt comes from a single Virtax 0.1.21 worker on Ubuntu 26.04, kernel 7.0.0-48-generic, using nested KVM. The outer VM had 4 vCPUs and 5,000 MiB. Capture took 134 ms. The acceptance event arrived 7.384 s after start, including initial OCI preparation. The numbers below are observations on this setup, not performance guarantees.

| Candidate | Copy request to running | Batch mismatches | Invoice mismatches | Shape mismatches |
| --- | ---: | ---: | ---: | ---: |
| [Truncate](case/candidates/01-truncate.sql) | 99 ms | 1 | 4,096 | 0 |
| [Balance globally](case/candidates/02-balance.sql) | 59 ms | 0 | 4,719 | 0 |
| [Apportion locally](case/candidates/03-apportion.sql) | 83 ms | 0 | 0 | 0 |

The second query assigns the residual to the first rows in the batch. The third distributes each signed remainder only across that invoice's installments, including refunds. `--require` ties a CI decision to the candidate you actually plan to ship. Without it, a completed run exits 0 if at least one candidate passes.

## Second case · Tenant identities

A separate [event-log migration](tenants/) flattens a history of writes into one current row per tenant and local ID. The global-key plan loses two customers. Adding tenant IDs fixes identity but leaves one stale value when timestamps tie. Only the composite key with last-write tie-breaking passes all three checks. Here are the [second live receipt](examples/tenants.json) and [offline report](examples/tenants.html).

```sh
python pennyglass.py verify --case tenants --receipt examples/tenants.json --require 03-composite
python pennyglass.py run --case tenants --receipt run-tenants.json --html run-tenants.html
```

## Third case · An account comes back from the dead

[Open the interactive replay locally](examples/rolling.html) · [Inspect the first 630 recorded states](examples/matrix-1.json) · [Read the guest](rolling_guest.py) · [Read the independent model](rolling.py)

Four wallets hold $100. A live backfill copies old balances while the source processes transfers and closes wallet B. In the first replay, **both tables total $100 and every wallet is wrong**. B comes back with $20. Wallet D, which received B’s balance, is short $21.96. A and C account for the other $1.96.

| Copy policy | Schedules passed | Wrong despite matching totals |
| --- | ---: | ---: |
| Overwrite every row | 2 / 30 | 6 |
| Skip rows that already exist | 24 / 30 | 0 |
| Skip existing rows and honor closures | 30 / 30 | 0 |

We ran this experiment three times on the same single Virtax 0.1.21 worker. Each trial captured **one point with both transactions open** and restored it on 90 distinct machines. All 270 fork traces matched the independent Python model and a [separately seeded local SQLite control](examples/rolling.json). Every source retained its own later commit. After each trial both the controller and a separate CLI inventory found zero machines, points and disks.

| Raw receipt | Parallel jobs | Capture | Fork p50 | Fork p95 | 90-branch window | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Trial 1](examples/matrix-1.json) | 3 | 481 ms | 70 ms | 109 ms | 24.774 s | 32.936 s |
| [Trial 2](examples/matrix-2.json) | 1 | 201 ms | 45 ms | 62 ms | 56.914 s | 64.189 s |
| [Trial 3](examples/matrix-3.json) | 3 | 167 ms | 67 ms | 101 ms | 24.771 s | 32.018 s |

The three-job runs finished the matrix sooner, while individual forks became ready sooner in the serial run. These are three observations on one machine, with no adjustment for cache state. Fork timings run from the disk copy request through machine readiness. Percentiles use nearest rank. The branch window runs from the source commit to the last verdict, including per-branch teardown. Total time includes image preparation, checks and final cleanup.

Install the dependencies above and run the following offline. The first command checks all three live receipts and the local control. The second requires the policy that honors closures in the first trial.

```sh
python rolling.py benchmark
python rolling.py verify --receipt examples/matrix-1.json --require retired
```

### Reproduce the race without a cluster

Python 3.11+ with SQLite 3.37+ and serialization support is sufficient for these commands. No third-party package is needed.

```sh
python rolling.py local --receipt races.json --html races.html
python rolling.py verify --receipt races.json --require retired
python rolling.py verify --receipt races.json --require ignore
```

The final command deliberately exits 2. A policy must pass **every** schedule. The separately recorded local control can also be verified with `python rolling.py verify --receipt examples/rolling.json`. The replay opens from disk, works offline and uses recorded rows for every step. Try the first commit order, switch to **Skip existing**, then choose **Honor closures**. Click the steps to see the first stale write.

### Why the live process matters

One connection holds a partially consumed read cursor on the old balances. A second has an open write transaction transferring $1.37 from A to B. A third sees $10 in A while the writer sees $8.63. The SQLite backup control captures the committed rows. On reopening that backup, there is no transaction to commit, no session-local reference and no reader blocking a checkpoint. On the running fixture a truncating checkpoint reports busy until the old read transaction releases, in all 270 measured forks.

Resolve the pending transfer by committing or rolling back. Next, interleave the four ordered copy steps with two ordered writer transactions. The first transfers 59¢ from C to D. The second merges B into D and closes B. There are 15 ways to choose the two writer slots out of six. SQLite triggers mirror changes into the destination. An insert-if-absent policy still recreates a deleted row, so the third policy consults a record of closed IDs in the same SQL statement.

A separate Python state machine reconstructs every wallet, shadow row and closure after every step. It checks the resumed cursor, checkpoint outcomes, mismatch counts and example values. This is exhaustive for this bounded order model. Each step is atomic, IDs are never reused and the write sequence is fixed. It says nothing about arbitrary database schemas or all possible concurrent programs.

### Optional Virtax run

On a dedicated cluster configured as above, use a fresh output path.

```sh
python rolling.py run --receipt run-races.json --jobs 3 --html run-races.html
python rolling.py verify --receipt run-races.json --require retired
```

This requests **one point and 90 separate fork machines**, up to three at once alongside the source. Use `--jobs 1` to bound memory further. The original controller boots the additional guest code with its existing Unix socket transport. It captures the point with both transactions still open. The source rolls back the transfer, releases its cursor and writes a source-only marker. Each fork must match the captured session before resolving its own pending transaction. The controller records branch lineage, verifies the source and uses the same label-scoped cleanup. The extra event model checks the resulting traces separately. The local mode exercises the SQLite logic and cannot establish that a hypervisor restored these handles correctly.

## Bring a case

Copy the [case](case/) folder. Supply trusted `seed.sql` to create a file-backed database and `freeze.sql` to populate TEMP reference tables. Leave the name `_after_capture` free. Add 1–12 migration scripts and 1–12 checks using lowercase file names with digits and hyphens. Each check is one read-only query returning one row per violation, with unique column names and JSON-compatible values. The runner has a 450 KB serialized case budget. Explicit transactions must be closed. Keep fixtures small enough for the guest and the in-memory comparison. The runner does not attach to a production machine or deploy migrations.

Only run reviewed fixtures, candidate SQL and checks. The SQLite authorizer restricts candidate access to TEMP writes, PRAGMA and ATTACH. The progress handler limits query time. Those controls are guardrails for a test workflow, not an untrusted-code sandbox. Reports contain SQL, resource IDs and example values. Use synthetic data before sharing.

## Recovery

An interrupted process can leave resources behind. The first log line and receipt carry a random 16-character run ID. After the controller has stopped, preview the two-label inventory on the same cluster. Apply only if the listed resources belong to this rehearsal.

```sh
python pennyglass.py sweep --run-id "$RUN_ID"
python pennyglass.py sweep --run-id "$RUN_ID" --apply
```

The [failure trace](examples/fault.txt) records a separate on-cluster run with one extra migration, `CREATE TABLE absent AS SELECT * FROM missing;`. The command failed and all three resource lists were empty.

The sweeper selects by both `app=pennyglass` and the exact run ID. It stops matched machines, removes them, removes their points, then removes orphaned labeled disks. A final inventory must be empty. The controller never searches by display name.

## Built for the Virtax holiday hackathon

The controller, resident SQLite process, receipt format, verifier, offline viewer, recovery logic, tests, example SQL, recorded run and demonstration were created for this event. They use the public [Virtax Python SDK](https://docs.virtax.dev/reference/python-sdk). The film uses browser captures of the working refund explorer, measured controller and CLI output, original explanatory graphics, sound effects and synthetic narration. Its [English subtitles](examples/demo.srt) use speech-aligned phrase timing.
