"""Local, explainable triage. The skill verifies project impact against release notes."""
import ast
import difflib
import importlib.util
import re
import shutil
import sys
from pathlib import Path

PROFILES = {
    "general": set(),
    "android": {"adaptive", "android-cli", "mobile-android-design", "ui-ux-pro-max"},
    "web": {"web-quality-audit", "webapp-testing", "web-design-guidelines", "frontend-design",
            "accessibility", "astro", "seo", "seo-audit", "clone-website", "landing-page-design",
            "gemini-frontend-design", "nano-banana-parallax", "ui-ux-pro-max"},
    "design": {"figma-designer", "logo-design", "ui-ux-pro-max", "unslop-ui", "frontend-design"},
    "analytics": {"seo", "seo-audit", "web-quality-audit", "ui-ux-pro-max"},
}
REQUIRED = {"skill-updater": ["git"], "seo-audit": ["node", "seomator"], "android-cli": ["android"]}
CODE = {".py", ".js", ".cjs", ".mjs", ".ps1", ".sh", ".bat", ".cmd", ".ts", ".rb"}
BINARY = {".exe", ".dll", ".so", ".dylib", ".pyd", ".msi", ".com", ".jar"}
MANIFESTS = {"requirements.txt", "pyproject.toml", "package.json", "package-lock.json",
             "pipfile", "poetry.lock", "uv.lock", "openai.yaml", ".mcp.json"}
CAPABILITIES = {
    "process": r"\b(subprocess|os\.system|child_process|start-process|invoke-expression|exec|eval)\b",
    "network": r"\b(requests\.(get|post)|urlopen|curl|wget|invoke-webrequest|fetch\s*\()",
    "permissions": r"\b(allowed-tools|permissions|sudo|runas|administrator|authorization)\b",
    "deletion": r"\b(unlink|rmtree|remove-item|rm\s+-[a-z]*r)\b",
}


def imports(data):
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError):
        return set()
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.add(node.module.split(".")[0])
    return modules - sys.stdlib_module_names


def dependency_report(name, files):
    modules = set()
    local = set()
    for path, data in files.items():
        if path.endswith(".py") and "tests" not in Path(path).parts:
            modules.update(imports(data))
            local.add(Path(path).stem)
            if path.endswith("/__init__.py"):
                local.add(Path(path).parent.name)
    return {
        "commands": {cmd: bool(shutil.which(cmd)) for cmd in REQUIRED.get(name, [])},
        "python_imports_to_check": sorted(m for m in modules - local if importlib.util.find_spec(m) is None),
        "manifests": sorted(p for p in files if Path(p).name.lower() in MANIFESTS),
    }


def analyze(name, old, new, profile):
    evidence = []
    signals, added_imports = set(), set()
    code, docs_only, high = False, True, False
    affected = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
    for path in affected:
        file = Path(path)
        suffix = file.suffix.lower()
        executable = suffix in CODE and "tests" not in file.parts
        if executable:
            code = True
        if file.name.lower() in MANIFESTS or suffix in BINARY or (executable and path not in new):
            signals.add("dependency, permission, binary or removed script")
            high = True
        if suffix not in {".txt", ".md", ".rst"} or file.name == "SKILL.md":
            docs_only = False
        before, after = old.get(path, b""), new.get(path, b"")
        if suffix == ".py" and executable:
            added_imports.update(imports(after) - imports(before))
        if not (executable or file.name == "SKILL.md" or file.name.lower() in MANIFESTS):
            continue
        if len(before) + len(after) > 512000:
            signals.add("large executable or instructions")
            high = True
            continue
        original = before.decode("utf-8", "replace").splitlines()
        edited = after.decode("utf-8", "replace").splitlines()
        for line in difflib.unified_diff(original, edited, n=0):
            if line.startswith("+") and not line.startswith("+++"):
                for key, pattern in CAPABILITIES.items():
                    if re.search(pattern, line, re.I):
                        signals.add(key)
                        high = True
                if len(evidence) < 4 and line[1:].strip():
                    evidence.append({"path": path, "added": line[1:].strip()[:150]})
    risk = "high" if high else "medium" if code or added_imports or old.keys() - new.keys() else "low"
    if docs_only and not high:
        importance, reason = "low", "documentation files only"
    elif name in profile["blocking"] and name in profile["verified_fix"]:
        importance, reason = "high", "confirmed fix for an active blocker"
    elif name in profile["affected_security"]:
        importance, reason = "high", "confirmed applicable security fix"
    elif name in profile["active"]:
        importance, reason = "medium", "active project profile"
    elif name in profile["rare"]:
        importance, reason = "low", "rarely used in this profile"
    else:
        importance, reason = "unknown", "project impact needs review"
    return dict(importance=importance, reason=reason, risk=risk, signals=sorted(signals),
                new_imports=sorted(added_imports), evidence=evidence,
                dependencies=dependency_report(name, new))


def profile(label, custom):
    result = {key: set(custom.get(key, [])) for key in ("active", "rare", "blocking")}
    if label not in PROFILES and not custom:
        raise ValueError("Unknown project profile")
    result["active"].update(PROFILES.get(label, set()))
    return result


def for_revision(profile_data, confirmations, name, sha):
    result = dict(profile_data)
    for field in ("verified_fix", "affected_security"):
        result[field] = {name} if confirmations.get(field, {}).get(name) == sha else set()
    return result
