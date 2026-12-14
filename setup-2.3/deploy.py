"""Offline installer worker. Only the embedded, verified package supplies implementation code."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parent
VERSION = "2.3.2"
NAME = "skill-updater"
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def ensure(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_runtime(root):
    for package in ("python", "git"):
        with zipfile.ZipFile(BASE / (package + ".zip")) as z:
            folder = root / package
            expected = {entry.filename for entry in z.infolist() if not entry.is_dir()}
            actual = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
            ensure(actual == expected, f"File integrity check failed for {package}.")
            for name in expected:
                path = folder / name
                ensure(not path.is_symlink() and path.read_bytes() == z.read(name),
                       f"Verification failed for {package}/{name}.")


def run(exe, *args):
    process = subprocess.run([str(exe), *map(str, args)], cwd=BASE, capture_output=True,
                             timeout=60, encoding="utf-8", errors="replace")
    ensure(process.returncode == 0, f"Verification failed for {exe.name}. {process.stderr[-400:]}")
    return process.stdout.strip()


def check_install(target, runtime):
    python = runtime / "python/python.exe"
    git = runtime / "git/cmd/git.exe"
    ensure(run(python, "-B", "--version") == "Python 3.14.11", "Python could not start.")
    ensure(run(git, "--version").startswith("git version 2.56.1"), "Git could not start.")
    manager = target / "scripts/manage.py"
    ensure(run(python, "-B", manager, "--version") == VERSION, "Skill Updater version check failed.")
    run(python, "-B", "-c", "import ssl,zipfile,tomllib,ctypes,hashlib,concurrent.futures")
    run(python, "-B", "-c",
        "import sys; sys.path.insert(0,sys.argv[1]); import manage; "
        "assert len(manage.SOURCES)>0; assert manage.shutil.which('git')",
        target / "scripts")


def prepare_runtime(m):
    parent = m.plain(m.plain(m.HISTORY) / ".runtime")
    parent.mkdir(parents=True, exist_ok=True)
    runtime = m.plain(m.RUNTIME)
    if runtime.exists():
        verify_runtime(runtime)
        return runtime
    stage = Path(tempfile.mkdtemp(dir=parent, prefix="install-"))
    try:
        for package in ("python", "git"):
            with zipfile.ZipFile(BASE / (package + ".zip")) as z:
                z.extractall(stage / package)
        verify_runtime(stage)
        stage.rename(runtime)
    finally:
        if stage.exists() and stage.parent == parent and stage.name.startswith("install-"):
            shutil.rmtree(stage)
    return runtime


def main():
    with zipfile.ZipFile(BASE / "skill.zip") as bundle:
        bundle.extractall(BASE / "payload")
    payload = BASE / "payload" / NAME
    sys.path.insert(0, str(payload / "scripts"))
    import manage as m
    ensure(m.VERSION == VERSION, "The skill package and installer versions do not match.")
    expected = Path(os.environ["SKILL_SETUP_TARGET"]).resolve()
    ensure(expected in (m.ROOT / NAME, m.AGENTS / NAME), "Check your Codex installation path.")
    ensure(not (expected / ".git").exists(), "Git working tree detected. Use Git to update this copy.")
    candidates = m.discover().get(NAME, [])
    ensure(not candidates or candidates == [expected], "Multiple copies of Skill Updater found.")
    m.ROOT = expected.parent
    m.plain(m.ROOT).mkdir(parents=True, exist_ok=True)
    m.plain(expected)
    ensure(NAME not in m.disabled_names([NAME]), "Enable Skill Updater in Codex settings.")
    with m.exclusive(m.plain(m.HISTORY) / ".setup"):
        if m.pending_id(NAME):
            m.recover(NAME)
        old = m.snapshot(expected) if expected.exists() else None
        new = m.snapshot(payload)
        current = m.history(NAME)
        prior = None
        if old is not None and old != new:
            if current:
                ensure(current["digest"] == m.digest(old),
                       "Local changes detected. Save your changes and restore the original files.")
            version = m.metadata(old, NAME) or "0.0.0"
            ensure(tuple(map(int,version.split("."))) < (2,3,2),
                   "A newer version is installed, or the files differ for this version.")
            prior = m.baseline(current or {}, old)
            prior["version"] = version
        if old is None:
            ensure(not current, "Another installation has a history here. Check the previous installation directory.")
        runtime = prepare_runtime(m)
        check_install(payload, runtime)
        if old == new:
            check_install(expected, runtime)
            print("current")
            return
        desired = dict(digest=m.digest(new), version=VERSION)
        directory = m.switch(NAME, expected, old, new, prior, desired, current,
                             action="self-update" if old else "import",
                             verify=lambda target: check_install(target, runtime))
        print("updated" if old else "installed")
        if old:
            print(directory)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
