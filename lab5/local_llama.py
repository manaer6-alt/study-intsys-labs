"""Run LR5 locally with llama.cpp and the pinned Qwen GGUF weights."""

import argparse
import json
import platform
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from threading import Thread

from kaggle import BASE, ROOT, save, stop, wait_ready
from kaggle_llama_cpp import BUILD, MODEL_FILE, MODEL_REPO, MODEL_REVISION, MODEL_SHA, checksum, model_adapter


def run(options):
    out = options.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    engine, weights = options.engine.resolve(), options.weights.resolve()
    if checksum(weights) != MODEL_SHA:
        raise ValueError(f"SHA-256 mismatch for {weights}")
    engine_version = subprocess.check_output([str(engine), "--version"], stderr=subprocess.STDOUT, text=True)
    if f"build {BUILD[1:]}," not in engine_version:
        raise ValueError(f"Expected llama.cpp {BUILD}")
    config = json.loads(options.tokenizer_config.read_text(encoding="utf-8"))
    template = out / "chat_template.jinja"
    template.write_text(config["chat_template"], encoding="utf-8", newline="\n")
    command = [
        str(engine), "--model", str(weights), "--alias", BASE["model"], "--jinja", "--chat-template-file",
        str(template), "--ctx-size", str(BASE["context_limit"]), "--parallel", "1", "--threads", "2",
        "--threads-batch", "3", "--batch-size", "512", "--ubatch-size", "256", "--flash-attn", "on",
        "--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "--cache-ram", "0", "--cache-prompt",
        "--no-context-shift", "--no-warmup", "--top-k", "0", "--min-p", "0", "--seed", str(BASE["seed"]),
        "--device", "Vulkan0", "--n-gpu-layers", "99", "--host", "127.0.0.1", "--port", "8080",
    ]
    recorded_command = list(command)
    for index, name in [(0, engine.name), (2, MODEL_FILE), (7, template.name)]:
        recorded_command[index] = name
    replica = {"replica": 0, "base_url": "http://127.0.0.1:8000", "command": recorded_command}
    server_config = out / "server_config.json"
    save(server_config, {
        "provider": "Локальный ноутбук", "model": BASE["model"], "revision": BASE["revision"], "dtype": "Q4_K_M",
        "gpu": "Intel(R) Arc(TM) Graphics", "prefix_caching": True, "replicas": [replica],
        "runtime": {"engine": "llama.cpp", "version": BUILD, "backend": "Vulkan", "device": "Vulkan0",
                    "os": platform.platform(), "python": platform.python_version(), "kv_cache": "Q4_0",
                    "token_count": "llama.cpp /v1/chat/completions/input_tokens"},
        "weights": {"repo_id": MODEL_REPO, "revision": MODEL_REVISION, "file": MODEL_FILE, "sha256": MODEL_SHA},
        "chat_template_sha256": checksum(template),
    })
    subprocess.run([sys.executable, str(ROOT / "lab5" / "check_runtime.py"), "--out",
                    str(out / "runtime_checks.json")], check=True)
    log = out / "server_llama.log"
    with ExitStack() as stack:
        adapter = stack.enter_context(model_adapter(native_count=True))
        thread = Thread(target=adapter.serve_forever, daemon=True)
        thread.start()
        stack.callback(adapter.shutdown)
        with log.open("a", encoding="utf-8") as handle:
            server = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT)
        stack.callback(stop, server)
        wait_ready(server, log, replica["base_url"])
        print("llama.cpp is ready on Intel Arc", flush=True)
        stages = ("smoke", "main", "sensitivity") if options.stage == "all" else (options.stage,)
        for stage in stages:
            subprocess.run([sys.executable, str(ROOT / "lab5" / "run.py"), "--stage", stage,
                            "--out", str(out / stage), "--workers", "1", "--server-config", str(server_config)],
                           check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--weights", required=True, type=Path)
    parser.add_argument("--tokenizer-config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--stage", choices=("all", "smoke", "main", "sensitivity"), default="all")
    run(parser.parse_args())
