"""Read-only by default. Python 3.12+, standard library only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import tempfile
import threading
import time
import urllib.error
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tomllib
import urllib.parse
import urllib.request
import uuid
import zipfile

VERSION = "2.3.2"
HERE = Path(__file__).resolve().parent
# Embedded Python uses an isolated ._pth file and omits the script directory.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import insights

SOURCES = json.loads((HERE / "sources.json").read_text("utf-8"))
HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
ROOT = HOME / "skills"
AGENTS = (Path.home() / ".agents" / "skills").resolve()
HISTORY = HOME / "skill-updates"
RUNTIME = HISTORY / ".runtime" / VERSION
if os.name == "nt" and (RUNTIME / "git/cmd/git.exe").is_file():
    os.environ["PATH"] = str(RUNTIME / "git/cmd") + os.pathsep + os.environ.get("PATH", "")
SHA = re.compile("[0-9a-f]{40}")
NAME = re.compile("[a-z0-9][a-z0-9-]{0,63}")
LIMIT = 64 * 1024 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe_path(rel):
    for part in rel.split("/"):
        require(part and not part.endswith((" ", ".")) and not re.search(
            r'[\\:<>"|?*\x00-\x1f]', part) and not re.fullmatch(
            r'(?i)(?:con|nul|aux|prn|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?', part)
            and part.lower() != ".git", f"Unsafe path {rel!r}")
    return rel


def plain(path):
    require(not path.is_symlink() and not path.is_junction(), f"Linked path: {path}")
    return path


def snapshot(folder, *, git_root=False):
    plain(folder)
    require(folder.is_dir(), f"Missing folder {folder}")
    files = {}
    total = 0

    def visit(directory):
        nonlocal total
        for file in directory.iterdir():
            plain(file)
            if git_root and directory == folder and file.name == ".git":
                continue
            if file.is_dir():
                visit(file)
                continue
            if file.suffix in (".pyc", ".pyo") and file.parent.name == "__pycache__":
                continue
            info = file.stat()
            require(stat.S_ISREG(info.st_mode), f"Special file: {file}")
            total += info.st_size
            require(info.st_size <= LIMIT and total <= 4 * LIMIT, "Skill too large")
            files[safe_path(file.relative_to(folder).as_posix())] = file.read_bytes()
    visit(folder)
    require("SKILL.md" in files, "Missing SKILL.md")
    return files


def digest(files):
    hashes = {p: hashlib.sha256(data).hexdigest() for p, data in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


TEXT = (".md", ".txt", ".json", ".yaml", ".yml", ".py", ".csv", ".toml", ".ps1", ".js", ".sh")


def normalize(path, content):
    if path.lower().endswith(TEXT) and b"\0" not in content:
        return content.replace(b"\r\n", b"\n")
    return content


def canonical(files):
    return {path: normalize(path, content) for path, content in files.items()}


def metadata(files, name):
    header = files["SKILL.md"].decode("utf-8-sig").replace("\r\n", "\n").split("\n---", 1)
    require(len(header) == 2 and header[0].startswith("---\n"), "Invalid frontmatter")
    fields = header[0]
    require(re.search(rf"""(?m)^name:\s*['"]?{re.escape(name)}['"]?[ \t]*$""", fields)
            and re.search(r"(?m)^description:[ \t]*\S", fields), "Skill name/description mismatch")
    version = re.search(r"""(?m)^\s*(?:version|last-updated):\s*['"]?([\w.+-]+)""", fields)
    return version[1] if version else None


