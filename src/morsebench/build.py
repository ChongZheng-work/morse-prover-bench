"""Build the benchmark from the raw declaration dump of the Lean library.

Input: ``benchmark/raw/decls.jsonl`` written by ``lean/scripts/Extract.lean``
and the library sources (``lean/.lake/packages/DiscreteMorse``).

Output (all under ``benchmark/``):

* ``problems.jsonl``   one record per theorem: statement, context, tier, ...
* ``premises.jsonl``   every library declaration with its source snippet,
                       used by the search / lookup tools under the cutoff;
* ``reference.jsonl``  the original proofs (never shown to a model; used to
                       check that every problem is solvable in the harness).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

LIB = "DiscreteMorse"

_NAME_RE = re.compile(r"^(?:[^\s.{]|\.(?!\{))+(?:\.\{[^}]*\})?")
_OPEN_RE = re.compile(r"^open\s+(.+?)\s*$")
_OPEN_IN_RE = re.compile(r"^open\s+(.+?)\s+in\s*$")
_OPTION_IN_RE = re.compile(r"^set_option\s+(\S+)\s+(\S+)\s+in\s*$")
_NOTATION_RE = re.compile(r'^local notation\s+"([^"]+)"\s*=>\s*(.+?)\s*$')


@dataclass
class SourceTree:
    """Access to the library sources."""

    root: Path

    def path_of(self, module: str) -> Path:
        return self.root / (module.replace(".", "/") + ".lean")

    def lines(self, module: str) -> list[str]:
        return self.path_of(module).read_text(encoding="utf-8").splitlines()


def strip_name(signature: str) -> str:
    """Drop the leading constant name (and universe list) of a signature."""
    m = _NAME_RE.match(signature)
    if not m:
        raise ValueError(f"cannot parse signature: {signature[:80]!r}")
    return signature[m.end() :].strip()


def bench_name(short: str) -> str:
    """Lean name of the solution theorem for a problem id."""
    return "bench_" + short.replace(".", "_")


_BRACKETS_OPEN = "([{⟨⦃"
_BRACKETS_CLOSE = ")]}⟩⦄"


def find_proof_start(text: str, start: int) -> int:
    """Index just after the ``:=`` that starts the proof, searching from ``start``
    and skipping brackets, comments and strings. For definitions by pattern
    matching (``theorem foo : ∀ n, P n | 0 => ... | n+1 => ...``) the index of
    the first ``|`` alternative is returned instead."""
    depth = 0
    i = start
    n = len(text)
    while i < n:
        c = text[i]
        if text.startswith("--", i):
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        if text.startswith("/-", i):
            j = text.find("-/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if c in _BRACKETS_OPEN:
            depth += 1
        elif c in _BRACKETS_CLOSE:
            depth -= 1
        elif depth == 0 and text.startswith(":=", i):
            return i + 2
        elif depth == 0 and c == "|" and text[:i].rstrip(" ").endswith("\n"):
            return i
        elif (
            depth == 0
            and text.startswith("where", i)
            and text[i - 1].isspace()
            and (i + 5 >= n or text[i + 5].isspace())
        ):
            return i
        i += 1
    raise ValueError("no ':=' found")


def split_top(text: str, sep: str) -> list[str]:
    """Split at occurrences of ``sep`` outside brackets."""
    parts, depth, cur, i = [], 0, [], 0
    while i < len(text):
        c = text[i]
        if c in _BRACKETS_OPEN:
            depth += 1
        elif c in _BRACKETS_CLOSE:
            depth -= 1
        if depth == 0 and text.startswith(sep, i) and not (sep == ":" and text.startswith(":=", i)):
            parts.append("".join(cur))
            cur = []
            i += len(sep)
            continue
        cur.append(c)
        i += 1
    parts.append("".join(cur))
    return parts


def binder_groups(text: str) -> list[str] | None:
    """Split a binder list like ``{a b : T} [C a] (h : P)`` into its groups;
    ``None`` if the text is not a sequence of bracketed groups."""
    groups, i, n = [], 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        if text[i] not in "({[⦃":
            return None
        depth, j = 0, i
        while j < n:
            if text[j] in _BRACKETS_OPEN:
                depth += 1
            elif text[j] in _BRACKETS_CLOSE:
                depth -= 1
                if depth == 0:
                    break
            j += 1
        groups.append(text[i : j + 1])
        i = j + 1
    return groups


def group_names(group: str) -> tuple[str, str, list[str], str | None]:
    """``(a b : T)`` -> ("(", ")", ["a", "b"], "T"); ``[C a]`` -> ("[", "]", [], "C a")."""
    o, c, inner = group[0], group[-1], group[1:-1]
    if o == "[":
        parts = split_top(inner, ":")
        if len(parts) > 1:
            return o, c, parts[0].split(), ":".join(parts[1:]).strip()
        return o, c, [], inner.strip()
    parts = split_top(inner, ":")
    if len(parts) == 1:
        return o, c, inner.split(), None
    return o, c, parts[0].split(), ":".join(parts[1:]).strip()


def count_leading_forall(type_text: str) -> int:
    """Number of named binders in the leading ``∀`` prefix of a source type,
    stopping at the first anonymous hypothesis (as ``ppSignature`` does when it
    hoists binders before the colon)."""
    t = " ".join(type_text.split())
    count = 0
    while t.startswith("∀"):
        parts = split_top(t[1:], ",")
        if len(parts) < 2:
            break
        binders = parts[0].strip()
        rest = ",".join(parts[1:]).strip()
        groups = binder_groups(binders)
        if groups is not None:
            for g in groups:
                o, _, names, _ = group_names(g)
                count += max(len(names), 1 if o == "[" else 0)
            t = rest
            continue
        # unbracketed: `x y : T`, `x y`, or a binder predicate `x ∈ s`
        m = re.match(r"^([^:∈∉⊆⊂<≤>≥≠]+?)\s*(:|∈|∉|⊆|⊂|<|≤|>|≥|≠|$)", binders)
        if not m:
            break
        count += len(m.group(1).split())
        if m.group(2) not in (":", ""):
            break  # binder predicate: an anonymous hypothesis follows
        t = rest
    return count


def unhoist(body: str, m: int) -> str:
    """Move the last ``m`` binders of a printed signature ``binders : type``
    back behind the colon as a ``∀``."""
    if m <= 0:
        return body
    parts = split_top(body, " : ")
    if len(parts) < 2:
        parts = split_top(body, ":\n")
    groups = binder_groups(parts[0])
    if groups is None:
        return body
    typ = " : ".join(parts[1:]) if len(parts) > 1 else ""
    flat = []
    for g in groups:
        o, c, names, ty = group_names(g)
        if not names:
            flat.append((o, c, None, ty))
        for nm in names:
            flat.append((o, c, nm, ty))
    if m > len(flat):
        return body
    keep, move = flat[: len(flat) - m], flat[len(flat) - m :]

    def regroup(items: list) -> str:
        out: list[list] = []
        for o, c, nm, ty in items:
            if out and nm is not None and out[-1][2] and out[-1][0] == o and out[-1][3] == ty:
                out[-1][2].append(nm)
            else:
                out.append([o, c, [nm] if nm is not None else [], ty])
        txt = []
        for o, c, names, ty in out:
            if names and ty is not None:
                txt.append(f"{o}{' '.join(names)} : {ty}{c}")
            elif names:
                txt.append(f"{o}{' '.join(names)}{c}")
            else:
                txt.append(f"{o}{ty}{c}")
        return " ".join(txt)

    typ = " ".join(typ.split())
    return f"{regroup(keep)} :\n  ∀ {regroup(move)}, {typ}"


def rename_self(proof: str, full: str, new: str) -> str:
    """Replace recursive references to the theorem itself by the new name."""
    parts = full.split(".")
    for k in range(1, len(parts)):
        suffix = ".".join(parts[k:])
        proof = re.sub(r"(?<![\w.'])" + re.escape(suffix) + r"(?![\w'])", new, proof)
    return proof


def module_imports(src: SourceTree, modules: list[str]) -> dict[str, set[str]]:
    """Transitive library imports of every library module, read from sources."""
    direct: dict[str, set[str]] = {}
    pat = re.compile(r"^(?:public\s+)?(?:meta\s+)?import\s+(?:all\s+)?(\S+)")
    for m in modules:
        deps = set()
        for line in src.lines(m):
            mm = pat.match(line)
            if mm and mm.group(1).startswith(LIB):
                deps.add(mm.group(1))
        direct[m] = deps
    closure: dict[str, set[str]] = {}

    def visit(m: str) -> set[str]:
        if m not in closure:
            closure[m] = set()
            acc: set[str] = set()
            for d in direct.get(m, set()):
                acc |= {d} | visit(d)
            closure[m] = acc
        return closure[m]

    for m in modules:
        visit(m)
    return closure


def _qualify_opens(names: list[str], namespaces: set[str], current_ns: list[str]) -> list[str]:
    """Resolve the arguments of an ``open`` inside the given namespace stack."""
    out = []
    for nm in names:
        if nm in ("scoped",):
            continue
        cands = [".".join(current_ns[:k] + [nm]) for k in range(len(current_ns), 0, -1)]
        hit = next((c for c in cands if c in namespaces), None)
        out.append(hit or nm)
    return out


def file_opens(lines: list[str], upto: int, namespaces: set[str]) -> list[str]:
    """Namespaces opened by top-level ``open`` commands before line ``upto``
    (1-based), resolved against the namespace stack at that point. Scoping of
    ``section``/``namespace`` blocks is respected."""
    stack: list[tuple[str, list[str]]] = []  # (kind/name, opens)
    ns: list[str] = []
    opens: list[str] = []
    in_comment = False
    for raw in lines[: upto - 1]:
        line = raw.rstrip()
        if in_comment:
            if "-/" in line:
                in_comment = False
            continue
        if line.startswith("/-") and "-/" not in line:
            in_comment = True
            continue
        if m := re.match(r"^namespace\s+(\S+)", line):
            parts = m.group(1).split(".")
            stack.append(("ns:" + m.group(1), list(opens)))
            ns = ns + parts
            continue
        if re.match(r"^(noncomputable\s+)?section\b", line):
            stack.append(("sec", list(opens)))
            continue
        if m := re.match(r"^end(\s+(\S+))?\s*$", line):
            if stack:
                kind, saved = stack.pop()
                opens = saved
                if kind.startswith("ns:"):
                    ns = ns[: len(ns) - len(kind[3:].split("."))]
            continue
        if _OPEN_IN_RE.match(line):
            continue
        if m := _OPEN_RE.match(line):
            opens += _qualify_opens(m.group(1).split(), namespaces, ns)
    return opens


def local_notations(lines: list[str], upto: int) -> list[tuple[str, str]]:
    """``local notation "tok" => body`` declared before line ``upto`` (no scoping)."""
    out = []
    for raw in lines[: upto - 1]:
        if m := _NOTATION_RE.match(raw.strip()):
            out.append((m.group(1), m.group(2)))
    return out


def decl_namespaces(full: str) -> list[str]:
    """Enclosing namespaces of a declaration name, outermost first."""
    parts = full.split(".")
    return [".".join(parts[:k]) for k in range(1, len(parts))]


def tier_of(proof_lines: int) -> str:
    if proof_lines <= 3:
        return "easy"
    if proof_lines <= 15:
        return "medium"
    return "hard"


def build(raw_path: Path, src_root: Path, out_dir: Path) -> dict:
    src = SourceTree(src_root)
    recs = [json.loads(line) for line in raw_path.read_text().splitlines() if line.strip()]
    by_name = {r["name"]: r for r in recs}
    namespaces = {p for r in recs for p in decl_namespaces(r["name"])} | {LIB}
    modules = sorted({r["module"] for r in recs})
    imports = module_imports(src, modules)
    cache: dict[str, list[str]] = {}

    def lines_of(m: str) -> list[str]:
        if m not in cache:
            cache[m] = src.lines(m)
        return cache[m]

    premises, problems, refs = [], [], []
    for r in recs:
        lines = lines_of(r["module"])
        snippet = "\n".join(lines[r["line"] - 1 : r["endLine"]])
        sel = lines[r["selLine"] - 1][r["selCol"] : r["selEndCol"]]
        own = r["name"].endswith(sel) and not r["isPrivate"]
        short = r["name"][len(LIB) + 1 :] if r["name"].startswith(LIB + ".") else r["name"]
        premises.append(
            {
                "name": r["name"],
                "short": short,
                "kind": r["kind"],
                "module": r["module"],
                "line": r["line"],
                "signature": r["signature"],
                "doc": r["doc"],
                "source": snippet if own else None,
                "is_simp": r["isSimp"],
            }
        )
        if r["kind"] != "theorem" or not own or r.get("isProjection"):
            continue
        # proof text: everything after the top-level ':=' following the name
        decl_start = sum(len(x) + 1 for x in lines[: r["selLine"] - 1]) + r["selEndCol"]
        file_text = "\n".join(lines)
        decl_end = sum(len(x) + 1 for x in lines[: r["endLine"]])
        p0 = find_proof_start(file_text, decl_start)
        equations = file_text[p0] == "|"
        structural = file_text.startswith("where", p0)
        sig_src = file_text[decl_start : p0 - (0 if equations or structural else 2)]
        colon = split_top(sig_src, ":")
        m_src = count_leading_forall(":".join(colon[1:])) if len(colon) > 1 else 0
        proof = file_text[p0:decl_end].strip("\n").rstrip()
        proof = proof if equations else proof.lstrip(" ")
        if equations:
            proof = "\n" + proof
            proof = rename_self(proof, r["name"], bench_name(short))
            last = re.escape(r["name"].split(".")[-1])
            bn = bench_name(short)
            proof = re.sub(r"(?<![\w.'])([\w']+)\." + last + r"(?![\w'])", rf"({bn} \1)", proof)
        for tok, body in local_notations(lines, r["line"]):
            proof = re.sub(r"(?<![\w.'])" + re.escape(tok) + r"(?![\w'])", lambda _m, b=body: f"({b})", proof)
        proof_lines = len([x for x in proof.splitlines() if x.strip()])
        # context of the original declaration
        opens_in: list[str] = []
        options: list[list[str]] = []
        k = r["line"] - 2
        while k >= 0:
            ln = lines[k].rstrip()
            if m := _OPEN_IN_RE.match(ln):
                opens_in = m.group(1).split() + opens_in
            elif m := _OPTION_IN_RE.match(ln):
                options.insert(0, [m.group(1), m.group(2)])
            else:
                break
            k -= 1
        opens = [LIB] + file_opens(lines, r["line"], namespaces)
        opens += [ns for ns in decl_namespaces(r["name"]) if ns != LIB and ns in namespaces]
        opens += _qualify_opens(opens_in, namespaces, r["name"].split(".")[:-1])
        seen: set[str] = set()
        opens = [o for o in opens if not (o in seen or seen.add(o))]
        context = [
            c
            for c in r["typeConsts"]
            if c in by_name and by_name[c]["kind"] in ("def", "structure", "inductive")
        ]
        problems.append(
            {
                "id": short,
                "name": r["name"],
                "bench_name": bench_name(short),
                "module": r["module"],
                "line": r["line"],
                "statement": None,
                "statement_candidates": _dedupe(
                    [
                        unhoist(strip_name(r[k]), m_src)
                        for k in ("signature", "signatureAnalyze", "signatureExplicit")
                    ]
                ),
                "universes": r["levelParams"],
                "opens": opens,
                "options": options,
                "doc": r["doc"],
                "context": context,
                "proof_lines": proof_lines,
                "tier": tier_of(proof_lines),
                "n_lib_deps": len([c for c in r["valueConsts"] if not c.startswith("_private")]),
            }
        )
        refs.append({"id": short, "proof": proof})

    # forbidden simp lemmas are erased in the problem preamble
    simp = [p for p in premises if p["is_simp"]]
    for pr in problems:
        pr["erase_simp"] = [s["name"] for s in simp if not allowed(pr, s, imports)]
    ids = [p["bench_name"] for p in problems]
    assert len(ids) == len(set(ids)), "bench names collide"

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(out_dir / "problems.jsonl", problems)
    _write_jsonl(out_dir / "premises.jsonl", premises)
    _write_jsonl(out_dir / "reference.jsonl", refs)
    (out_dir / "imports.json").write_text(
        json.dumps({m: sorted(v) for m, v in sorted(imports.items())}, indent=1) + "\n"
    )
    return {"problems": len(problems), "premises": len(premises)}


def _dedupe(xs: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in xs if not (x in seen or seen.add(x))]


def allowed(problem: dict, premise: dict, imports: dict[str, set[str]] | dict[str, list[str]]) -> bool:
    """Python mirror of ``MorseBench.Cutoff.allows`` (the Lean checker is the
    ground truth; this is used to filter what the tools show)."""
    m = premise["module"]
    if not m.startswith(LIB):
        return True
    if m in set(imports.get(problem["module"], ())):
        return True
    if m != problem["module"]:
        return False
    return premise["line"] < problem["line"]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
