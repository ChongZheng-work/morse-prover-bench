"""End-to-end checks against the real Lean checker (skipped without a built lean/)."""

import dataclasses

import pytest

from morsebench.agent import ToolAgent
from morsebench.models import FunctionModel, Message, ToolCall
from morsebench.problems import file_header, render_decl, render_file
from morsebench.verify import Verifier, verdict_for_span

from .conftest import LEAN, requires_lean

pytestmark = [pytest.mark.lean, requires_lean]


@pytest.fixture(scope="module")
def verifier():
    v = Verifier(str(LEAN), backend="repl", timeout=300)
    yield v
    v.close()


def _raw(verifier, problem, proof, name=None):
    """Run without the lexical screen, to exercise the Lean-side checks."""
    text, spans = render_file([(problem.id, problem, name or problem.bench_name, proof)])
    return verdict_for_span(verifier.run_raw(text), spans[0])


@pytest.mark.parametrize(
    "pid", ["eq_of_erase_eq", "IsFacet.subset", "not_hasOddTheta_of_cofaces", "cycleCorrection_iff"]
)
def test_reference_proofs_pass(bench, verifier, pid):
    p = bench.get(pid)
    assert verifier.verify(p, bench.reference[pid]).status == "proved"


def test_citing_the_target_is_forbidden(bench, verifier):
    p = bench.get("eq_of_erase_eq")
    v = verifier.verify(p, "by exact DiscreteMorse.eq_of_erase_eq hu h")
    assert v.status == "forbidden" and "DiscreteMorse.eq_of_erase_eq" in v.check["forbidden"]


def test_citing_a_later_result_is_forbidden(bench, verifier):
    # `cycle_deletion_recurrence_one` is proved from `cycle_deletion_recurrence`; the converse
    # direction (using the later corollary's proof term) must not be possible either.
    p = bench.get("not_hasOddTheta_one")
    later = bench.get("cycleCorrection_iff")
    assert not bench.allowed(p, bench.premise(later.name))
    v = _raw(verifier, p, "by\n  have := @DiscreteMorse.cycleCorrection_iff\n  exact?")
    assert v.status in ("forbidden", "error")


def test_sorry_and_native_decide_fail_on_axioms(bench, verifier):
    p = bench.get("eq_of_erase_eq")
    assert _raw(verifier, p, "by sorry").status == "axioms"
    q = bench.get("Examples.V₃_insert_isVectorField")
    v = _raw(verifier, q, "by\n  native_decide")
    assert v.status in ("axioms", "error")


def test_statement_cannot_be_weakened(bench, verifier):
    p = bench.get("eq_of_erase_eq")
    weak = dataclasses.replace(p, statement="{ι : Type u_1} : True")
    assert _raw(verifier, weak, "trivial").status == "statement"


def test_extra_declarations_are_reported(bench, verifier):
    p = bench.get("eq_of_erase_eq")
    text = file_header() + "\nuniverse u_1\n\ntheorem helper_lemma : True := trivial\n\n"
    decl = render_decl(p, bench.reference[p.id])
    text += decl + f"#bench_check {p.bench_name} against {p.name}\n"
    run = verifier.run_raw(text)
    res = [m.text for m in run.messages if m.text.startswith("BENCH_RESULT")]
    assert res and '"extraDecls":["helper_lemma"]' in res[0] and '"ok":false' in res[0]


def test_agent_end_to_end_with_scripted_policy(bench, verifier):
    p = bench.get("IsFacet.subset")

    def policy(messages, tools):
        n = sum(1 for m in messages if m.role == "assistant")
        if n == 0:
            return Message("assistant", "", [ToolCall("a", "get_declaration", {"name": "IsFacet"})])
        if n == 1:
            return Message("assistant", "", [ToolCall("b", "check_proof", {"proof": "by simp"})])
        return Message("assistant", "", [ToolCall("c", "check_proof", {"proof": "h.1"})])

    tr = ToolAgent(FunctionModel(policy), bench, verifier).run(p)
    assert tr.solved and tr.proof == "h.1" and tr.statuses[-1] == "proved"
    assert "def IsFacet" in tr.events[1]["output"]
