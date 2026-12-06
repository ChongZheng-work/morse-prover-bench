from morsebench.build import (
    allowed,
    count_leading_forall,
    file_opens,
    find_proof_start,
    split_top,
    strip_name,
    tier_of,
    unhoist,
)


def test_strip_name_with_universes():
    sig = "DiscreteMorse.foo.{u_1, u_2} {ι : Type u_1} (x : ι) :\n  x = x"
    assert strip_name(sig) == "{ι : Type u_1} (x : ι) :\n  x = x"
    assert strip_name("foo (h : p) : q") == "(h : p) : q"


def test_find_proof_start_variants():
    txt = "theorem foo (h : a = b) : b = a := by\n  exact h.symm"
    i = find_proof_start(txt, len("theorem foo"))
    assert txt[i:].strip().startswith("by")
    # brackets containing `:=` (structure instance) are skipped
    txt2 = "theorem bar : ({ x := 1 } : S).x = 1 := rfl"
    assert txt2[find_proof_start(txt2, 11) :].strip() == "rfl"
    # pattern matching definitions
    txt3 = "theorem baz : ∀ n : ℕ, P n\n  | 0 => h0\n  | n + 1 => hs n (baz n)"
    assert txt3[find_proof_start(txt3, 11) :].startswith("| 0")
    # structure instances via `where`
    txt4 = "theorem qux : IsThing x where\n  field := rfl"
    assert txt4[find_proof_start(txt4, 11) :].startswith("where")
    # comments do not confuse the search
    txt5 = "theorem c (x : ℕ) -- a := b\n  : x = x := rfl"
    assert txt5[find_proof_start(txt5, 9) :].strip() == "rfl"


def test_split_top_ignores_nested_and_assign():
    assert split_top("(a : T) {b : U} : V", ":") == ["(a : T) {b : U} ", " V"]
    parts = split_top("(a : T) {b : U} : x := y", ":")
    assert len(parts) == 2 and parts[1].strip() == "x := y"


def test_count_leading_forall():
    assert count_leading_forall("∀ {n : ℕ} {β α : Finset ι}, P n β α → Q") == 3
    assert count_leading_forall("∀ n β, f β ≤ n → P") == 2
    assert count_leading_forall("∀ x ∈ s, ∀ y ∈ t, P x y") == 1
    assert count_leading_forall("P → Q") == 0
    assert count_leading_forall("∀ (x : ℕ) (y : ℕ), ∀ z, x = y + z") == 3


def test_unhoist_moves_trailing_binders():
    body = "{ι : Type u_1} (f : ι → ℕ) (n : ℕ) (β : Finset ι) : f β ≤ n → P"
    out = unhoist(body, 2)
    assert out.startswith("{ι : Type u_1} (f : ι → ℕ) :")
    assert "∀ (n : ℕ) (β : Finset ι), f β ≤ n → P" in out
    assert unhoist(body, 0) == body
    # splitting a group
    out2 = unhoist("{n : ℕ} {β α : Finset ι} : P", 1)
    assert out2.startswith("{n : ℕ} {β : Finset ι} :")
    assert "∀ {α : Finset ι}, P" in out2


def test_file_opens_scoping():
    lines = [
        "namespace DiscreteMorse",
        "open Cancellation",
        "section A",
        "open Finset",
        "end A",
        "open Classical in",
        "theorem t : True := trivial",
    ]
    ops = file_opens(lines, 7, {"DiscreteMorse", "DiscreteMorse.Cancellation"})
    assert ops == ["DiscreteMorse.Cancellation"]  # Finset closed with the section; `in` ignored


def test_allowed_cutoff_mirror():
    imports = {"DiscreteMorse.B": ["DiscreteMorse.A"]}
    prob = {"module": "DiscreteMorse.B", "line": 50}
    assert allowed(prob, {"module": "Mathlib.Foo", "line": 1}, imports)
    assert allowed(prob, {"module": "DiscreteMorse.A", "line": 999}, imports)
    assert allowed(prob, {"module": "DiscreteMorse.B", "line": 49}, imports)
    assert not allowed(prob, {"module": "DiscreteMorse.B", "line": 50}, imports)  # the target
    assert not allowed(prob, {"module": "DiscreteMorse.C", "line": 1}, imports)


def test_tiers():
    assert [tier_of(n) for n in (1, 3, 4, 15, 16)] == ["easy", "easy", "medium", "medium", "hard"]
