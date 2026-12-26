# Reproduce the missing refund reply

Run from the directory containing `refunds.py` and `judge_refunds.py`. No real money moves. The clerk sends one synthetic refund through a socket to a child process writing a SQLite ledger.

**One question to test.** When the clerk has read only 11 bytes of a receipt, can it safely issue a new refund ID? Look at the `reply` row. A new ID pays twice. Repeating the original ID posts once. In the `unread` case, the last 29 bytes are already visible in the receive queue, but the clerk has not consumed them.

## 1. Verify offline

Linux, Python 3.11 or newer, SQLite 3.37 or newer with `sqlite3.Connection.serialize`. These commands use the standard library and the files in the repository. The local run opens a loopback socket or private Unix socket, starts real subprocesses in temporary directories and terminates only its own test children.

```bash
python3 judge_refunds.py verify --receipt examples/refunds.json --expect-cents 2196 --require-tcp --require parallel &&
python3 judge_refunds.py local --cents 1 --require repeat &&
python3 -m unittest -v test_judge_refunds
```

The verifier uses the recorded branch tree and checks each posting count independently against its expected outcome. The local control creates a fresh database for every case. It cannot demonstrate VM restoration. Expect these **ledger row counts** in the supplied run.

| Interruption | Deliver original | Abandon | New ID | Same ID | Two new IDs | Two same IDs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First seven request bytes read | 1 | 0 | 1 | 1 | 2 | 1 |
| Write transaction open | 1 | 0 | 1 | 1 | 2 | 1 |
| Committed, no reply | 1 | 1 | 2 | 1 | 3 | 1 |
| 11 reply bytes read | 1 | 1 | 2 | 1 | 3 | 1 |
| Last 29 bytes queued | 1 | 1 | 2 | 1 | 3 | 1 |

One posting plus an observed valid acknowledgment is a successful outcome here. **17 of 30** meet that definition. A single row in an abandoned trial does not give the caller a receipt. The two-worker modes deliberately provoke `SQLITE_BUSY` before allowing the second writer to proceed. This is a controlled overlap on one ledger, with both endpoints inside a single guest.

Try a failing policy. Run this separately and expect **exit 2**. A missing or inconsistent receipt must fail verification instead. Do not turn either failure into success with a shell fallback.

```bash
python3 judge_refunds.py verify --receipt examples/refunds.json --require renumber
```

The policy names in column order are `deliver`, `abandon`, `renumber`, `repeat`, `split`, `parallel`. A valid receipt can contain losing policies. `refunds.py verify` checks consistency. The additional `--require` option in `judge_refunds.py` returns 2 if any of a selected policy’s five outcomes fails. Use `--require-tcp` to reject a Unix fallback at the recorded cuts. The receipt captures the original connection’s transport. It does not identify the transport of every new recovery connection. Neither verifier certifies the physical host.

## 2. Optional single-worker run

Use an existing, disposable one-worker Virtax 0.1.21 lab you administer. The [one-server instructions](https://docs.virtax.dev/setup/one-server) describe Linux with KVM. The experiment creates **36 machines over its lifetime**, six capture points and 42 disk identities. At most three guest machines normally run together, each configured for 1 vCPU and 384 MiB. Allow extra room for the host, captured memory and copy-on-write disks. The cluster needs access to `docker.io/library/python:3.13-alpine` or an existing compatible image cache. The tag can change. The guest requires no externally reachable TCP endpoint.

Use your own Linux Python environment. The project pins `virtax==0.1.21`. That release specifies `grpcio>=1.86.1,<2` and `protobuf>=7.35.1,<8`. Only the following live path needs these dependencies. The install fetches packages unless you supply a local wheelhouse.

```bash
python3 -m venv .venv &&
source .venv/bin/activate &&
python -m pip install -r requirements.txt &&
python -m pip check
```

Set `VIRTAX_API` and `VIRTAX_API_KEY` through your normal private SDK environment. Use the same cluster name, control node address or HTTPS API address accepted by your working Virtax client, and a key authorized to list nodes, use images, create/capture/stop/remove machines, copy disks, execute guest commands and retire this run’s points and disks. Keep credentials out of command arguments, terminal recordings, source and receipts. The following Bash block assumes both variables are already exported.

```bash
(
  set -eu
  umask 077
  python judge_refunds.py preflight
  work=$(mktemp -d)
  printf 'Keep this run directory for inspection  %s\n' "$work"
  python refunds.py run --receipt "$work/refund.json" --cents 2196
  python judge_refunds.py verify --receipt "$work/refund.json" --expect-cents 2196 --require-tcp --require parallel
)
```

Preflight makes one read-only node-list request. It checks for a leader and exactly one available worker. It cannot promise image access, capacity or sufficient permissions. The run prints the full 16-character lowercase hexadecimal run ID before provisioning. Preserve it, including leading zeros. The receipt path must be new. The controller attempts cleanup even if an intervention fails. A nonempty inventory, a missing final record, or an invalid guest digest is a failed run. Keep partial receipts for recovery.

## 3. Inspect and recover

Stop the controller before any manual removal. Use the same cluster. Set `RUN_ID` to the exact ID from **your** run, never the bundled example. In Bash, read it interactively and preview the inventory.

```bash
read -r -p "Full run ID  " RUN_ID &&
python pennyglass.py sweep --run-id "$RUN_ID"
```

The preview lists machines, capture points and disks with both `app=pennyglass` and `run=<full ID>`. Normal completion leaves three empty lists. If and only if resources remain and each belongs to the stopped trial, use the following commands. The apply step can force-stop matching machines. Never sweep a shared label or a name prefix.

```bash
python pennyglass.py sweep --run-id "$RUN_ID" --apply &&
python pennyglass.py sweep --run-id "$RUN_ID"
```

If a command fails, retain its nonzero exit status, inspect the run log locally, and review the remaining inventory before retrying. Do not rerun over a partial file. If the run used Unix sockets, describe it as a private byte-stream replay. To require loopback TCP at the five recorded cuts, verify the receipt with `--require-tcp`.

**Further checks.** Amounts 1 and 99,999,999 cents are valid. Zero and 100,000,000 are rejected. A receipt for 2,196 cents checked with `--expect-cents 1` must fail. The test suite also checks changed parentage, missing reply bytes, a false lock observation, a deleted posting and leftover resources.
