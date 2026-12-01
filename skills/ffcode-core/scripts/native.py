"""Stack and command detection for C/C++ projects (`ff init`): Arduino sketches, PlatformIO, ESP-IDF, CMake, clang-format.
Only commands the project itself declares enough about are proposed; a missing board is a hint, never a guess."""
from __future__ import annotations

import re
import shlex
from pathlib import Path

import cfamily

FORMAT = ("git ls-files -z -- '*.c' '*.h' '*.cc' '*.hh' '*.cpp' '*.hpp' '*.cxx' '*.hxx' | "
          "xargs -0 clang-format --dry-run --Werror")


def sketches(files: list) -> list[str]:
    """Directories holding <dir>/<dir>.ino, the primary file the Arduino sketch specification requires."""
    return sorted(str(Path(f).parent) for f in files if f.endswith(".ino") and Path(f).stem == Path(f).parent.name)


def _has_board(root: Path, d: str) -> bool:
    f = root / d / "sketch.yaml"
    return f.is_file() and bool(re.search(r"^default_(?:fqbn|profile)\s*:", f.read_text(errors="replace"), re.M))


def _top(files: list, name: str) -> list[str]:
    """Directories of the outermost files called `name`."""
    dirs = sorted((str(Path(f).parent) for f in files if Path(f).name == name), key=lambda d: (d.count("/"), d))
    out: list[str] = []
    for d in dirs:
        if not any(o == "." or d.startswith(o + "/") for o in out): out.append(d)
    return out


def _under(d: str, roots: list) -> bool:
    return any(r == "." or d == r or d.startswith(r + "/") for r in roots)


def _cmake(root: Path, d: str) -> dict:
    text = (root / d / "CMakeLists.txt").read_text(errors="replace")
    q = shlex.quote(d)
    if re.search(r"tools/cmake/project\.cmake|idf_component_register", text):
        return {"build": f"idf.py -C {q} build"}
    out = shlex.quote("build" if d == "." else f"{d}/build")
    cmds = {"build": f"cmake -S {q} -B {out} && cmake --build {out}"}
    if re.search(r"^\s*(?:enable_testing\s*\(|include\s*\(\s*CTest)", text, re.M | re.I):
        cmds["test"] = f"ctest --test-dir {out} --output-on-failure"
    return cmds


def detect(root: Path, files: list) -> tuple[list[str], dict]:
    code = [f for f in files if cfamily.is_c(f)]
    if not code: return [], {}
    langs = ["c"] if all(Path(f).suffix in (".c", ".h") for f in code) else ["cpp"]
    found: list[dict] = []
    ino = sketches(files)
    if ino: langs.append("arduino")
    pio = _top(files, "platformio.ini")
    for d in pio:
        q = shlex.quote(d)
        cmds = {"build": f"pio run -d {q}", "lint": f"pio check -d {q} --fail-on-defect=medium --fail-on-defect=high"}
        if any(f.startswith("test/" if d == "." else f"{d}/test/") for f in files): cmds["test"] = f"pio test -d {q}"
        found.append(cmds)
    found += [{"build": f"arduino-cli compile --warnings all {shlex.quote(d)}"} for d in ino if _has_board(root, d) and not _under(d, pio)]
    found += [_cmake(root, d) for d in _top(files, "CMakeLists.txt") if not _under(d, pio)]
    if (root / ".clang-format").is_file(): found.append({"format_check": FORMAT})
    if pio and "embedded" not in langs: langs.append("embedded")
    merged: dict = {}
    for cmds in found:
        for k, v in cmds.items(): merged[k] = f"{merged[k]} && {v}" if k in merged else v
    return langs, merged


def hints(root: Path, files: list) -> list[str]:
    """What only the developer can complete."""
    covered = _top(files, "platformio.ini")
    bare = [d for d in sketches(files) if not _has_board(root, d) and not _under(d, covered)]
    if not bare: return []
    return [f"Arduino sketch(es) without a declared board: {', '.join(bare[:6])}. Add default_fqbn (or a build profile that "
            "pins core and libraries) to sketch.yaml, or set [commands] build = \"arduino-cli compile --warnings all --fqbn ... DIR\""]
