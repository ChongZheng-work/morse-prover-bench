import json

from morsebench.lean import Message, RunResult, parse_messages
from morsebench.problems import Problem, render_file
from morsebench.verify import verdict_for_span

PROB = Problem(
    id="foo",
    name="DiscreteMorse.foo",
    bench_name="bench_foo",
    module="DiscreteMorse.A",
    line=10,
    statement="{ι : Type u_1} (s : Finset ι) :\n  s ⊆ s",
    universes=("u_1",),
    opens=("DiscreteMorse",),
    doc=None,
    context=(),
    proof_lines=1,
    tier="easy",
    n_lib_deps=0,
)


def _check(**kw):
    base = {
        "bench": "bench_foo",
        "target": "DiscreteMorse.foo",
        "found": True,
        "statementOk": True,
        "axioms": ["propext"],
        "badAxioms": [],
        "forbidden": [],
        "extraDecls": [],
        "ok": True,
        "error": None,
    }
    base.update(kw)
    return base


def _run(check: dict | None, extra: list[Message] = ()):
    text, spans = render_file([("foo", PROB, "bench_foo", "by\n  simp")])
    sp = spans[0]
    msgs = list(extra)
    if check is not None:
        msgs.append(Message("information", sp.end, 0, sp.end, 10, "BENCH_RESULT " + json.dumps(check)))
    return verdict_for_span(RunResult(msgs), sp), sp


def test_render_spans():
    text, spans = render_file([("foo", PROB, "bench_foo", "by\n  simp")])
    lines = text.splitlines()
    sp = spans[0]
    assert lines[sp.decl_start - 1].startswith("open DiscreteMorse in")
    assert lines[sp.proof_start - 1].endswith(":= by")
    assert lines[sp.end - 1] == "#bench_check bench_foo against DiscreteMorse.foo"
    assert "universe u_1" in text


def test_render_pattern_matching_and_where():
    _, spans = render_file([("a", PROB, "bench_a", "\n  | 0 => rfl\n  | n + 1 => rfl")])
    text, _ = render_file([("a", PROB, "bench_a", "\n  | 0 => rfl\n  | n + 1 => rfl")])
    assert ":=" not in text.split("theorem")[1].split("\n  |")[0]
    text2, _ = render_file([("b", PROB, "bench_b", "where\n  field := rfl")])
    assert "s ⊆ s where\n  field := rfl" in text2


def test_statuses():
    assert _run(_check())[0].status == "proved"
    assert _run(_check(ok=False, statementOk=False))[0].status == "statement"
    assert _run(_check(ok=False, badAxioms=["sorryAx"]))[0].status == "axioms"
    v, _ = _run(_check(ok=False, forbidden=["DiscreteMorse.foo"]))
    assert v.status == "forbidden" and "DiscreteMorse.foo" in v.feedback()
    assert _run(_check(ok=False, extraDecls=["helper"]))[0].status == "extra_decls"
    assert _run(None)[0].status == "internal"
    assert verdict_for_span(RunResult(timed_out=True), _run(None)[1]).status == "timeout"


def test_errors_are_rebased_to_proof_lines():
    _, sp = _run(None)
    err = Message("error", sp.proof_start + 1, 2, sp.proof_start + 1, 6, "simp made no progress")
    v, _ = _run(_check(ok=False, badAxioms=["sorryAx"]), [err])
    assert v.status == "error"
    assert v.messages[0].line == 2
    assert "proof line 2" in v.feedback()


def test_parse_messages():
    out = parse_messages(
        '{"severity":"error","pos":{"line":3,"column":4},"endPos":{"line":3,"column":9},"data":"boom"}\n'
        "not json\n"
        '{"severity":"information","pos":{"line":5,"column":0},"endPos":null,"data":"hi"}\n'
    )
    assert [(m.severity, m.line, m.text) for m in out] == [("error", 3, "boom"), ("information", 5, "hi")]
    assert out[1].end_line == 5
