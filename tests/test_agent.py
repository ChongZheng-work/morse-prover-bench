from morsebench.agent import Budget, ToolAgent, WholeProofProver
from morsebench.models import FunctionModel, Message, ModelError, ScriptedModel
from morsebench.prompts import extract_proof, problem_prompt


def _pid(bench):
    return bench.get("not_hasOddTheta_of_cofaces")


def test_agent_solves_after_feedback(bench, fake_verifier):
    ver = fake_verifier({"by\n  omega"})
    model = ScriptedModel(
        [
            {
                "content": "search first",
                "tool_calls": [{"name": "search_library", "arguments": {"query": "odd theta arm"}}],
            },
            {"tool_calls": [{"name": "check_proof", "arguments": {"proof": "by simp"}}]},
            {"tool_calls": [{"name": "check_proof", "arguments": {"proof": "by\n  omega"}}]},
            "should not be reached",
        ]
    )
    tr = ToolAgent(model, bench, ver).run(_pid(bench))
    assert tr.solved and tr.proof == "by\n  omega"
    assert tr.turns == 3 and tr.checks == 2 and tr.statuses == ["error", "proved"]
    assert tr.stop == "proved"
    # the model saw the search results and the Lean error
    last = model.seen[-1]
    tool_msgs = [m for m in last if m.role == "tool"]
    assert "IsArm" in tool_msgs[0].content or "HasOddTheta" in tool_msgs[0].content
    assert "unsolved goals" in tool_msgs[1].content


def test_search_respects_cutoff(bench, fake_verifier):
    from morsebench.search import PremiseIndex
    from morsebench.tools import ToolBox

    p = bench.get("not_hasOddTheta_of_cofaces")
    box = ToolBox(bench, p, fake_verifier(), PremiseIndex(bench.premises))
    out = box.search_library("not_hasOddTheta_of_facets cofaces condition B", 20)
    assert "not_hasOddTheta_of_cofaces:" not in out  # the target itself is hidden
    assert "not_hasOddTheta_of_facets:" not in out  # declared later
    hidden = box.get_declaration("not_hasOddTheta_of_facets")
    assert "not available" in hidden
    assert "def HasOddTheta" in box.get_declaration("HasOddTheta")
    assert "Nat.succ_le" in box.get_declaration("Nat.succ_le")  # goes to Lean
    assert box.get_declaration("x; #eval 1") == "invalid name"


def test_agent_auto_checks_code_block_answers(bench, fake_verifier):
    ver = fake_verifier({"by\n  decide"})
    model = ScriptedModel(["Here is the proof:\n```lean\nby\n  decide\n```"])
    tr = ToolAgent(model, bench, ver).run(_pid(bench))
    assert tr.solved and tr.checks == 1 and tr.turns == 1


def test_agent_budget_and_errors(bench, fake_verifier):
    loop = [
        {"tool_calls": [{"name": "check_proof", "arguments": {"proof": f"by simp [{i}]"}}]} for i in range(10)
    ]
    tr = ToolAgent(ScriptedModel(loop), bench, fake_verifier(), Budget(max_turns=3)).run(_pid(bench))
    assert not tr.solved and tr.stop == "max_turns" and tr.turns == 3
    tr = ToolAgent(ScriptedModel(loop), bench, fake_verifier(), Budget(max_checks=2)).run(_pid(bench))
    assert tr.stop == "max_checks" and tr.checks == 2

    def boom(messages, tools):
        raise ModelError("HTTP 401")

    tr = ToolAgent(FunctionModel(boom), bench, fake_verifier()).run(_pid(bench))
    assert tr.stop == "model_error" and "401" in tr.error

    tr = ToolAgent(
        ScriptedModel(["I am thinking", "still thinking", "hmm", "no"]), bench, fake_verifier()
    ).run(_pid(bench))
    assert tr.stop == "gave_up"


def test_whole_proof_pass_at_k_and_repair(bench, fake_verifier):
    ver = fake_verifier({"by\n  aesop"})
    model = ScriptedModel(["```lean\nby simp\n```", "no code", "```lean\nby\n  aesop\n```"])
    tr = WholeProofProver(model, bench, ver, samples=3).run(_pid(bench))
    assert tr.solved and tr.samples == 3 and tr.checks == 2

    model = ScriptedModel(["```lean\nby simp\n```", "```lean\nby\n  aesop\n```"])
    tr = WholeProofProver(model, bench, ver, samples=1, repair_rounds=1).run(_pid(bench))
    assert tr.solved and tr.samples == 1 and tr.turns == 2
    assert "unsolved goals" in model.seen[-1][-1].content  # the error was fed back


def test_prompt_and_extraction(bench):
    p = _pid(bench)
    text = problem_prompt(bench, p)
    assert f"theorem {p.bench_name}" in text and "sorry" in text
    assert "def HasOddTheta" in text and p.doc.split()[0] in text
    full = f"```lean\ntheorem {p.bench_name} (h : P) : Q := by\n  simp\n```"
    assert extract_proof(full) == "by\n  simp"
    assert extract_proof("first ```lean\nby rfl\n``` then ```lean\nby\n  omega\n```") == "by\n  omega"
    assert extract_proof("no code") is None


def test_function_model_message_type():
    m = FunctionModel(lambda msgs, tools: Message("assistant", str(len(msgs))))
    assert m.complete([Message("user", "a"), Message("user", "b")]).message.content == "2"
