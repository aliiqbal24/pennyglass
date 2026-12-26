# Pennyglass

[Inspect the receipts](https://aliiqbal24.github.io/pennyglass/) · [Watch the demo](https://aliiqbal24.github.io/pennyglass/demo.mp4)

**Rehearse SQL migrations on copies of the same running machine.**

A team splits 6,144 invoices into three installments each. The new plan totals exactly $2,588,788.25, down to the penny. It also gets **4,719 invoices wrong**. Invoice 1 picks up three extra cents that belong to other customers.

Pennyglass turns that mistake into a reproducible build failure. It captures a live SQLite process with Virtax, runs competing migrations in parallel on separate copy-on-write machines, and checks each customer's balance against a frozen reference. Every candidate starts with the same open connection and the same in-memory table.

[Watch the 2:10 demo](examples/demo.mp4) · [Inspect the run receipt](examples/receipt.json) · [Download the offline viewer](examples/report.html) · [Read the controller log](examples/controller.txt)

![Pennyglass mapping 6,144 actual guest records with invoice one selected](examples/preview.png)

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

The controller, resident SQLite process, receipt format, verifier, offline viewer, recovery logic, tests, example SQL, recorded run and demonstration were created for this event. They use the public [Virtax Python SDK](https://docs.virtax.dev/reference/python-sdk). The demo uses a time-aligned replay of measured controller events, captures of the interactive invoice explorer, original explanatory graphics and synthetic narration. Its [English subtitles](examples/demo.srt) use speech-aligned phrase timing.
