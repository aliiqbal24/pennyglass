"""Build the walkthrough from a verified guest export. No network or bundler."""

import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

import pennyglass
import rolling
from loom.build import bake
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent


def build(target):
    src = ROOT / "examples"
    receipt = json.loads((src / "ledger.json").read_text())
    files = pennyglass.case_files(ROOT / "case")
    pennyglass.proof(receipt, files)
    if "audit_sql" not in receipt:
        raise ValueError("Expected itemized audit")
    schedule, trials = rolling.benchmark(src)
    if rolling.render_html(schedule, trials) != (src / "rolling.html").read_text():
        raise ValueError("Stale schedule replay")
    with TemporaryDirectory() as tmp:
        fresh = Path(tmp) / "refunds.html"
        bake(ROOT, fresh)
        if fresh.read_bytes() != (src / "refunds.html").read_bytes():
            raise ValueError("Stale refund replay")
    target.mkdir(exist_ok=True, parents=True)
    shutil.copytree(ROOT / "web", target, dirs_exist_ok=True)
    for name in [
        "ledger.json",
        "receipt.json",
        "tenants.json",
        "report.html",
        "tenants.html",
        "controller.txt",
        "fault.txt",
        "demo.mp4",
        "rolling.json",
        "matrix-1.json",
        "matrix-2.json",
        "matrix-3.json",
        "rolling.html",
        "demo.srt",
        "transcript.txt",
        "refunds-log.txt",
        "refunds.html",
        "refunds.json",
        "refunds-cent.json",
        "refunds-limit.json",
    ]:
        shutil.copy2(src / name, target / name)
    vtt = re.sub(r"(\d\d:\d\d:\d\d),(\d+)", r"\1.\2", (src / "demo.srt").read_text())
    (target / "captions.vtt").write_text("WEBVTT\n\n" + vtt)
    (target / "data.js").write_text(
        "const receipt="
        + json.dumps(receipt, separators=(",", ":"))
        + ";const queries="
        + json.dumps(files)
        + ";"
    )
    # Use an explicit file allowlist, never a recursive copy of the working tree.
    # The same command works from the standalone ZIP and from a Git checkout.
    sources = [
        "README.md",
        "requirements.txt",
        ".gitattributes",
        ".gitignore",
        "pennyglass.py",
        "build_site.py",
        "resident.py",
        "audit.py",
        "glass.html",
        "web/index.html",
        "web/app.js",
        "web/mark.svg",
        "web/style.css",
        "examples/demo.mp4",
        "examples/demo.srt",
        "examples/controller.txt",
        "examples/fault.txt",
        "examples/preview.png",
        "examples/refunds.png",
        "examples/receipt.json",
        "examples/ledger.json",
        "examples/tenants.json",
        "examples/tenants.html",
        "examples/report.html",
        "tests/test_engine.py",
        "tests/test_rolling.py",
        "rolling.py",
        "rolling_guest.py",
        "rolling.html",
        "examples/rolling.json",
        "examples/matrix-1.json",
        "examples/matrix-2.json",
        "examples/matrix-3.json",
        "examples/rolling.html",
        "examples/transcript.txt",
        "examples/refunds-log.txt",
        "examples/refunds.html",
        "examples/refunds.json",
        "examples/refunds-cent.json",
        "examples/refunds-limit.json",
        "REPLAY.md",
        "refunds.py",
        "refund_guest.py",
        "judge_refunds.py",
        "test_judge_refunds.py",
        "tests/test_refunds.py",
        "loom/build.py",
        "loom/explorer.js",
        "loom/refunds.template",
        "loom/style.css",
    ]
    for pattern in [
        "case/**/*.sql",
        "tenants/**/*.sql",
        "web/fonts/*.ttf",
        "web/fonts/*-OFL.txt",
    ]:
        sources.extend(
            str(p.relative_to(ROOT)) for p in ROOT.glob(pattern) if not p.is_symlink()
        )
    with zipfile.ZipFile(
        target / "Pennyglass.zip", "w", compression=zipfile.ZIP_DEFLATED
    ) as zf:
        for rel in sorted(sources):
            path = ROOT / rel
            if not path.resolve().is_relative_to(ROOT):
                raise ValueError("Unexpected source path")
            zf.write(path, "Pennyglass/" + rel)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
