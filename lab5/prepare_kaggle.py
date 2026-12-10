"""Package only benchmark source and the pinned LR4 settings for a private Kaggle run."""

import argparse
import base64
import io
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "lab4/agent_debug.py", "lab4/config.json", "lab4/prompts.json", "data/agentdojo/split.json",
    "lab5/config.json", "lab5/forecast.md", "lab5/agent.py", "lab5/faults.py", "lab5/run.py",
    "lab5/check_runtime.py", "lab5/kaggle.py", "lab5/requirements-agent.txt", "lab5/requirements-gpu.txt",
)


def main(out, owner, slug, stage, backend, shards, shard):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise ValueError("Use lowercase letters, digits and hyphens for the kernel slug")
    if not 0 <= shard < shards <= 10 or (backend == "gpu" and shards != 1):
        raise ValueError("Invalid shard selection for the backend")
    out.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    launcher = "lab5/kaggle.py" if backend == "gpu" else "lab5/kaggle_llama_cpp.py"
    args = ["--stage", stage]
    if backend != "gpu":
        args.extend(("--shards", str(shards), "--shard", str(shard)))
    sources = SOURCES if backend == "gpu" else (*SOURCES, launcher)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sources:
            source = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            archive.writestr(name, source)
    source = base64.b64encode(buffer.getvalue()).decode("ascii")
    bootstrap = f'''import base64
import io
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="intsys-lab5-") as folder:
    root = Path(folder)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode({source!r}))) as archive:
        archive.extractall(root)
    subprocess.run([sys.executable, str(root / {launcher!r}),
                    *{args!r}], check=True)
'''
    (out / "main.py").write_text(bootstrap, encoding="utf-8")
    metadata = {
        "id": f"{owner}/{slug}", "title": slug.replace("-", " ").title(), "code_file": "main.py",
        "language": "python", "kernel_type": "script", "is_private": True,
        "enable_gpu": backend == "gpu", "enable_internet": True, "dataset_sources": [],
        "competition_sources": [], "kernel_sources": [], "model_sources": [],
    }
    (out / "kernel-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(metadata["id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--slug", default="intsys-lab-5-evaluation")
    parser.add_argument("--stage", choices=("all", "smoke", "main", "sensitivity"), default="all")
    parser.add_argument("--backend", choices=("gpu", "llama-cpp"), default="gpu")
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--shard", type=int, default=0)
    args = parser.parse_args()
    main(args.out, args.owner, args.slug, args.stage, args.backend, args.shards, args.shard)
