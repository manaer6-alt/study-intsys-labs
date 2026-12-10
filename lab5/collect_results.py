"""Verify the Kaggle archive and copy only reproducibility artifacts."""

import argparse
import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath

FILES = {"requirements-agent.txt", "requirements-gpu.txt", "requirements-cpu.txt", "requirements-tpu.txt",
         "runtime_checks.json", "server_config.json", "status.json"}
STAGES = {"main", "sensitivity", "smoke"}


def main(source, out, run_version):
    checksum = source.with_suffix(".zip.sha256").read_text(encoding="ascii").split()[0]
    with source.open("rb") as handle:
        actual = hashlib.file_digest(handle, "sha256").hexdigest()
    if actual != checksum:
        raise ValueError(f"Result archive checksum mismatch: {actual}")
    entries = {}
    with zipfile.ZipFile(source) as archive:
        if broken := archive.testzip():
            raise ValueError(f"Damaged archive entry: {broken}")
        status = json.loads(archive.read("lab5_run/status.json"))
        if status["status"] != "completed":
            raise ValueError(f"Kaggle job did not finish: {status}")
        for item in archive.infolist():
            if item.is_dir():
                continue
            name = PurePosixPath(item.filename)
            if (name.is_absolute() or ".." in name.parts or name.parts[0] != "lab5_run"
                    or any(not re.fullmatch(r"[a-zA-Z0-9._-]+", part) for part in name.parts)):
                raise ValueError(f"Unexpected archive path: {item.filename}")
            rel = name.parts[1:]
            stage_file = len(rel) == 2 and rel[0] in STAGES and rel[1] in {"metadata.json", "results.jsonl"}
            trace = len(rel) == 3 and rel[0] in STAGES and rel[1] == "traces" and rel[2].endswith(".json")
            if (len(rel) == 1 and rel[0] in FILES) or stage_file or trace:
                target = out.joinpath(*rel)
                if target in entries:
                    raise ValueError(f"Duplicate archive entry: {item.filename}")
                entries[target] = item
        needed = {out / name for name in ("runtime_checks.json", "server_config.json", "status.json")}
        needed.update(out / stage / name for stage in STAGES for name in ("results.jsonl", "metadata.json"))
        if not needed <= entries.keys():
            raise ValueError("The complete artifact set is missing")
        for target, item in entries.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            pending = target.with_suffix(target.suffix + ".tmp")
            with archive.open(item) as extracted, pending.open("wb") as saved:
                shutil.copyfileobj(extracted, saved)
            pending.replace(target)
    (out / "source.json").write_text(json.dumps({
        "kaggle_kernel_version": run_version, "archive_sha256": actual, "verified_entries": len(entries),
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Verified SHA-256 {actual}; extracted {len(entries)} artifacts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kernel", required=True)
    args = parser.parse_args()
    main(args.archive, args.out, args.kernel)
