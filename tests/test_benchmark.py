"""Consistency of the committed benchmark files."""

from collections import Counter

from morsebench.report import markdown, summarize
from morsebench.search import PremiseIndex, tokenize


def test_problem_set(bench):
    ids = [p.id for p in bench.problems]
    assert len(ids) == len(set(ids)) >= 300
    assert len({p.bench_name for p in bench.problems}) == len(ids)
    assert all(p.statement and p.reference_verified for p in bench.problems)
    assert set(bench.reference) == set(ids)
    tiers = Counter(p.tier for p in bench.problems)
    assert set(tiers) == {"easy", "medium", "hard"}


def test_cutoff_hides_target_and_shows_context(bench):
    for p in bench.problems:
        target = bench.premise(p.name)
        assert target is not None and not bench.allowed(p, target)
        for c in p.context:
            prem = bench.premise(c)
            assert prem is None or bench.allowed(p, prem), (p.id, c)


def test_splits(bench):
    mini = bench.split("mini")
    assert len(mini) == 30 and Counter(p.tier for p in mini) == {"easy": 10, "medium": 10, "hard": 10}
    assert [p.id for p in mini] == [p.id for p in bench.split("mini")]  # deterministic
    assert all(p.module.endswith("OddTheta") for p in bench.split("module:OddTheta"))


def test_tokenize_and_search(bench):
    assert tokenize("IsFacet.card_eq_succ") == ["facet", "card", "eq", "succ"]  # "is" is a stop word
    idx = PremiseIndex(bench.premises)
    hits = idx.search("facet subset", k=3)
    assert hits and "Facet" in hits[0][0].short


def test_report(tmp_path):
    rows = [
        {
            "problem_id": "a",
            "model": "m",
            "mode": "agent",
            "solved": True,
            "checks": 2,
            "tier": "easy",
            "statuses": ["error", "proved"],
            "input_tokens": 1000,
            "output_tokens": 100,
        },
        {
            "problem_id": "b",
            "model": "m",
            "mode": "agent",
            "solved": False,
            "checks": 5,
            "tier": "hard",
            "statuses": ["error"] * 5,
            "input_tokens": 3000,
            "output_tokens": 300,
        },
    ]
    s = summarize(rows)
    assert s["solved"] == 1 and s["tiers"]["easy"] == (1, 1) and s["tiers"]["hard"] == (0, 1)
    assert s["avg_checks_solved"] == 2
    f = tmp_path / "r.jsonl"
    import json

    f.write_text("\n".join(json.dumps(r) for r in rows))
    md = markdown([str(f)])
    assert "**1/2** (50.0%)" in md and "1/1" in md
