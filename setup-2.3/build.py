"""Build the Windows x64 release from the pinned official embeddable archives."""
import hashlib
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
from PIL import Image, ImageDraw

base = Path(__file__).resolve().parent
project = base.parent
work = base / "build"
work.mkdir(exist_ok=True)
packages = {
    # https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip
    "Python": ("python.zip", "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"),
    # https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip
    "Git": ("git.zip", "e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28")
}
files = ["LICENSE", "SKILL.md", "install.ps1", "agents/openai.yaml", "scripts/insights.py", "scripts/manage.py",
         "scripts/sources.json", "tests/test_updates.py", "tests/test_release.py"]


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def icon():
    canvas = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((1,1,254,254),radius=60,fill="#134FB8")
    draw.arc((47,47,209,209), start=190, end=329, width=22, fill="white")
    draw.polygon([(163,104),(218,104),(218,49)],fill="white")
    draw.arc((47,47,209,209), start=10, end=149, width=22, fill="#90E9DF")
    draw.polygon([(93,152),(38,152),(38,207)],fill="#90E9DF")
    draw.ellipse((111,111,145,145), fill="white")
    canvas.save(work / "app.ico", sizes=[(i,i) for i in [16,24,32,48,64,128,256]])


def build():
    icon()
    resources = {"Worker": base / "deploy.py", "Skill": work / "skill.zip"}
    for key, (name, sha) in packages.items():
        path = base / "dependencies" / name
        if checksum(path) != sha:
            raise ValueError(f"{name} checksum mismatch")
        resources[key] = path
    with ZipFile(resources["Skill"], "w", ZIP_DEFLATED) as z:
        for path in files:
            z.write(project / "skill-updater" / path, "skill-updater/" + path)
    hashes = work / "Hashes.cs"
    declarations = [f'    internal const string {key} = "{checksum(file)}";' for key,file in resources.items()]
    hashes.write_text("internal static class Hashes {\n" + "\n".join(declarations) + "\n}\n", encoding="utf-8")
    exe = work / "Skill-Updater-Setup.exe"
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
                    "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
                    "/win32icon:" + str(work / "app.ico"), "/win32manifest:" + str(base / "app.manifest"),
                    "/out:" + str(exe), *[f"/resource:{file},{file.name}" for file in resources.values()],
                    str(hashes), str(base / "Setup.cs")], cwd=work, check=True)
    artifact = project / "Skill-Updater-2.3.1-Windows-x64.zip"
    with ZipFile(artifact, "w", ZIP_STORED) as z:
        z.write(exe, exe.name)
    with ZipFile(artifact) as z:
        assert z.namelist() == [exe.name] and hashlib.sha256(z.read(exe.name)).hexdigest() == checksum(exe)
    for path in [exe,artifact,resources["Skill"]]:
        print(path.name,path.stat().st_size,checksum(path))


if __name__ == "__main__":
    build()
