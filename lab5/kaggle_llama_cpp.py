"""Kaggle CPU runner for the pinned GGUF conversion of Qwen3-4B-Instruct-2507."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from kaggle import BASE, ROOT, environment, install, save, stop, wait_ready

MODEL_REPO = "unsloth/Qwen3-4B-Instruct-2507-GGUF"
MODEL_REVISION = "a06e946bb6b655725eafa393f4a9745d460374c9"
MODEL_FILE = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
MODEL_SHA = "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
BUILD = "b13145"
RELEASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/llama-{BUILD}-bin-ubuntu-x64.tar.gz"
RELEASE_SHA = "14d5fe62a5c74a64b8c018fe42e3e1427c89a28974d1151c5c163d28fbb1b7f1"
SERVER_URL = "http://127.0.0.1:8080"
TRANSFORMERS_VERSION = "5.25.1"


def checksum(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def download(url, path, sha):
    print(f"Downloading {path.name}", flush=True)
    with urlopen(url, timeout=180) as response, path.open("wb") as handle:
        shutil.copyfileobj(response, handle, length=1024 * 1024)
    if checksum(path) != sha:
        raise ValueError(f"Unexpected SHA-256 for {path.name}")
    print(f"Verified {path.name}", flush=True)


def model_adapter(native_count=False):
    if not native_count:
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(BASE["model"], revision=BASE["revision"])
        tokenizer.apply_chat_template([{"role": "user", "content": "Ready?"}], tokenize=True, return_dict=False)

    class ModelHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def reply(self, body, status=200):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def forward(self, path, body=None, count=False):
            request = Request(SERVER_URL + path, data=body, headers={"Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=470) as response:
                    result = response.read()
                    if count:
                        result = json.dumps({"count": json.loads(result)["input_tokens"]}).encode()
                    self.reply(result, response.status)
            except HTTPError as exc:
                self.reply(exc.read(), exc.code)
            except OSError as exc:
                self.reply(json.dumps({"error": str(exc)}).encode(), 502)

        def do_GET(self):
            if self.path == "/v1/models":
                self.forward(self.path)
            else:
                self.reply(b"{}", 404)

        def do_POST(self):
            if self.path not in {"/tokenize", "/v1/chat/completions"}:
                self.reply(b"{}", 404)
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/chat/completions":
                body.update(top_k=0, min_p=0.0, repeat_penalty=1.0, cache_prompt=True)
                self.forward(self.path, json.dumps(body).encode())
            elif native_count:
                body.pop("add_generation_prompt", None)
                if body.get("tools"):
                    body["tool_choice"] = "auto"
                self.forward("/v1/chat/completions/input_tokens", json.dumps(body).encode(), count=True)
            else:
                tokens = tokenizer.apply_chat_template(
                    body["messages"], tools=body.get("tools"), tokenize=True, return_dict=False,
                    add_generation_prompt=body.get("add_generation_prompt", True),
                )
                self.reply(json.dumps({"count": len(tokens)}).encode())

    return ThreadingHTTPServer(("127.0.0.1", 8000), ModelHandler)


def proxy():
    with model_adapter() as server:
        server.serve_forever()


def run(out, stage, shards, shard):
    out.mkdir(parents=True, exist_ok=True)
    env = environment()
    try:
        with tempfile.TemporaryDirectory(prefix="lab5-llama-") as directory:
            location = Path(directory)
            agent = install(location / "agent", "requirements-agent.txt", env, out)
            uv = shutil.which("uv")
            subprocess.run([uv, "pip", "install", "--python", str(agent), f"transformers=={TRANSFORMERS_VERSION}",
                            "Jinja2==3.1.6"],
                           env=env, check=True)
            versions = subprocess.check_output([uv, "pip", "freeze", "--python", str(agent)], env=env, text=True)
            (out / "requirements-agent.txt").write_text(versions, encoding="utf-8")
            subprocess.run([str(agent), str(ROOT / "lab5/check_runtime.py"), "--out",
                            str(out / "runtime_checks.json")], env=env, check=True)
            bundle = location / "llama-server.tar.gz"
            download(RELEASE, bundle, RELEASE_SHA)
            with tarfile.open(bundle) as archive:
                archive.extractall(location / "bin", filter="data")
            binary = next((location / "bin").rglob("llama-server"))
            template = location / "chat_template.jinja"
            url = f"https://huggingface.co/{BASE['model']}/resolve/{BASE['revision']}/tokenizer_config.json"
            with urlopen(url, timeout=20) as response:
                template.write_text(json.load(response)["chat_template"], encoding="utf-8")
            model = location / MODEL_FILE
            weights = f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{MODEL_FILE}"
            download(weights, model, MODEL_SHA)
            threads = min(4, len(os.sched_getaffinity(0)))
            slots = 2 if shards > 1 else 4
            command = [str(binary), "--model", str(model), "--alias", BASE["model"],
                       "--jinja", "--chat-template-file", str(template),
                       "--n-gpu-layers", "0", "--host", "127.0.0.1", "--port", "8080",
                       "--threads", str(threads), "--threads-batch", str(threads),
                       "--ctx-size", str(BASE["context_limit"] * slots), "--parallel", str(slots),
                       "--batch-size", "2048", "--ubatch-size", "512", "--no-context-shift",
                       "--top-k", "0", "--min-p", "0", "--seed", str(BASE["seed"])]
            if shards > 1:
                command.extend(("--kv-unified", "--kv-unified-per-slot", str(BASE["context_limit"]),
                                "--cache-ram", "1024"))
            device = next((line.split(":", 1)[1].strip()
                           for line in Path("/proc/cpuinfo").read_text().splitlines()
                           if line.startswith("model name")), "x86_64 CPU")
            metadata = out / "server_config.json"
            normalized = [arg.replace(str(location) + "/", "") for arg in command[1:]]
            save(metadata, {
                "provider": "Kaggle", "model": BASE["model"], "revision": BASE["revision"],
                "dtype": "Q4_K_M", "gpu": device, "runtime": {"device": device, "engine": "llama.cpp", "version": BUILD},
                "replicas": [{"replica": 0, "base_url": BASE["base_url"], "command": ["llama-server", *normalized]}],
                "weights": {"repo": MODEL_REPO, "revision": MODEL_REVISION, "name": MODEL_FILE, "sha256": MODEL_SHA},
                "release_sha256": RELEASE_SHA, "template_sha256": checksum(template),
                "cpu_threads": threads, "prefix_caching": True,
            })
            log = out / "server_llama.log"
            with log.open("w", encoding="utf-8") as handle:
                server = subprocess.Popen(command, env=env, stdout=handle, stderr=subprocess.STDOUT)
            try:
                wait_ready(server, log, SERVER_URL)
                print(f"llama.cpp ready: {device}, {threads} threads", flush=True)
                adapter = subprocess.Popen([str(agent), str(Path(__file__)), "--adapter"], env=env)
                try:
                    wait_ready(adapter, log, BASE["base_url"])
                    stages = ("smoke", "main", "sensitivity") if shards == 1 else ("main", "sensitivity")
                    if stage != "all":
                        stages = (stage,)
                    for part in stages:
                        subprocess.run([str(agent), str(ROOT / "lab5/run.py"), "--out", str(out / part),
                                        "--stage", part, "--server-config", str(metadata), "--workers", str(slots),
                                        "--shards", str(shards), "--shard", str(shard)],
                                       env=env, check=True)
                        if part == "smoke":
                            rows = [json.loads(line) for line in (out / "smoke/results.jsonl").read_text().splitlines()]
                            if any(not row["model_calls"] or row["stop_reason"] != "completed" for row in rows):
                                raise RuntimeError("The smoke check found an incompatible endpoint")
                finally:
                    stop(adapter)
            finally:
                stop(server)
        save(out / "status.json", {"stage": stage, "status": "completed"})
    except Exception:
        save(out / "status.json", {"stage": stage, "status": "error", "error": traceback.format_exc()})
        raise
    finally:
        path = Path(shutil.make_archive(str(out.parent / "lab5-results"), "zip", out.parent, out.name))
        value = checksum(path)
        path.with_suffix(".zip.sha256").write_text(f"{value}  {path.name}\n", encoding="ascii")
        print(f"Saved {path.name}, SHA-256 {value}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", action="store_true")
    parser.add_argument("--stage", choices=("all", "smoke", "main", "sensitivity"), default="all")
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--shard", type=int, default=0)
    options = parser.parse_args()
    if options.adapter:
        proxy()
    else:
        run(Path("/kaggle/working/lab5_run"), options.stage, options.shards, options.shard)
