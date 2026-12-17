"""Build a private Kaggle script from the same pinned LR5 server setup."""
import argparse, subprocess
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
parser.add_argument("stage", choices=["regression","debug","final"])
parser.add_argument("out", type=Path)
args = parser.parse_args()
files = [*SOURCES,"lab7/config.json","lab7/eval.py"]
if args.stage!="regression": files += ["lab8/"+f for f in ("safety.py","config.json","checks.py")]
commit=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
if subprocess.call(["git","-C",str(ROOT),"diff","--quiet","HEAD","--",*files]): raise RuntimeError("Commit inputs before packaging")
buffer = io.BytesIO()
with zipfile.ZipFile(buffer,"w",zipfile.ZIP_DEFLATED) as archive:
    for name in files:
        archive.writestr(name,(ROOT/name).read_bytes().replace(b"\r\n",b"\n"))
payload = base64.b64encode(buffer.getvalue()).decode()
bootstrap = f"""import base64, io, sys, os, zipfile, tempfile, subprocess, shutil
from pathlib import Path
root = Path(tempfile.mkdtemp())
with zipfile.ZipFile(io.BytesIO(base64.b64decode({payload!r}))) as archive:
    archive.extractall(root)
sys.path.insert(0,str(root/"lab5"))
from kaggle import environment, install, serve, wait_ready, stop, save
out = Path("/kaggle/working/results")
out.mkdir(exist_ok=True)
env = environment()
env.update(LAB_COMMIT={commit!r},MLFLOW_DISABLE_AGENT_HINT="1",MLFLOW_ENABLE_ASYNC_TRACE_LOGGING="false")
import kaggle
kaggle.CONFIG["max_sequences_per_replica"]=6
with (root/"lab5/requirements-agent.txt").open("a") as f:
    f.write("\\nmlflow==3.17.2\\n")
servers = []
try:
    agent = install(root/"agent", "requirements-agent.txt", env, out)
    if {args.stage!r}!="regression":
        subprocess.run([str(agent),str(root/"lab8/checks.py")],check=True,env=env,cwd=out)
    gpu = install(root/"gpu","requirements-gpu.txt",env,out,gpu=True)
    count = min(2,len(subprocess.check_output(["nvidia-smi","-L"],text=True).strip().splitlines()))
    for i in range(count):
        servers.append(serve(gpu,dict(env,CUDA_VISIBLE_DEVICES=str(i)),out,i))
    for proc,log,info in servers:
        wait_ready(proc,log,info["base_url"])
    save(out/"server.json",[s[2] for s in servers])
    job=[str(root/"lab7/eval.py"),"--version","all"] if {args.stage!r}=="regression" else [str(root/"lab8/safety.py"),"--stage",{args.stage!r}]
    subprocess.run([str(agent),*job,"--out",str(out),"--replicas",str(count)],env=env,check=True,cwd=out)
finally:
    for proc,log,info in servers:
        stop(proc)
    shutil.make_archive(str(out.parent/"agent78-{args.stage}"),"zip",out)
"""
args.out.mkdir(parents=True,exist_ok=True)
slug = "intsys-agent78-"+args.stage+("-retry" if args.stage=="final" else "")
metadata = dict(id=args.owner+"/"+slug,title=slug.replace("-"," ").title(),code_file="main.py",
                language="python",kernel_type="script",is_private=True,enable_gpu=True,enable_internet=True)
(args.out/"main.py").write_text(bootstrap, encoding="utf8")
(args.out/"kernel-metadata.json").write_text(json.dumps(metadata),encoding="utf8")
