"""Exercise the actual EXE and bundled dependencies under isolated directories."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

base = Path(__file__).resolve().parent
release = base.parent / "Skill-Updater-2.3.1-Windows-x64.zip"
previous = base.parent / "backup-before-2.3/skill-updater.zip"
with zipfile.ZipFile(base / "build/skill.zip") as z:
    expected = {key:z.read(key) for key in z.namelist()}


def content(target):
    return {"skill-updater/" + file.relative_to(target).as_posix():file.read_bytes()
            for file in target.rglob("*") if file.is_file()}


with tempfile.TemporaryDirectory(prefix="QA ",dir=base) as tmp:
    folder = Path(tmp) / "Test folder with spaces Ω"
    folder.mkdir()
    with zipfile.ZipFile(release) as z:
        z.extractall(folder)
    exe = folder / "Skill-Updater-Setup.exe"
    profile = folder / "user"
    profile.mkdir()
    home = folder / "Codex data Ω"
    history = home / "skill-updates/skill-updater"
    runtime = home / "skill-updates/.runtime/2.3.1"
    target = home / "skills/skill-updater"
    python = runtime / "python/python.exe"
    script = target / "scripts/manage.py"
    env = dict(os.environ, USERPROFILE=str(profile), CODEX_HOME=str(home),
               TEMP=str(folder), TMP=str(folder), PATH=os.environ['WINDIR'] + r'\System32')
    def execute(*args, expected_code=0):
        result = subprocess.run(args,cwd=folder,env=env,capture_output=True,timeout=100)
        if result.returncode != expected_code:
            raise RuntimeError(f"Code {result.returncode} for {args}, {result.stderr!r}")
        return result.stdout.strip()

    execute(exe, "--quiet")
    assert content(target)==expected
    assert execute(python, "-B", script, "--version")==b"2.3.1"
    result = execute(python,"-B",script,"doctor","skill-updater")
    assert json.loads(result)["commands"]["git"]
    assert execute(runtime/"git/cmd/git.exe","--version").startswith(b"git version 2.56.1")
    print("PASS clean install, Unicode and spaces, isolated dependencies",flush=True)
    pointer = history / "current.json"
    initial = pointer.read_bytes()
    execute(exe, "--quiet")
    assert initial==pointer.read_bytes() and content(target)==expected
    print("PASS repeat installation",flush=True)
    (target/"custom.txt").write_text("local edits")
    execute(exe,"--quiet",expected_code=1)
    assert (target/"custom.txt").read_text()=="local edits" and initial==pointer.read_bytes()
    print("PASS local modifications preserved", flush=True)
    if not previous.is_file():
        print("SKIP upgrade and rollback (optional 2.3.0 fixture unavailable)", flush=True)
        raise SystemExit(0)
    home.rename(folder/"clean test")
    with zipfile.ZipFile(previous) as z:
        z.extractall(home/"skills")
    before = content(target)
    execute(exe,"--quiet")
    record = json.loads(pointer.read_bytes())
    assert record["previous"]["version"]=="2.3.0"
    assert content(history/record["backup"]/"before")==before
    assert content(target)==expected
    print("PASS upgrade and backup verification",flush=True)
    # The running Python executable is outside the directory being rolled back.
    event = json.loads(execute(python, "-B", script, "rollback", "skill-updater"))
    assert event["status"]=="restored" and content(target)==before
    print("PASS rollback to original 2.3.0 bytes",flush=True)
