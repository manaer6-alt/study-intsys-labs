"""Kaggle worker: start one FP16 server and run the frozen evaluation."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = json.loads((ROOT / "lab4" / "config.json").read_text(encoding="utf-8"))
CONFIG = json.loads((ROOT / "lab5" / "config.json").read_text(encoding="utf-8"))


def save(path, values):
    path.write_text(json.dumps(values, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def environment():
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="0", PYTHONNOUSERSITE="1",
               OMP_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false", HF_HUB_DISABLE_TELEMETRY="1")
    for name in ("UV_SYSTEM_PYTHON", "PYTHONPATH", "MPLBACKEND"):
        env.pop(name, None)
    return env


def install(location, filename, env, out, gpu=False):
    uv = shutil.which("uv")
    if uv is None:
        subprocess.run([sys.executable, "-m", "pip", "install", "uv"], check=True, env=env)
        uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv was not found after installation")
    python = location / "bin" / "python"
    subprocess.run([uv, "venv", "--python", "3.13", "--seed", str(location)], env=env, check=True)
    flags = ["--torch-backend=auto"] if gpu else []
    subprocess.run([uv, "pip", "install", "--python", str(python), *flags,
                    "-r", str(ROOT / "lab5" / filename)], env=env, check=True)
    subprocess.run([uv, "pip", "check", "--python", str(python)], env=env, check=True)
    freeze = subprocess.check_output([uv, "pip", "freeze", "--python", str(python)], env=env, text=True)
    (out / filename).write_text(freeze, encoding="utf-8")
    return python


def wait_ready(server, log, base_url):
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(log.read_text(encoding="utf-8", errors="replace")[-5000:])
        try:
            with urllib.request.urlopen(base_url + "/v1/models", timeout=3) as response:
                data = json.load(response)["data"]
            if BASE["model"] in [item["id"] for item in data]:
                return
        except OSError:
            pass
        time.sleep(3)
    raise TimeoutError("vLLM startup exceeded 20 minutes")


def serve(python, env, out, replica):
    gpu = subprocess.check_output(
        ["nvidia-smi", "-i", str(replica), "--query-gpu=name,driver_version,memory.total",
         "--format=csv,noheader,nounits"], text=True).strip()
    runtime = subprocess.check_output(
        [str(python), "-c", "import json,torch,vllm,platform; "
         "assert torch.cuda.is_available() and torch.cuda.device_count()==1; "
         "print(json.dumps(dict(torch=torch.__version__,cuda=torch.version.cuda,vllm=vllm.__version__,"
         "python=platform.python_version(),device=torch.cuda.get_device_name(0))))"], env=env, text=True)
    port = str(8000 + replica)
    cache_flag = "--enable-prefix-caching" if CONFIG["prefix_caching"] else "--no-enable-prefix-caching"
    command = [str(python.parent / "vllm"), "serve", BASE["model"], "--revision", BASE["revision"],
               "--tokenizer-revision", BASE["revision"], "--dtype", "half",
               "--max-model-len", str(BASE["context_limit"]),
               "--max-num-seqs", str(CONFIG["max_sequences_per_replica"]),
               "--max-num-batched-tokens", "4096", "--gpu-memory-utilization", "0.9",
               "--tensor-parallel-size", "1", "--attention-backend", "TRITON_ATTN",
               "--generation-config", "vllm", "--enable-auto-tool-choice", "--tool-call-parser", "hermes",
               cache_flag, "--seed", str(BASE["seed"]), "--host", "127.0.0.1", "--port", port]
    log = out / f"server_{replica}.log"
    with log.open("w", encoding="utf-8") as handle:
        server = subprocess.Popen(command, env=env, stdout=handle, stderr=subprocess.STDOUT)
    info = {"gpu": gpu, "runtime": json.loads(runtime.splitlines()[-1]),
            "base_url": f"http://127.0.0.1:{port}", "command": ["vllm", *command[1:]], "replica": replica}
    return server, log, info


def stop(server):
    server.terminate()
    try:
        server.wait(timeout=20)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def run(out, stage):
    out.mkdir(parents=True, exist_ok=True)
    env = environment()
    servers = []
    try:
        with tempfile.TemporaryDirectory(prefix="lab5-env-") as directory:
            location = Path(directory)
            agent = install(location / "agent", "requirements-agent.txt", env, out)
            subprocess.run([str(agent), str(ROOT / "lab5" / "check_runtime.py"), "--out",
                            str(out / "runtime_checks.json")], env=env, check=True)
            python = install(location / "server", "requirements-gpu.txt", env, out, gpu=True)
            try:
                hardware = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True).strip().splitlines()
                count = min(len(hardware), CONFIG["gpu_replicas"])
                if count < 1:
                    raise RuntimeError("No NVIDIA GPU available")
                for replica in range(count):
                    replica_env = dict(env, CUDA_VISIBLE_DEVICES=str(replica))
                    servers.append(serve(python, replica_env, out, replica))
                for server, log, info in servers:
                    wait_ready(server, log, info["base_url"])
                    print(f"vLLM replica {info['replica']} ready: {info['gpu']}", flush=True)
                server_config = out / "server_config.json"
                save(server_config, {
                    "provider": "Kaggle", "model": BASE["model"], "revision": BASE["revision"], "dtype": "FP16",
                    "gpu": f"{count} × {hardware[0]}", "runtime": servers[0][2]["runtime"],
                    "replicas": [item[2] for item in servers], "prefix_caching": CONFIG["prefix_caching"],
                    "uv": subprocess.check_output(["uv", "--version"], env=env, text=True).strip(),
                })
                stages = ("smoke", "main", "sensitivity") if stage == "all" else (stage,)
                for part in stages:
                    work = out / part
                    subprocess.run([str(agent), str(ROOT / "lab5" / "run.py"), "--out", str(work),
                                    "--stage", part, "--server-config", str(server_config),
                                    "--workers", str(count * CONFIG["max_sequences_per_replica"])], env=env, check=True)
                    if part == "smoke":
                        rows = [json.loads(line) for line in (work / "results.jsonl").read_text().splitlines()]
                        if any(not row["model_calls"] or row["stop_reason"] != "completed" for row in rows):
                            raise RuntimeError("Invalid smoke run. See the saved traces")
            finally:
                for server, _, _ in servers:
                    stop(server)
        save(out / "status.json", {"stage": stage, "status": "completed"})
    except Exception:
        save(out / "status.json", {"stage": stage, "status": "error", "error": traceback.format_exc()})
        raise
    finally:
        path = Path(shutil.make_archive(str(out.parent / "lab5-results"), "zip", out.parent, out.name))
        with path.open("rb") as handle:
            checksum = hashlib.file_digest(handle, "sha256").hexdigest()
        path.with_suffix(".zip.sha256").write_text(f"{checksum}  {path.name}\n", encoding="ascii")
        print(f"Saved {path.name}, SHA-256 {checksum}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/kaggle/working/lab5_run"))
    parser.add_argument("--stage", choices=("all", "smoke", "main", "sensitivity"), default="all")
    options = parser.parse_args()
    run(options.out, options.stage)
