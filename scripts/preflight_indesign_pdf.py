"""Probe real InDesign PDF placement without saving or editing any source file."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path


def main() -> int:
    """Write a hash-bound receipt for every PDF and fail if any placement fails."""
    import pywintypes
    from win32com.client import Dispatch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = sorted({
        path.resolve()
        for entry in args.inputs
        for path in (entry.rglob("*.pdf") if entry.is_dir() else [entry])
    })
    if not paths or any(not path.is_file() or path.suffix.lower() != ".pdf" for path in paths):
        parser.error("supply existing PDF files or directories containing PDFs")
    if args.output.suffix.lower() != ".json" or args.output.exists():
        parser.error("use a new JSON receipt path")

    app = Dispatch("InDesign.Application")
    version = str(app.Version)
    document = app.Documents.Add(False)
    results = []
    try:
        page = document.Pages.Item(1)
        for path in paths:
            digest = sha256(path.read_bytes()).hexdigest()
            frame = page.Rectangles.Add()
            frame.GeometricBounds = [0, 0, 50, 50]
            error = None
            try:
                frame.Place(str(path), False)
            except pywintypes.com_error as exc:
                error = str(exc)
            if sha256(path.read_bytes()).hexdigest() != digest:
                error = "PDF changed during the placement check"
            results.append({"path": str(path), "sha256": digest, "error": error})
    finally:
        # SaveOptions.NO. Close only the disposable document created above.
        document.Close(1852776480)
    with args.output.open("x", encoding="utf-8") as receipt:
        json.dump({"indesignVersion": version, "files": results}, receipt, ensure_ascii=False, indent=2)
    return int(any(row["error"] for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
