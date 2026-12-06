import pytest

from morsebench.sanitize import screen, strip_comments_and_strings


@pytest.mark.parametrize(
    "proof",
    [
        "by sorry",
        "by\n  admit",
        "by exact h\n\naxiom cheat : False",
        "by simp\ntheorem other : True := trivial",
        "by\n  run_cmd pure ()",
        "by\n  exact h\n#eval 1",
        "by\n  exact h\n@[simp] lemma x : True := trivial",
        "by\n  set_option debug.skipKernelTC true in exact h",
        'by exact h\nmacro "#bench_check" : command => `(#check 1)',
        "",
    ],
)
def test_rejects(proof):
    assert screen(proof)


@pytest.mark.parametrize(
    "proof",
    [
        "by\n  -- this lemma is easy; no sorry needed\n  simp",
        "by\n  /- theorem, axiom and sorry inside a block comment -/\n  omega",
        "by\n  exact List.IsPrefix.trans h₁ h₂",
        "by\n  set_option maxHeartbeats 400000 in\n  simp [Finset.sum_congr]",
        "by\n  open Finset in\n  exact card_le_card h",
        "fun h => h.symm",
        "by\n  have h' : #[1, 2].size = 2 := rfl\n  simp",
        "by\n  exact h.def_eq",
    ],
)
def test_accepts(proof):
    assert screen(proof) == []


def test_strip_comments_nested_and_strings():
    s = strip_comments_and_strings('a /- x /- y -/ z -/ b "sorry" -- c\nd')
    assert "sorry" not in s and "x" not in s and "z" not in s
    assert s.split() == ["a", "b", '""', "d"]
