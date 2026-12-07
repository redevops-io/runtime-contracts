"""Copy the pack and its stdlib-only runner into a consumer repository (vendored golden vectors).

``python -m golden.conformance.export OUT_DIR`` writes ``OUT_DIR`` as a Python package: ``runner.py``, ``patch.py``,
``spec.py`` (standard library only), ``fixtures.json``, ``generated.json`` and ``MANIFEST.json`` (the sha256 of every file
and the pack schema). A consumer test checks the manifest, so an edited vector is noticed; re-run the export to update.
``--ui`` writes the JSON files and ``check.py`` only (for the TypeScript runner; its CI runs ``check.py`` with
runtime-contracts installed, so a pack stale against the contract fails there).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil

HERE = pathlib.Path(__file__).parent
CODE = ("patch.py", "runner.py", "spec.py", "check.py")
DATA = ("fixtures.json", "generated.json")


def export(out: pathlib.Path, *, ui: bool = False, contract_head: str = "") -> dict:
    out.mkdir(parents=True, exist_ok=True)
    files = list(DATA) + (["check.py"] if ui else list(CODE))
    for name in files:
        shutil.copyfile(HERE / name, out / name)
    if not ui:
        (out / "__init__.py").write_text('"""Vendored fact-resolution conformance pack (runtime-contracts '
                                         'golden/conformance). Do not edit; re-export."""\n', encoding="utf-8")
        files.append("__init__.py")
    manifest = {"schema": "aos.conformance.manifest/v1", "pack": json.loads((HERE / "fixtures.json").read_text())["schema"],
                **({"contract_head": contract_head} if contract_head else {}),
                "files": {n: hashlib.sha256((out / n).read_bytes()).hexdigest() for n in sorted(files)}}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def verify(directory: pathlib.Path) -> list:
    """Files whose content differs from the manifest (empty: the vendored copy is intact)."""
    m = json.loads((directory / "MANIFEST.json").read_text(encoding="utf-8"))
    return [n for n, h in m["files"].items() if hashlib.sha256((directory / n).read_bytes()).hexdigest() != h]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--ui", action="store_true")
    ap.add_argument("--contract-head", default="", help="the runtime-contracts commit the pack was built and checked on")
    a = ap.parse_args()
    m = export(pathlib.Path(a.out), ui=a.ui, contract_head=a.contract_head)
    print(f"exported {len(m['files'])} files to {a.out}")


if __name__ == "__main__":
    main()