def get(url, limit=LIMIT):
    req = urllib.request.Request(url, headers={"User-Agent": "codex-skill-updater"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        require(urllib.parse.urlsplit(resp.url).hostname == urllib.parse.urlsplit(url).hostname,
                "Unexpected redirect")
        data = resp.read(limit + 1)
        require(len(data) <= limit, "Response too large")
        return data


class RateLimited(RuntimeError):
    pass


limited = False


def api(repo, path):
    global limited
    if not limited:
        try:
            return json.loads(get(f"https://api.github.com/repos/{repo}/{path}".rstrip("/")))
        except urllib.error.HTTPError as err:
            if err.code != 429 and not (err.code == 403 and (err.headers.get("X-RateLimit-Remaining") == "0" or "rate limit" in str(err).lower())):
                raise
            limited = True
    raise RateLimited("GitHub API unavailable; ancestry cannot be verified through the API")


def git_ref(repo, channel):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="0", GIT_OPTIONAL_LOCKS="0")
    ref = "refs/tags/v*" if channel == "tags" else "HEAD"
    output = subprocess.run(["git", "-c", "credential.helper=", "ls-remote",
        "https://github.com/" + repo + ".git", ref], env=env, cwd=HERE.anchor,
        capture_output=True, text=True, timeout=40, check=True).stdout.splitlines()
    refs = {name: sha for sha, name in (line.split() for line in output)}
    if channel != "tags":
        return refs["HEAD"]
    versions = {tuple(map(int, key[11:].split("."))): key for key in refs
                if re.fullmatch(r"refs/tags/v\d+\.\d+\.\d+", key)}
    require(versions, "No stable tags")
    tag = versions[max(versions)]
    return refs.get(tag + "^{}", refs[tag])


@lru_cache(maxsize=64)
def revision(repo, channel):
    try:
        if channel == "tags":
            sha = git_ref(repo, channel)
        else:
            sha = api(repo, "commits/HEAD")["sha"]
    except RateLimited:
        sha = git_ref(repo, channel)
    require(SHA.fullmatch(sha), "Bad revision")
    return sha


@lru_cache(maxsize=4)
def tree(repo, sha):
    result = api(repo, f"git/trees/{sha}?recursive=1")
    require(result["truncated"] is False, "Partial GitHub tree")
    return result["tree"]


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def adapt_ui(data, target):
    text = data.decode()
    original = ("Run these examples from the directory containing this SKILL.md. "
                "To keep your shell in the project, replace " + chr(96) + "scripts/search.py"
                + chr(96) + " with its quoted absolute path inside the installed skill.")
    local = ("These examples use the absolute path of this Codex installation. "
             "If python is unavailable, use the Python interpreter bundled with Codex.")
    require("python scripts/search.py" in text and original in text, "Review changed UI path format")
    return text.replace(original, local).replace(
        "python scripts/search.py", f'python "{target.as_posix()}/scripts/search.py"').encode()


@lru_cache(maxsize=1)
def archive_tree(repo, sha, prefix, name):
    entries = []
    total = 0
    with zipfile.ZipFile(io.BytesIO(get(f"https://codeload.github.com/{repo}/zip/{sha}"))) as z:
        for info in z.infolist():
            path = info.filename.partition("/")[2]
            if info.is_dir() or not path.startswith(prefix):
                continue
            if name == "seo-audit" and not prefix and not (path == "skill/SKILL.md" or path.startswith(("skill/references/", "docs/"))):
                continue
            total += info.file_size
            require(total <= 4 * LIMIT and info.file_size <= LIMIT, "Archive size limit")
            require(not stat.S_ISLNK(info.external_attr >> 16), "Unsupported archive link")
            content = z.read(info)
            entries.append(dict(type="blob", mode="100644", path=path, size=len(content),
                                sha=blob(content), content=content))
    return entries


def fetch(name, source, sha, current, target):
    repo = source["repo"]
    prefix = source["path"] + "/" if source["path"] else ""
    result, seen = {}, set()
    total = 0
    try:
        entries = tree(repo, sha)
    except RateLimited:
        entries = archive_tree(repo, sha, prefix, name)
    for entry in entries:
        path = entry["path"]
        if not path.startswith(prefix) or entry["type"] == "tree":
            continue
        rel = path[len(prefix):]
        if name == "seo-audit" and not prefix:
            if rel.startswith("skill/"):
                rel = rel[6:]
                if rel != "SKILL.md" and not rel.startswith("references/"):
                    continue
            elif not rel.startswith("docs/"):
                continue
        safe_path(rel)
        require(entry["mode"] in ("100644", "100755") and entry["type"] == "blob",
                f"Unsupported entry: {rel}")
        require(rel.casefold() not in seen, f"Duplicate: {rel}")
        seen.add(rel.casefold())
        total += entry["size"]
        require(entry["size"] <= LIMIT and total <= 4 * LIMIT and len(seen) <= 10000,
                "Source exceeds file or size limit")
        data = current.get(rel, b"")
        # Preserve equivalent Windows text checkouts without normalizing binaries.
        crlf_copy = (rel in current and b"\r\n" in data and b"\0" not in data
                     and rel.lower().endswith(TEXT)
                     and blob(data.replace(b"\r\n", b"\n")) == entry["sha"])
        if rel not in current or (blob(data) != entry["sha"] and not crlf_copy):
            url = f"https://raw.githubusercontent.com/{repo}/{sha}/{urllib.parse.quote(path)}"
            data = entry["content"] if "content" in entry else get(url)
            require(blob(data) == entry["sha"], f"Blob mismatch: {rel}")
            if (name == "ui-ux-pro-max" and rel == "SKILL.md" and
                    b"These examples use the absolute path of this Codex installation." in current.get(rel, b"")):
                data = adapt_ui(data, target)
        result[rel] = data
    metadata(result, name)
    return result


ID = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{8}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")


def read_json(path, default=None):
    if not plain(path).exists():
        return default
    return json.loads(path.read_text("utf-8-sig"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(uuid.uuid4().hex + ".tmp")
    with temp.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(plain(path))


def state(name):
    require(NAME.fullmatch(name), "Invalid skill name")
    return plain(plain(HISTORY) / name)


def history(name):
    return read_json(state(name) / "current.json")


@contextmanager
def exclusive(folder):
    """The OS releases this lock even when the process is killed."""
    plain(folder).mkdir(parents=True, exist_ok=True)
    with plain(folder / ".mutex").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def pending_id(name):
    marker = plain(state(name) / "updating.lock")
    if marker.is_file():
        value = marker.read_text("utf-8").strip()
        require(ID.fullmatch(value), "Invalid operation marker")
        return value


def recover(name):
    folder = state(name)
    target = plain(plain(ROOT) / name)
    with exclusive(folder):
        ident = pending_id(name)
        if not ident:
            return "clean"
        directory = plain(folder / ident)
        record = read_json(directory / "receipt.json")
        require(record and record["backup"] == ident, "Review incomplete receipt")
        before = plain(directory / "before")
        pointer = history(name)
        if not target.exists():
            require(before.is_dir() and digest(snapshot(before)) == record["previous"]["digest"],
                    "Backup missing or changed")
            require(not pointer or pointer["backup"] != ident, "Committed target missing")
            before.rename(target)
            action = "recovered"
        elif not before.exists():
            require(digest(snapshot(target)) == record["previous"]["digest"], "Review previous installation")
            action = "unchanged"
        else:
            require(digest(snapshot(before)) == record["previous"]["digest"]
                    and digest(snapshot(target)) == record["digest"], "Review interrupted update")
            require(pointer == record or (pointer or {}).get("backup") == record.get("parent"),
                    "Receipt advanced during recovery")
            write_json(folder / "current.json", record)
            action = "completed"
        (folder / "updating.lock").unlink()
        return action


def switch(name, target, old, new, previous, desired, expected_record, action="update", cursor=None,
           verify=None):
    """Keep immutable preimages for both updates and rollbacks."""
    folder = state(name)
    require(target == ROOT / name and NAME.fullmatch(name), "Unexpected destination")
    plain(ROOT)
    plain(target)
    metadata(new, name)
    with exclusive(folder):
        require(not pending_id(name), "Run recover first")
        require(history(name) == expected_record, "History changed")
        if old is not None:
            require(folder.stat().st_dev == target.stat().st_dev, "Different backup volume")
            require(snapshot(target) == old, "Installation changed during check")
        else:
            require(not target.exists(), "Destination already exists")
            require(folder.stat().st_dev == ROOT.stat().st_dev, "Different backup volume")
        ident = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
        directory = folder / ident
        directory.mkdir()
        original = directory / "before"
        incoming = directory / "incoming"
        incoming.mkdir()
        for rel, content in new.items():
            path = incoming / safe_path(rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            if old and rel in old and os.name != "nt":
                path.chmod((target / rel).stat().st_mode & 0o777)
        require(snapshot(incoming) == new and digest(new) == desired["digest"], "Staging verification failed")
        record = dict(desired, backup=ident, previous=previous, action=action,
                      parent=(expected_record or {}).get("backup"),
                      cursor=cursor if action == "rollback" else (ident if old is not None else None))
        write_json(directory / "receipt.json", record)
        if old is None:
            incoming.rename(target)
            try:
                if verify:
                    verify(target)
                write_json(folder / "current.json", record)
            except BaseException:
                target.rename(incoming)
                raise
            return str(directory)
        marker = folder / "updating.lock"
        marker.write_text(ident, encoding="utf-8")
        placed = False
        moved = False
        try:
            target.rename(original)
            moved = True
            require(snapshot(original) == old, "Backup verification failed")
            incoming.rename(target)
            placed = True
            require(snapshot(target) == new, "Installed files differ from plan")
            if verify:
                verify(target)
            write_json(folder / "current.json", record)
        except BaseException:
            if history(name) != record:
                if placed:
                    target.rename(incoming)
                if moved:
                    original.rename(target)
                marker.unlink()
            raise
        marker.unlink()
        return str(directory)


def backups(name):
    folder = state(name)
    result = []
    current = history(name)
    if not folder.exists():
        return result
    for directory in sorted(folder.iterdir(), reverse=True):
        if not ID.fullmatch(directory.name) or not plain(plain(directory) / "before").is_dir():
            continue
        receipt = read_json(directory / "receipt.json")
        if receipt and receipt.get("previous"):
            result.append(dict(id=directory.name, action=receipt.get("action", "update"),
                               commit=receipt["previous"].get("commit"),
                               version=receipt["previous"].get("version"),
                               next=(current or {}).get("cursor", (current or {}).get("backup")) == directory.name))
    return result


def rollback(name, target, old, receipt, args, report):
    require(receipt, "No prior installation")
    require(digest(old) == receipt["digest"], "Local files changed after update")
    ident = args.backup or receipt.get("cursor", receipt["backup"])
    require(ident and ID.fullmatch(ident), "No previous backup")
    directory = plain(state(name) / ident)
    saved = read_json(directory / "receipt.json")
    require(saved and saved["backup"] == ident and saved.get("previous"), "Unknown backup")
    new = snapshot(directory / "before")
    dest = saved["previous"]
    require(digest(new) == dest["digest"], "Backup changed")
    report["restored"] = metadata(new, name) or dest.get("commit", dest["digest"])[:12]
    report["backup"] = switch(name, target, old, new, baseline(receipt, old), dest, receipt,
                              action="rollback", cursor=dest.get("cursor"))
    report["status"] = "restored"


def disabled(found=None):
    config = HOME / "config.toml"
    if not config.exists():
        return set()
    settings = tomllib.loads(config.read_text("utf-8-sig"))
    ignored = set()
    for name, paths in (found if found is not None else discover()).items():
        for directory in paths:
            file = (directory / "SKILL.md").resolve()
            for row in settings.get("skills", {}).get("config", []):
                if row.get("name") == name or ("path" in row and Path(row["path"]).expanduser().resolve() == file):
                    if row.get("enabled") is False:
                        ignored.add(file)
                    else:
                        ignored.discard(file)
    return ignored


def discover():
    found = {}
    for parent in dict.fromkeys((ROOT, AGENTS)):
        if not plain(parent).is_dir():
            continue
        for child in parent.iterdir():
            if child.name.startswith(".") or not (child / "SKILL.md").is_file():
                continue
            found.setdefault(child.name, []).append(child)
    return found


def validate_source(source):
    repo = source["repo"]
    require(REPO.fullmatch(repo) and repo.split("/")[1] not in (".", ".."), "GitHub owner/repo required")
    require(SHA.fullmatch(source["commit"]), "Expected full commit hash")
    if source["path"]:
        safe_path(source["path"])
    require(source.get("channel", "head") in ("head", "tags"), "Unknown channel")
    return source


def from_lock(path, name):
    item = read_json(path, {}).get("skills", {}).get(name)
    if not item or item.get("sourceType", "github") != "github":
        return None
    directory = item.get("skillPath", "").replace("\\", "/").removesuffix("SKILL.md").strip("/")
    if not item.get("commit") or not item.get("source") or not item.get("skillPath"):
        return None
    return validate_source(dict(repo=item["source"], commit=item["commit"], path=directory))


def detect(name, target):
    registered = read_json(state(name) / "source.json")
    if registered:
        return validate_source(registered), "registered"
    if (target / ".git").exists():
        def git(*args):
            return subprocess.run(["git", "-C", str(target), *args], capture_output=True,
                                  text=True, timeout=10, check=True).stdout.strip()
        origin = git("config", "--local", "--get", "remote.origin.url")
        match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?", origin)
        if match:
            return validate_source(dict(repo=match[1], commit=git("rev-parse", "HEAD"), path="")), "git"
        return None, "git"
    locked = from_lock(target.parent.parent / ".skill-lock.json", name)
    if locked:
        return locked, "lock"
    manifest = target / "sources.json"
    if manifest.is_file() and name not in SOURCES:
        items = read_json(manifest).get("sources", [])
        if len(items) == 1 and {"repository", "path", "sha"} <= items[0].keys():
            item = items[0]
            return validate_source(dict(repo=item["repository"], path=item["path"], commit=item["sha"])), "manifest"
    if name in SOURCES:
        return validate_source(SOURCES[name]), "catalog"
    return None, "local"


def baseline(source, files):
    item = {key: source[key] for key in ("repo", "commit", "path", "channel", "cursor",
            "local_files", "version") if key in source}
    item["digest"] = digest(files)
    return item


def is_ahead(repo, base, sha):
    try:
        return api(repo, f"compare/{base}...{sha}?per_page=1")["status"] == "ahead"
    except RateLimited:
        # Only fetch commit history. Never check out or run code from a remote.
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="0")
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY", "GIT_INDEX_FILE",
                        "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
                env.pop(key, None)

            def git(*args, check=True):
                return subprocess.run(["git", "-c", "credential.helper=", "-c", "gc.auto=0", *args],
                                      cwd=temp, env=env, capture_output=True, timeout=90,
                                      check=check).returncode
            git("init", "--bare", "--quiet")
            git("fetch", "--filter=tree:0", "--no-tags", "--no-recurse-submodules",
                "https://github.com/" + repo + ".git", sha, base)
            code = git("merge-base", "--is-ancestor", base, sha, check=False)
            require(code in (0, 1), "Could not verify history")
            return code == 0


def merge_files(original, local, incoming):
    """Preserve independent local edits. Concurrent edits of one file require review."""
    merged = dict(incoming)
    conflicts, kept = [], []
    for path in sorted(original.keys() | local.keys()):
        before, ours, theirs = (files.get(path) for files in (original, local, incoming))
        if before == ours or ours == theirs:
            continue
        if before != theirs:
            conflicts.append(path)
        else:
            kept.append(path)
            if ours is None:
                merged.pop(path, None)
            else:
                merged[path] = ours
    return merged, conflicts, kept


_repo_locks = {}
_locks_guard = threading.Lock()


def repo_lock(repo):
    with _locks_guard:
        return _repo_locks.setdefault(repo, threading.Lock())


def resolve_revision(source, args, report):
    repo = source["repo"]
    channel = source.get("channel", "head")
    ttl = getattr(args, "cache_minutes", 0)
    if not ttl or getattr(args, "full", False):
        return revision(repo, channel)
    key = hashlib.sha256(f"{repo}/{channel}".encode()).hexdigest()
    path = plain(plain(HISTORY) / ".cache") / (key + ".json")
    cached = read_json(path, {})
    age = time.time() - cached.get("time", 0)
    if 0 <= age < ttl * 60 and SHA.fullmatch(cached.get("sha", "")):
        report["cached_seconds"] = int(age)
        return cached["sha"]
    sha = revision(repo, channel)
    write_json(path, dict(sha=sha, time=time.time()))
    return sha


def examine(name, target, args, report):
    receipt = history(name)
    git_dir = (target / ".git").exists()
    old = snapshot(target, git_root=git_dir)
    if args.command == "rollback":
        require(not git_dir, "Git checkout")
        if receipt and digest(old) != receipt["digest"]:
            report["status"] = "local_changes"
            return
        rollback(name, target, old, receipt, args, report)
        return
    source, origin = detect(name, target)
    report["origin"] = origin
    if not source and receipt and receipt.get("repo") and "path" in receipt:
        source = validate_source(receipt)
    if not source:
        if name == "skill-updater":
            report["installed"] = metadata(old, name)
        report["status"] = "untracked"
        return
    report["installed"] = metadata(old, name)
    repo = source["repo"]
    base = receipt if receipt and receipt.get("repo") else source
    require(base["repo"] == repo and SHA.fullmatch(base["commit"]), "Source mismatch")
    if "path" in base:
        require(source["path"] == base["path"], "Source folder changed")
    report.update(repo=repo, base=base["commit"])
    if getattr(args, "health", False):
        try:
            info = api(repo, "")
            report["repository"] = {key: info.get(key) for key in ("archived", "disabled", "pushed_at")}
        except Exception as exc:
            report["health_error"] = str(exc)
    external = target.parent != ROOT or git_dir or origin == "lock"
    if external and args.command != "check":
        report["status"] = "external_manager"
        return
    matches = base.get("digest") in (digest(old), digest(canonical(old)))
    if not matches and base.get("digest"):
        windows = {p: b.replace(b"\n", b"\r\n") if p.lower().endswith(TEXT) and b"\0" not in b else b
                   for p, b in canonical(old).items()}
        matches = digest(windows) == base["digest"]
    with repo_lock(repo):
        original = None
        if not matches or base.get("local_files"):
            try:
                original = fetch(name, source, base["commit"], old, target)
            except Exception as exc:
                if matches or not base.get("digest"):
                    raise
                report.update(status="local_changes", verification_error=str(exc))
                return
            if canonical(original) != canonical(old):
                report["local_files"] = sorted(p for p in original.keys() | old.keys()
                                               if original.get(p) != old.get(p))
                if not args.merge_local:
                    report["status"] = "local_changes"
                    return
        sha = resolve_revision(source, args, report)
        report["candidate"] = sha
        if args.command == "update":
            require(sha == args.revision, "Source advanced; check again")
        if sha == base["commit"] and not getattr(args, "full", False):
            report["status"] = "current"
            return
        new = fetch(name, source, sha, old, target)
        report["upstream"] = metadata(new, name)
        if report.get("local_files"):
            new, conflicts, kept = merge_files(original, old, new)
            report.update(conflicts=conflicts, preserved=kept)
            if conflicts:
                report["status"] = "conflict"
                return
        if canonical(new) == canonical(old):
            report["status"] = "current"
            return
        report["changed"] = sorted(p for p in new if new[p] != old.get(p))
        report["removed"] = sorted(old.keys() - new.keys())
        if sha == base["commit"]:
            report["status"] = "source_mismatch"
            return
        if not is_ahead(repo, base["commit"], sha):
            report["status"] = "diverged"
            return
    report["status"] = "external_update" if external else "available"
    context = insights.for_revision(args.profile, args.confirmations, name, sha)
    report.update(insights.analyze(name, old, new, context))
    report["compare"] = f"https://github.com/{repo}/compare/{base['commit']}...{sha}"
    preferences = read_json(state(name) / "policy.json", {})
    if preferences.get("pin") or preferences.get("skip") == sha:
        report["status"] = "pinned" if preferences.get("pin") else "skipped"
        return
    if args.command == "update":
        if report["risk"] == "high" and not args.reviewed:
            report["status"] = "review_required"
            return
        dest = baseline(dict(source, commit=sha), new)
        dest.update(version=report["upstream"], local_files=report.get("preserved", []))
        previous = baseline({**source, **base, "version": report["installed"]}, old)
        report["backup"] = switch(name, target, old, new, previous, dest, receipt)
        report["status"] = "updated"


def export_set(names, destination, found, ignored):
    require(not destination.exists(), "Use a new archive path")
    manifest = {"format": 1, "skills": {}}
    payload = {}
    total = 0
    for name in dict.fromkeys(names):
        require(NAME.fullmatch(name) and len(found.get(name, [])) == 1, f"Missing or duplicate: {name}")
        target = found[name][0]
        require((target / "SKILL.md").resolve() not in ignored, "Disabled skill: " + name)
        files = snapshot(target, git_root=(target / ".git").exists())
        metadata(files, name)
        for rel, data in files.items():
            require(not re.search(r"(?i)(^|/)(\.env($|\.)|id_rsa|id_ed25519|credentials\.json|.*\.(pem|pfx|key)$)", rel),
                    "Review sensitive file: " + rel)
            total += len(data)
            require(total < 4 * LIMIT, "Export too large")
            payload[f"{name}/{rel}"] = data
        source, _ = detect(name, target)
        source = history(name) or source or {}
        info = {"digest": digest(files)}
        if source.get("repo") and "path" in source and source.get("digest") == digest(files) and not source.get("local_files"):
            info.update({k: source[k] for k in ("repo", "commit", "path", "channel") if k in source})
        manifest["skills"][name] = info
    with zipfile.ZipFile(destination, "x", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
        for rel, data in payload.items():
            z.writestr(rel, data)
    return dict(status="exported", skills=list(manifest["skills"]), sha256=file_hash(destination))


def file_hash(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_bundle(path, expected=None):
    require(path.stat().st_size <= 4 * LIMIT, "Archive too large")
    data = path.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if expected:
        require(expected.lower() == actual, "Wrong archive SHA-256")
    skills, seen = {}, set()
    total = 0
    manifest = None
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        require(len(archive.infolist()) <= 25000, "Too many entries")
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            path_key = safe_path(entry.filename)
            require(path_key.casefold() not in seen and not stat.S_ISLNK(entry.external_attr >> 16),
                    "Duplicate or linked entry")
            seen.add(path_key.casefold())
            total += entry.file_size
            require(total <= 4 * LIMIT and entry.file_size <= LIMIT, "Archive limit")
            if path_key == "manifest.json":
                manifest = json.loads(archive.read(entry))
                require(manifest["format"] == 1, "Unknown transfer format")
                continue
            name, _, rel = path_key.partition("/")
            require(NAME.fullmatch(name) and rel, "Invalid archive root")
            skills.setdefault(name, {})[rel] = archive.read(entry)
    require(skills, "Empty bundle")
    sources = {}
    if manifest:
        require(set(skills) == set(manifest["skills"]), "Manifest mismatch")
    for name, files in skills.items():
        metadata(files, name)
        if manifest:
            item = manifest["skills"][name]
            require(item["digest"] == digest(files), "Transfer integrity check failed")
            if "repo" in item:
                sources[name] = validate_source({k: item[k] for k in ("repo","path","commit","channel") if k in item})
    return skills, sources, actual


def install_bundle(args, found, ignored):
    skills, sources, actual = read_bundle(args.file, args.sha256)
    if args.command == "inspect":
        return [dict(name=name, status="exists" if name in found else "new", sha256=actual,
                     source=sources.get(name), version=metadata(files, name), files=len(files),
                     dependencies=insights.dependency_report(name, files)) for name, files in skills.items()]
    if args.command == "self-update":
        name = "skill-updater"
        require(set(skills) == {name}, "Expected one updater")
        target = ROOT / name
        require(found.get(name) == [target] and (target / "SKILL.md").resolve() not in ignored,
                "Expected enabled updater in Codex skill directory")
        require({"scripts/manage.py", "scripts/sources.json", "scripts/insights.py"} <= skills[name].keys(),
                "Incomplete updater package")
        require(not (target/".git").exists(), "Git checkout")
        old, new = snapshot(target), skills[name]
        if old == new:
            return [dict(name=name, status="current")]
        before = history(name)
        require(not before or before["digest"] == digest(old), "Local updater changed")
        prior = baseline(before or {}, old)
        prior["version"] = metadata(old, name)
        next_version = metadata(new, name)
        require(next_version and re.fullmatch(r"\d+\.\d+\.\d+", next_version), "Missing release version")
        installed_version = prior["version"] or "0.0.0"
        require(tuple(map(int, next_version.split("."))) > tuple(map(int, installed_version.split("."))),
                "Use rollback to restore an older version")
        for rel, content in new.items():
            if rel.endswith(".py"):
                compile(content, rel, "exec")
        json.loads(new["scripts/sources.json"])
        backup = switch(name, target, old, new, prior, dict(digest=digest(new), version=next_version),
                        before, action="self-update")
        return [dict(name=name, status="updated", backup=backup, version=next_version)]
    result = []
    plain(ROOT).mkdir(parents=True, exist_ok=True)
    for name, files in skills.items():
        try:
            if name in found or (ROOT / name).exists() or history(name):
                result.append(dict(name=name, status="skipped_existing"))
                continue
            require(name not in disabled_names([name]), "Disabled skill")
            if name == "ui-ux-pro-max":
                files["SKILL.md"] = re.sub(rb'python "[^"\r\n]+/ui-ux-pro-max/scripts/search.py"',
                    lambda _: f'python "{(ROOT/name).as_posix()}/scripts/search.py"'.encode(), files["SKILL.md"])
            desired = dict(sources.get(name, {}), digest=digest(files), version=metadata(files, name))
            switch(name, ROOT / name, None, files, None, desired, None, action="import")
            result.append(dict(name=name, status="imported"))
        except Exception as exc:
            result.append(dict(name=name, status="error", error=str(exc)))
    return result


def disabled_names(names):
    mapping = {n: [ROOT / n] for n in names}
    blocked = disabled(mapping)
    return {n for n in names if (ROOT / n / "SKILL.md").resolve() in blocked}


def register(args, target):
    require(not (target / ".git").exists(), "Git-managed checkout")
    source = validate_source(dict(repo=args.repo, path=args.path.strip("/"), commit=args.commit,
                                  channel=args.channel))
    files = snapshot(target)
    upstream = fetch(args.name, source, args.commit, files, target)
    require(canonical(files) == canonical(upstream), "Source differs from installed files")
    source["digest"] = digest(files)
    folder = state(args.name)
    with exclusive(folder):
        current = history(args.name)
        require(not current or not current.get("repo") or
                (current["repo"], current["commit"]) == (args.repo, args.commit), "History differs")
        require(snapshot(target) == files, "Installation changed")
        write_json(folder / "source.json", source)
    return dict(status="registered", name=args.name, **source)


def notifications(rows, label, threshold):
    levels = {"high": 3, "medium": 2, "low": 1, "unknown": 0}
    directory = plain(plain(HISTORY) / ".notifications")
    key = hashlib.sha256((label + "/" + threshold).encode()).hexdigest()
    path = directory / (key + ".json")
    changes = []
    with exclusive(directory):
        previous = read_json(path, {})
        for row in rows:
            status = row["status"]
            name = row["name"]
            if status in ("current", "disabled"):
                previous.pop(name, None)
                continue
            issue = status in ("error", "interrupted", "conflict", "source_mismatch", "diverged", "duplicate")
            if not issue and status not in ("available", "external_update"):
                continue
            if not issue and levels[row["importance"]] < levels[threshold] and row["risk"] != "high":
                continue
            signature = [row.get(k) for k in ("status", "candidate", "importance", "risk", "error")]
            if signature != previous.get(name):
                changes.append(row)
                previous[name] = signature
        write_json(path, previous)
    return changes


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", action="version", version=VERSION)
    sub = cli.add_subparsers(dest="command", required=True)
    for action in ("check", "update", "batch", "notify"):
        op = sub.add_parser(action)
        op.add_argument("--profile", default="general")
        op.add_argument("--merge-local", action="store_true")
        if action in ("check", "notify"):
            op.add_argument("names", nargs="*")
            op.add_argument("--full", action="store_true")
            op.add_argument("--jobs", type=int, choices=range(1, 9), default=4)
            op.add_argument("--cache-minutes", type=int, default=0)
            if action == "notify":
                op.add_argument("--threshold", choices=("low", "medium", "high"), default="medium")
            op.add_argument("--health", action="store_true")
        else:
            op.add_argument("--reviewed", action="store_true", help="Acknowledge reviewed high-risk changes")
            if action == "update":
                op.add_argument("name")
                op.add_argument("--revision", required=True)
            else:
                op.add_argument("items", nargs="+", metavar="NAME@SHA")
    for action in ("history", "rollback", "recover", "register", "pin", "skip", "unpin"):
        op = sub.add_parser(action)
        op.add_argument("name")
        if action == "skip":
            op.add_argument("--revision", required=True)
        if action == "rollback":
            op.add_argument("--backup")
        elif action == "register":
            op.add_argument("--repo", required=True)
            op.add_argument("--path", default="")
            op.add_argument("--commit", required=True)
            op.add_argument("--channel", choices=("tags", "head"), default="head")
    op = sub.add_parser("doctor")
    op.add_argument("names", nargs="*")
    op = sub.add_parser("export")
    op.add_argument("file", type=Path)
    op.add_argument("names", nargs="+")
    for action in ("inspect", "import", "self-update"):
        op = sub.add_parser(action)
        op.add_argument("file", type=Path)
        op.add_argument("--sha256", required=action != "inspect")
    return cli


def run_one(name, paths, ignored, args):
    report = {"name": name}
    try:
        if not NAME.fullmatch(name):
            report["status"] = "untracked"
            return report
        if args.command == "history":
            return dict(name=name, status="history", backups=backups(name))
        if args.command == "recover":
            return dict(name=name, status=recover(name))
        operation = pending_id(name)
        if operation:
            if args.command in ("update", "rollback"):
                report["recovery"] = recover(name)
                paths = discover().get(name, [])
                ignored = disabled({name: paths})
            else:
                return dict(name=name, status="interrupted", backup=str(state(name) / operation))
        if len(paths) != 1:
            report["status"] = "duplicate" if paths else "missing"
        elif (paths[0] / "SKILL.md").resolve() in ignored:
            report["status"] = "disabled"
        elif args.command == "doctor":
            files = snapshot(paths[0], git_root=(paths[0] / ".git").exists())
            report.update(status="diagnostics", **insights.dependency_report(name, files))
            if name == "seo-audit":
                program = shutil.which("seomator")
                if program:
                    cli_package = Path(program).parent / "node_modules" / "@seomator" / "seo-audit" / "package.json"
                    version = read_json(cli_package, {}).get("version")
                    report.update(cli_version=version, skill_version=metadata(files, name))
                    if version:
                        report["version_mismatch"] = version != report["skill_version"]
        elif args.command == "register":
            return register(args, paths[0])
        elif args.command in ("pin", "unpin", "skip"):
            folder = state(name)
            with exclusive(folder):
                settings = {}
                if args.command == "pin":
                    settings["pin"] = digest(snapshot(paths[0]))
                elif args.command == "skip":
                    require(SHA.fullmatch(args.revision), "Full revision required")
                    settings["skip"] = args.revision
                write_json(folder / "policy.json", settings)
            report.update(status="policy_saved", policy=settings)
        elif args.command != "check" and paths[0].parent != ROOT:
            report["status"] = "external_manager"
        else:
            examine(name, paths[0], args, report)
    except Exception as exc:
        report.update(status="error", error=str(exc))
    return report


def run(args):
    found = discover()
    ignored = disabled(found)
    if args.command in ("inspect", "import", "self-update"):
        return install_bundle(args, found, ignored)
    if args.command == "export":
        return [export_set(args.names, args.file, found, ignored)]
    if hasattr(args, "profile"):
        label = args.profile
        custom = read_json(plain(HISTORY) / "profiles.json", {}).get(label, {})
        args.profile = insights.profile(label, custom)
        args.confirmations = custom
    if args.command == "batch":
        items = [item.partition("@") for item in args.items]
        require(len({name for name, _, _ in items}) == len(items) and
                all(NAME.fullmatch(name) and SHA.fullmatch(sha) for name, _, sha in items),
                "Use unique name@full-commit entries")
        require("skill-updater" not in {name for name, _, _ in items}, "Use self-update separately")
        results = []
        for name, _, sha in items:
            item = argparse.Namespace(**vars(args))
            item.command, item.revision = "update", sha
            results.append(run_one(name, found.get(name, []), ignored, item))
        return results
    if hasattr(args, "name"):
        return [run_one(args.name, found.get(args.name, []), ignored, args)]
    if HISTORY.is_dir():
        for directory in HISTORY.iterdir():
            if NAME.fullmatch(directory.name) and (directory / "updating.lock").exists():
                found.setdefault(directory.name, [])
    names = list(dict.fromkeys(args.names or sorted(found)))
    notify = args.command == "notify"
    if notify:
        args.command = "check"
    with ThreadPoolExecutor(max_workers=getattr(args, "jobs", 1)) as workers:
        rows = list(workers.map(lambda name: run_one(name, found.get(name, []), ignored, args), names))
    rank = {"high": 0, "medium": 1, "low": 2, "unknown": 3}
    rows.sort(key=lambda row: (rank.get(row.get("importance"), 4), row["name"]))
    if notify:
        args.command = "notify"
        return notifications(rows, label, args.threshold)
    return rows


def main():
    args = parser().parse_args(sys.argv[1:] or ["check"])
    for method in (revision, tree, archive_tree):
        if hasattr(method, "cache_clear"):
            method.cache_clear()
    try:
        rows = run(args)
    except Exception as exc:
        rows = [dict(status="error", error=str(exc))]
    failed = False
    for row in rows:
        status = row["status"]
        if args.command in ("update", "rollback", "batch", "self-update"):
            failed |= status not in ("updated", "restored", "current")
        else:
            failed |= status in ("error", "source_mismatch", "missing", "duplicate", "interrupted", "conflict")
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
