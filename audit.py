"""Optional complete evidence for the bundled installment case, read inside each live guest."""

import hashlib
import json

KEY = "_invoice_audit"
# One aggregate row travels over the same read-only channel that returns check examples.
# Compact 6,144 rows of [id, reference, part 1, part 2, part 3] in invoice order.
QUERY = """
SELECT json_group_array(json_array(id,cents,a,b,c) ORDER BY id) AS ledger
FROM (
 SELECT o.id, o.cents, max(due) FILTER(WHERE part=1) AS a,
 max(due) FILTER(WHERE part=2) AS b, max(due) FILTER(WHERE part=3) AS c
 FROM original o LEFT JOIN plan USING(id) GROUP BY o.id
);
"""
SIGNATURE = hashlib.sha256(QUERY.encode()).hexdigest()


def extract(result):
    packet = result["checks"].pop(KEY)
    if packet["failed"] != 1:
        raise ValueError("Expected a single invoice audit packet")
    result["ledger"] = packet["examples"][0]["ledger"]


def reconstruction(index, cents, name, residual):
    """Independent integer implementation. SQLite division truncates toward zero."""
    sign = 1 if cents >= 0 else -1
    quotient, remainder = divmod(abs(cents), 3)
    base = sign * quotient
    if name == "01-truncate":
        return [base] * 3
    if name == "02-balance":
        return [base + int((index - 1) * 3 + n < residual) for n in range(3)]
    if name == "03-apportion":
        return [base + sign * int(n < remainder) for n in range(3)]
    raise ValueError("Unrecognized bundled case")


def verify(branches):
    """Recount without SQLite. Check both the successful and deliberately flawed plans."""
    # Avoid sharing arithmetic with the guest's SQL window functions.
    originals = [
        (-1 if n % 23 == 0 else 1) * (1000 + (n * 7919) % 90001) for n in range(1, 6145)
    ]
    residual = sum((1 if v >= 0 else -1) * (abs(v) % 3) for v in originals)
    for name, branch in branches.items():
        rows = json.loads(branch["ledger"])
        if len(rows) != 6144:
            raise ValueError("Incomplete invoice audit")
        failed = []
        reference = []
        batch = expected_total = 0
        for index, row in enumerate(rows, 1):
            if len(row) != 5 or row[0] != index or any(type(v) is not int for v in row):
                raise ValueError("Missing or malformed installment")
            _, expected, *parts = row
            if parts != reconstruction(index, expected, name, residual):
                raise ValueError(
                    f"Payments disagree with independent calculation at invoice {index}"
                )
            reference.append(expected)
            actual = sum(parts)
            if expected != actual:
                failed.append({"id": index, "expected": expected, "actual": actual})
            if max(parts) - min(parts) > 1:
                raise ValueError("Unbalanced installment shape")
            batch += actual
            expected_total += expected
        if originals != reference:
            raise ValueError("Source invoices differ across branches")

        check = branch["checks"]["02-invoice"]
        if check != {"failed": len(failed), "examples": failed[:3]}:
            raise ValueError(f"Invoice evidence disagrees with guest in {name}")
        totals = (
            []
            if expected_total == batch
            else [{"expected": expected_total, "actual": batch}]
        )
        if branch["checks"]["01-batch"] != {"failed": len(totals), "examples": totals}:
            raise ValueError("Ledger totals disagree with guest")
        if branch["checks"]["03-shape"]["failed"] != 0:
            raise ValueError("Unexpected installment shape violations")
