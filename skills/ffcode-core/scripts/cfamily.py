"""C, C++ and Arduino sources, without a compiler: definitions, local #include edges and the findings that need no AST.
Used by map/find, lint (FUNC PARAM GUARD USINGNS UNSAFE) and the architecture inference. A heuristic on masked text: code behind
#if branches that unbalance the braces, and macro-generated definitions, are skipped rather than guessed."""
from __future__ import annotations

import os
import re
from pathlib import Path

from common import lang_of, tracked_files
from flowparse import mask

LANGS = ("c", "cpp")
HEADERS = (".h", ".hh", ".hpp", ".hxx")
NOT_NAMES = {"if", "for", "while", "switch", "catch", "return", "sizeof", "do", "else", "defined", "decltype", "static_assert", "alignof"}
INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*(?:"([^"\n]+)"|<([^>\n]+/[^>\n]+)>)', re.M)
PREPROC = re.compile(r"^[ \t]*#(?:[^\n]*\\\n)*[^\n]*", re.M)
ATTR = re.compile(r"\[\[[^\]]*\]\]|__attribute__\s*\(\((?:[^()]|\([^()]*\))*\)\)|\balignas\s*\([^()]*\)")
ACCESS = re.compile(r"\b(?:public|private|protected|signals|slots)(?:\s+slots)?\s*:(?!:)")
NAME = re.compile(r"((?:[A-Za-z_]\w*(?:<[^<>()]*>)?\s*::\s*)*(?:operator\s*(?:\(\)|[^\s(]+|\s[\w:]+)|~?[A-Za-z_]\w*))\s*$")
TAIL = re.compile(r"\s*(?:(?:const|noexcept(?:\s*\([^)]*\))?|override|final|volatile|&&|&|throw\s*\([^)]*\))\s*)*(?:->\s*[^;{}=]+?)?\s*(?::(?!:).*)?", re.S)
TYPE = re.compile(r"\b(class|struct|union|namespace|enum(?:\s+(?:class|struct))?)\s+([A-Za-z_]\w*)[^;(){}=<>]*\{")
TYPEDEF = re.compile(r"\btypedef\s+(struct|enum|union)\b[^;{()]*\{")
DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Z]\w*)(?:\([^)\n]*\))?[ \t]+(?![ \t]|//|/\*)\S", re.M)
UNSAFE = re.compile(r"(?<![\w.>])(gets|strcpy|strcat|sprintf|vsprintf)\s*\(")
USING = re.compile(r"^[ \t]*using[ \t]+namespace\b", re.M)
_files: dict = {}


def is_c(path) -> bool:
    return lang_of(path) in LANGS


def _blank(s: str) -> str:
    return re.sub(r"[^\n]", " ", s)


def code_of(text: str) -> str:
    """Comments, string contents, preprocessor lines, attributes and access labels blanked; same offsets and line breaks."""
    code = mask(text, "c")[1]
    for rx in (PREPROC, ATTR, ACCESS):
        code = rx.sub(lambda m: _blank(m.group()), code)
    return code


def _pairs(code: str) -> dict:
    stack, out = [], {}
    for m in re.finditer(r"[{}]", code):
        if m.group() == "{": stack.append(m.start())
        elif stack: out[stack.pop()] = m.start()
    return out


def _closing(s: str, start: int) -> int:
    depth = 0
    for i in range(start, len(s)):
        depth += {"(": 1, ")": -1}.get(s[i], 0)
        if depth == 0: return i
    return -1


def _split_params(s: str) -> list[str]:
    parts, depth, cur = [], 0, ""
    for ch in s:
        depth += 1 if ch in "(<{[" else -1 if ch in ")>}]" else 0
        if ch == "," and depth <= 0: parts.append(cur); cur = ""
        else: cur += ch
    return [p for p in parts + [cur] if p.strip() not in ("", "void")]


def _signature(head: str):
    """(offset of the name, name, number of parameters) if the text before a '{' opens a function body, else None."""
    head = re.sub(r"\btemplate\s*<(?:[^<>]|<(?:[^<>]|<[^<>]*>)*>)*>", lambda m: _blank(m.group()), head)
    op = re.search(r"\boperator\s*\(\)", head)
    start = head.find("(", op.end() if op else 0)
    if start < 0: return None
    before = head[:start]
    m = NAME.search(before)
    if not m or ("=" in before[:m.start()]) or m.group(1) in NOT_NAMES: return None
    end = _closing(head, start)
    if end < 0 or not TAIL.fullmatch(head[end + 1:]): return None
    name = re.sub(r"\s*::\s*", "::", m.group(1))
    return m.start(1), name, len(_split_params(head[start + 1:end]))


def functions(code: str) -> list[dict]:
    """[{line, name, params, length, start, end}] for every function body found in masked code."""
    pairs, out, boundary, skip_to = _pairs(code), [], 0, -1
    for m in re.finditer(r"[{};]", code):
        pos, ch = m.start(), m.group()
        if pos <= skip_to: continue
        if ch != "{": boundary = pos + 1; continue
        head = code[boundary:pos]
        if re.search(r"\)\s*(?:noexcept\s*)?:(?!:)", head) and re.search(r"[\w>]\s*$", head):
            skip_to = pairs.get(pos, pos); continue                       # a brace initialiser in a constructor's list
        sig = _signature(head)
        if sig and pos in pairs:
            at = boundary + len(head) - len(head.lstrip())
            line = code.count("\n", 0, at) + 1
            out.append({"line": line, "name": sig[1], "params": sig[2], "start": pos, "end": pairs[pos],
                        "length": code.count("\n", 0, pairs[pos]) + 2 - line})
        boundary = pos + 1
    return out


def symbols(text: str) -> list[tuple]:
    """[(line, kind, name)]: functions, types, namespaces and macros with a value, in file order."""
    code, nocomment = code_of(text), mask(text, "c")[0]
    plain = re.sub(r"\btemplate\s*<[^;{}()]*?>(?=\s*(?:class|struct|union|\w))", lambda m: _blank(m.group()), code)
    line = lambda s, pos: s.count("\n", 0, pos) + 1
    out = [(f["line"], "function", f["name"]) for f in functions(code)]
    out += [(line(plain, m.start()), m.group(1).split()[0], m.group(2)) for m in TYPE.finditer(plain)]
    pairs = _pairs(code)
    for m in TYPEDEF.finditer(code):
        tail = re.match(r"\s*(\w+)\s*;", code[pairs.get(m.end() - 1, len(code) - 1) + 1:])
        if tail: out.append((line(code, m.start()), m.group(1), tail.group(1)))
    out += [(line(nocomment, m.start()), "define", m.group(1)) for m in DEFINE.finditer(nocomment)]
    return sorted(set(out))


def project_files(root: Path) -> list[str]:
    if str(root) not in _files: _files[str(root)] = [str(f) for f in tracked_files(root) if is_c(f)]
    return _files[str(root)]


def includes(root: Path, file: str, text: str) -> list[tuple]:
    """[(offset, project path without extension)] of the #include lines that point at a file of this repo; system and library
    headers resolve to nothing. Looked up next to the including file first, then as a unique path suffix (include directories)."""
    files = project_files(root); known = set(files); out = []
    for m in INCLUDE.finditer(mask(text, "c")[0]):
        inc = m.group(1) or m.group(2)
        near = os.path.normpath(os.path.join(os.path.dirname(file), inc))
        hits = [near] if near in known else [f for f in files if f == inc or f.endswith("/" + inc)]
        if len(hits) == 1: out.append((m.start(), os.path.splitext(hits[0])[0]))
    return out


def _guarded(nocomment: str) -> bool:
    if re.search(r"^[ \t]*#[ \t]*pragma[ \t]+once\b", nocomment, re.M): return True
    m = re.search(r"^[ \t]*#[ \t]*(?:ifndef[ \t]+|if[ \t]+!defined[ \t]*\(?[ \t]*)(\w+)", nocomment, re.M)
    return bool(m and re.search(rf"^[ \t]*#[ \t]*define[ \t]+{m.group(1)}\b", nocomment, re.M))


def findings(path, text: str, lim: dict) -> list[tuple]:
    """[(line, rule, message)] for FUNC, PARAM, UNSAFE, CODE (#if 0) and, in headers, GUARD and USINGNS."""
    code, nocomment, out = code_of(text), mask(text, "c")[0], []
    line = lambda pos: text.count("\n", 0, pos) + 1
    funcs = functions(code)
    for f in funcs:
        if f["length"] > lim["max_function_lines"]: out.append((f["line"], "FUNC", f"{f['name']}: {f['length']} lines"))
        if f["params"] > lim["max_params"]: out.append((f["line"], "PARAM", f"{f['name']}: {f['params']} parameters"))
    out += [(line(m.start()), "UNSAFE", f"{m.group(1)}: no bound on the destination; use a sized variant (snprintf, strlcpy)")
            for m in UNSAFE.finditer(code)]
    out += [(line(m.start()), "CODE", "#if 0 block") for m in re.finditer(r"^[ \t]*#[ \t]*if[ \t]+0\b", nocomment, re.M)]
    if Path(path).suffix.lower() in HEADERS:
        if code.strip() and not _guarded(nocomment): out.append((1, "GUARD", "no include guard or #pragma once"))
        out += [(line(m.start()), "USINGNS", "using namespace in a header leaks into every includer")
                for m in USING.finditer(code) if not any(f["start"] < m.start() < f["end"] for f in funcs)]
    return out
