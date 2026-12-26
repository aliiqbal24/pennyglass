"""Bake the verified local Virtax runs into a completely offline explorer."""

import argparse
import base64
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def bake(source, output):
    sys.path.insert(0, str(source.resolve()))
    sys.dont_write_bytecode = True
    import refunds

    page = (HERE / "refunds.template").read_text()
    for tag, name in {"CSS": "style.css", "JS": "explorer.js"}.items():
        page = page.replace(f"@@{tag}@@", (HERE / name).read_text())
    web = source / "web"
    font_dir = web / "fonts"
    page = page.replace(
        "@@ICON@@", base64.b64encode((web / "mark.svg").read_bytes()).decode()
    )
    for name in ["Barlow-Medium", "Barlow-Bold", "IBMPlexMono-Medium"]:
        blob = (font_dir / f"{name}.ttf").read_bytes()
        page = page.replace(f"@@{name}@@", base64.b64encode(blob).decode())
    page = page.replace(
        "@@NOTICES@@",
        "\n".join(file.read_text() for file in sorted(font_dir.glob("*OFL*.txt"))),
    )
    for tag, expected in [("", 2196), ("-cent", 1), ("-limit", 99999999)]:
        filename = f"refunds{tag}.json"
        raw = (source / "examples" / filename).read_bytes()
        data = json.loads(raw)
        refunds.verify(data)
        if data["initial"]["transport"] != "tcp-loopback" or data["cents"] != expected:
            raise ValueError(f"Unexpected transport or amount in {filename}")
        page = page.replace(f"@@{filename}@@", base64.b64encode(raw).decode())
        print(f"{filename} verified   {data['run']}   {data['ms']} ms")
    if "@@" in page:
        raise ValueError("Template slot left open")
    output.write_text(page)
    print(f"Wrote {output} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parent)
    parser.add_argument(
        "--output", type=Path, default=HERE.parent / "examples" / "refunds.html"
    )
    args = parser.parse_args()
    bake(args.source, args.output)
