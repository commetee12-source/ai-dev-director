"""Tell an environment problem from a code problem in a failed test run.

When the tests fail because the Python running them lacks a package the project itself declares (requirements*.txt,
pyproject.toml), the Builder cannot fix it: it writes files, it does not install packages. Real mission
MSN-261110154306 spent three automatic repairs on "No module named 'pandas'" with pandas in requirements.txt.
A missing name the project does not declare (a typo, an unplanned import) stays a code problem the repair can fix."""
import re
import tomllib
from pathlib import Path
from typing import List, Set

_MISSING = re.compile(r"No module named '([A-Za-z0-9_.]+)'")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# Import name -> distribution names, where they differ.
_ALIASES = {"yaml": {"pyyaml"}, "sklearn": {"scikit-learn"}, "pil": {"pillow"}, "bs4": {"beautifulsoup4"},
            "cv2": {"opencv-python", "opencv-python-headless", "opencv-contrib-python"},
            "dateutil": {"python-dateutil"}, "dotenv": {"python-dotenv"}, "docx": {"python-docx"},
            "pptx": {"python-pptx"}, "jwt": {"pyjwt"}, "win32api": {"pywin32"}, "google": {"protobuf"}}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared(root: Path) -> Set[str]:
    names = set()
    for req in sorted(root.glob("requirements*.txt")):
        try:
            lines = req.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.split("#", 1)[0].strip()
            if line and not line.startswith("-") and (m := _NAME.match(line)):
                names.add(_norm(m.group()))
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    project = data.get("project") or {}
    specs = list(project.get("dependencies") or [])
    for group in (project.get("optional-dependencies") or {}).values():
        specs += list(group or [])
    for spec in specs:
        if isinstance(spec, str) and (m := _NAME.match(spec.strip())):
            names.add(_norm(m.group()))
    names |= {_norm(k) for k in ((data.get("tool") or {}).get("poetry") or {}).get("dependencies") or {} if k != "python"}
    return names


def missing_declared_packages(test_output: str, worktree: str) -> List[str]:
    """Import names from "No module named 'x'" in `test_output` that the project at `worktree` declares."""
    missing = {m.split(".", 1)[0] for m in _MISSING.findall(test_output or "")}
    if not missing:
        return []
    declared = _declared(Path(worktree))
    return sorted(name for name in missing
                  if _norm(name) in declared or _ALIASES.get(name.lower(), set()) & declared)
