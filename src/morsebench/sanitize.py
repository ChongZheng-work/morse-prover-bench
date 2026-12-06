"""Lexical screening of candidate proofs.

The Lean-side checker (``#bench_check``) is what decides correctness. This
screen is defence in depth: a submission is a proof *term or tactic block*, so
it has no business containing commands that could add declarations, redefine
syntax (and with it the checker command), run arbitrary code at elaboration
time, or switch off the kernel. Comments and string literals are removed
before scanning, so prose like ``-- the lemma above`` is harmless.
"""

from __future__ import annotations

import re

# Commands and modifiers that never belong inside a proof.
FORBIDDEN_WORDS = (
    "sorry",
    "admit",
    "axiom",
    "axioms",
    "theorem",
    "lemma",
    "def",
    "abbrev",
    "instance",
    "example",
    "opaque",
    "structure",
    "inductive",
    "class",
    "namespace",
    "section",
    "end",
    "mutual",
    "variable",
    "universe",
    "attribute",
    "deriving",
    "macro",
    "macro_rules",
    "syntax",
    "notation",
    "infix",
    "infixl",
    "infixr",
    "prefix",
    "postfix",
    "elab",
    "elab_rules",
    "declare_syntax_cat",
    "run_cmd",
    "run_elab",
    "run_meta",
    "initialize",
    "builtin_initialize",
    "implemented_by",
    "extern",
    "unsafe",
    "partial",
    "private",
    "protected",
    "noncomputable",
    "import",
    "skipKernelTC",
)

_WORD_RE = re.compile(r"(?<![\w.'!?])(" + "|".join(map(re.escape, FORBIDDEN_WORDS)) + r")(?![\w'!?])")
_HASH_CMD_RE = re.compile(r"(?<![\w.])#[A-Za-z_]")
_ATTR_RE = re.compile(r"@\[")
_DEBUG_RE = re.compile(r"\bset_option\s+debug\.")


def strip_comments_and_strings(text: str) -> str:
    out = []
    i, n = 0, len(text)
    depth = 0
    while i < n:
        if depth == 0 and text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/-", i):
            depth += 1
            i += 2
            continue
        if depth > 0:
            if text.startswith("-/", i):
                depth -= 1
                i += 2
            else:
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            continue
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append('""')
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def screen(proof: str) -> list[str]:
    """Return the reasons a proof is rejected (empty list if it passes)."""
    body = strip_comments_and_strings(proof)
    reasons = []
    for m in _WORD_RE.finditer(body):
        reasons.append(f"forbidden keyword `{m.group(1)}`")
    if _HASH_CMD_RE.search(body):
        reasons.append("commands starting with `#` are not allowed in a proof")
    if _ATTR_RE.search(body):
        reasons.append("attribute syntax `@[...]` is not allowed in a proof")
    if _DEBUG_RE.search(body):
        reasons.append("`set_option debug.*` is not allowed")
    if not body.strip():
        reasons.append("empty proof")
    # dedupe, keep order
    seen: set[str] = set()
    return [r for r in reasons if not (r in seen or seen.add(r))]
