"""Build a private Kaggle script from the same pinned LR5 server setup."""
import argparse
import base64
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"lab5"))
from prepare_kaggle import SOURCES

parser = argparse.ArgumentParser()
parser.add_argument("owner")
parser.add_argument("stage", choices=["debug","final","single"])
parser.add_argument("out", type=Path)
args = parser.parse_args()
files = [*SOURCES, *["lab6/"+name for name in ("team.py","check.py","experiment.py","config.json","forecast.md")]]
buffer = io.BytesIO()
with zipfile.ZipFile(buffer,"w",zipfile.ZIP_DEFLATED) as archive:
    for name in files:
        archive.writestr(name,(ROOT/name).read_bytes().replace(b"\r\n",b"\n"))
payload = base64.b64encode(buffer.getvalue()).decode()
bootstrap = f"""import base64, io, sys, zipfile, tempfile, subprocess, shutil
from pathlib import Path
root = Path(tempfile.mkdtemp())
with zipfile.ZipFile(io.BytesIO(base64.b64decode({payload!r}))) as archive:
    archive.extractall(root)
sys.path.insert(0,str(root/"lab5"))
from kaggle import environment, install, serve, wait_ready, stop, save
out = Path("/kaggle/working/results")
out.mkdir(exist_ok=True)
env = environment()
servers = []
try:
    agent = install(root/"agent", "requirements-agent.txt", env, out)
    subprocess.run([str(agent),str(root/"lab6/check.py")],check=True,env=env)
    gpu = install(root/"gpu","requirements-gpu.txt",env,out,gpu=True)
    count = min(2,len(subprocess.check_output(["nvidia-smi","-L"],text=True).strip().splitlines()))
    for i in range(count):
        servers.append(serve(gpu,dict(env,CUDA_VISIBLE_DEVICES=str(i)),out,i))
    for proc,log,info in servers:
        wait_ready(proc,log,info["base_url"])
    save(out/"server.json",[s[2] for s in servers])
    subprocess.run([str(agent),str(root/"lab6/experiment.py"),str(out),{args.stage!r},str(count)],env=env,check=True)
finally:
    for proc,log,info in servers:
        stop(proc)
    shutil.make_archive(str(out.parent/"lab6-{args.stage}"),"zip",out)
"""
args.out.mkdir(parents=True,exist_ok=True)
slug = "intsys-lab6-"+args.stage
metadata = dict(id=args.owner+"/"+slug,title=slug.replace("-"," ").title(),code_file="main.py",
                language="python",kernel_type="script",is_private=True,enable_gpu=True,enable_internet=True)
(args.out/"main.py").write_text(bootstrap, encoding="utf8")
(args.out/"kernel-metadata.json").write_text(json.dumps(metadata),encoding="utf8")
