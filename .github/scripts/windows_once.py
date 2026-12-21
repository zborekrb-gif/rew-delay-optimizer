"""Jednorazowa budowa dev5 z kontrolą tożsamości modułów i testem EXE."""
from pathlib import Path
import os, sys, json, shutil, hashlib, subprocess, zipfile, tempfile, venv

root = Path(__file__).resolve().parents[2]
os.chdir(root)
sys.path.insert(0,str(root))
from rew_project import new_project

def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()

def run(*cmd, **kw):
    subprocess.run([str(x) for x in cmd],check=True,timeout=420,**kw)

assert sys.platform=="win32" and sys.maxsize>2**32
identity=Path("BUILD_IDENTITY.json")
assert digest(identity)=="b03e4ef920d403064f7732338ca60d011a0c5019bf48a81ab77dc5cd3726e700"
spec=json.loads(identity.read_text(encoding="utf-8"))
assert spec["application_version"]=="20.36-dev5"
assert len(spec["runtime_python_sha256"])==77
for name,sha in spec["runtime_python_sha256"].items():
    assert digest(Path(name))==sha, name
print("PASS 77 Python files",flush=True)
cal=json.loads(Path("USER_EMPIRICAL_CALIBRATION.json").read_text(encoding="utf-8"))
assert cal["enabled"] is False
base=Path(tempfile.mkdtemp(prefix="rwd5-"))
venv.EnvBuilder(with_pip=True).create(base/"env")
python=base/"env/Scripts/python.exe"
run(python,"-m","pip","install","--only-binary=:all:","-r","requirements.txt")
run(python,"-m","PyInstaller","--clean","--noconfirm","--distpath",base/"dist","--workpath",base/"work","REWDO_onedir.spec")
folder=base/"dist/REWDO_GUI_ONEDIR"
folder=folder.rename(folder.with_name("REWDO_20_36_DEV5"))
exe=folder/"REWDO_GUI.exe"
assert exe.is_file() and (folder/"_internal/INSTRUKCJA_v20_36_dev5.md").is_file()
shutil.copy2(identity,folder)
shutil.copy2("INSTRUKCJA_v20_36_dev5.md",folder/"INSTRUKCJA.md")
shutil.copy2("START_EXE.txt",folder/"START.txt")
cwd=base/"Próba ąć"
cwd.mkdir()
env=dict(os.environ,LOCALAPPDATA=str(base/"profile"),MPLCONFIGDIR=str(base/"mpl"),
         PATH=os.environ["SystemRoot"]+r"\System32;"+os.environ["SystemRoot"])
for key in ("PYTHONHOME","PYTHONPATH","TCL_LIBRARY","TK_LIBRARY","VIRTUAL_ENV"):
    env.pop(key,None)
for arg in ("--startup-diagnostic","--smoke-test"):
    run(exe,arg,cwd=cwd,env=env)
    print("PASS",arg,flush=True)
request=cwd/"test.json"
request.write_text(json.dumps(dict(project=new_project(),out=str(cwd/"wynik"),task="check")),encoding="utf-8")
run(exe,"--rewdo-task",request,cwd=cwd,env=env)
result=json.loads((cwd/"wynik/result.json").read_text(encoding="utf-8"))
assert result["status"]=="ok" and result["checks"]["sources"]==[] and result["checks"]["levels"]["status"]=="MISSING_OR_BLOCKED" and not result["candidates"]
print("PASS isolated frozen worker",flush=True)
info=dict(version=spec["application_version"],commit=os.environ["GITHUB_SHA"],python=sys.version,packages=subprocess.check_output([str(python),"-m","pip","freeze"],text=True).splitlines())
(folder/"BUILD.json").write_text(json.dumps(info,indent=2),encoding="utf-8")
def files():
    return sorted(p for p in folder.rglob("*") if p.is_file())
assert not any(f.suffix.lower() in {".mdat",".py",".log"} or f.name.endswith((".rewapi.json",".rewdo.json")) for f in files() if "_internal" not in f.parts)
(folder/"SHA256SUMS.txt").write_text("".join(digest(f)+"  "+f.relative_to(folder).as_posix()+"\n" for f in files()),encoding="utf-8")
target=root/"REWDO_20_36_DEV5_EXE_WINDOWS_x64.zip"
with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    for f in files():
        z.write(f,f.relative_to(folder.parent).as_posix())
with zipfile.ZipFile(target) as z:
    assert z.testzip() is None
print("SHA256 ZIP", digest(target))
print("SHA256 EXE", digest(exe))
