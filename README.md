# MorseBench

[![CI](https://github.com/ChongZheng-work/morse-prover-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/ChongZheng-work/morse-prover-bench/actions/workflows/ci.yml)

**A repository-level Lean 4 theorem-proving benchmark, and an LLM prover agent to run on it.**

The benchmark has **331 problems**. Each one is a theorem from
[`DiscreteMorse`](https://github.com/ChongZheng-work/discrete-morse-lean), a Lean 4 + Mathlib
formalization of discrete Morse theory: simplicial complexes, gradient vector fields, Morse
complexes and their homology, birth–death transitions, and Morse-ensemble recurrences. To solve a
problem, a model has to prove the theorem again, using Mathlib and the part of the library that
existed when the theorem was proved.

This differs from competition-style benchmarks such as miniF2F or PutnamBench in three ways:

* **Repository-level.** Statements are written in terms of the library's own definitions
  (`IsGradientField`, `morseComplex`, `HasOddTheta`, ...). A prover has to read and use those
  definitions, as in real formalization work.
* **Leak-proof by construction.** Each problem gets a *causal cutoff*: it may use only results
  declared before the target theorem. A Lean-side checker enforces this on the elaborated proof
  term. Without the cutoff, `exact?` alone would "solve" 320 of the 331 problems by citing the
  target theorem.
* **Fresh.** The library was written in November–December 2026, so its proofs are unlikely to be
  in the training data of current models.

The repository also contains:

* the extraction and validation pipeline;
* a verifier;
* a provider-agnostic **tool-use agent** (compile, search, look up) and a **whole-proof** pass@k
  prover;
* an automation baseline, and an evaluation harness with resumable runs.

## Results

| prover | solved | easy (143) | medium (148) | hard (40) |
|---|---|---|---|---|
| Hammer: best of `rfl` `decide` `simp` `simp_all` `omega` `tauto` `aesop` `grind` `exact?` | **30 / 331 (9.1%)** | 29 | 1 | 0 |
| LLM agents | *run `morsebench eval` (see below) and open a PR with your `results/*.jsonl`* | | | |

Automation solves almost only the easy tier, so the benchmark leaves room for LLM provers.
Problems solved by each tactic: `tauto` 23, `rfl` 22, `aesop` 18, `decide` 6, `simp_all` 4,
`exact?` 2, `simp` 2, `grind` 1. When `exact?` "succeeds", it is almost always by finding the
hidden target, and the cutoff check rejects that proof.

Tiers are by the length of the reference proof: easy ≤ 3 lines, medium 4–15 lines, hard > 15
lines. The longest proof is 145 lines.

## How it works

```mermaid
flowchart LR
  subgraph Build["benchmark build (morsebench build)"]
    A[DiscreteMorse<br/>library] -->|"#bench_extract<br/>(Lean meta)"| B[declarations,<br/>signatures, ranges]
    B --> C[problems + premises<br/>+ reference proofs]
    C -->|"round-trip each statement<br/>(3 pretty-printer variants)"| D{same type?}
    D -->|yes| E[verify reference<br/>proof in harness]
  end
  subgraph Solve["solving (morsebench eval)"]
    M[LLM] <-->|tool calls| T[check_proof<br/>search_library<br/>get_declaration]
    T --> V[verifier]
  end
  V -->|"lexical screen → Lean REPL → #bench_check"| R[(verdict)]
```

**Extraction.** The Lean meta command `#bench_extract` walks every declaration of the library and
records:

* its signature, docstring and source range;
* the library constants used in its type and in its value.

A theorem becomes a problem `theorem bench_<name> <statement> := <proof>`. Each problem keeps the
original's opened namespaces and options.

**Statement round-trip.** Pretty-printed Lean does not always parse back to the same term
(coercions, implicit arguments, anonymous instances). So every statement is re-elaborated and
compared with the original by reducible definitional equality. If the default printout does not
round-trip, the pipeline tries `pp.analyze`, then `pp.explicit` with named instance binders.
323 statements use the default printout, 2 use `pp.analyze` and 6 use `pp.explicit`. Binders that
the original wrote after the colon (`∀ n, ...`) are kept there, so induction-style proofs still
fit.

**Solvability.** Every problem's original proof is replayed in the harness and passes the checker
(331/331). This includes pattern-matching and `where`-style proofs, local notation and per-problem
heartbeat budgets.

**The checker** (`lean/MorseBench/Check.lean`). `#bench_check bench_x against DiscreteMorse.x`
reports a JSON verdict on four checks:

1. **statement**: the solution's type is defeq (reducible) to the original's, so the statement
   cannot be weakened;
2. **axioms**: the proof depends only on `propext`, `Classical.choice` and `Quot.sound`, so there
   is no `sorryAx` and no `Lean.ofReduceBool` (`native_decide`);
3. **cutoff**: the proof term uses no forbidden library constant, including the auxiliary
   declarations that elaboration generates. Allowed constants are:
   * everything outside the library;
   * library constants from modules that the target's module transitively imports;
   * library constants declared earlier in the same module;
4. **audit**: nothing is declared besides the solution and compiler-internal auxiliaries.

A lexical screen runs before Lean. It rejects `sorry`, new declarations, `macro`/`syntax`/`elab`
(which could redefine the checker command), `#eval`/`run_cmd`, `set_option debug.*`, and
attributes. It is defence in depth; the elaborated term is what counts. The agent's library tools
apply the same cutoff, so hidden lemmas never appear in search results.

**The agent** (`src/morsebench/agent.py`) is a plain tool-use loop with three tools:

* `check_proof` compiles a candidate and returns Lean errors with the remaining goals, or
  PROVED;
* `search_library` runs BM25 over the visible declarations;
* `get_declaration` shows the source of a visible library declaration, or `#check`s a Mathlib
  constant.

The loop stops at the first accepted proof, or when it runs out of turns, verifier calls, tokens
or wall-clock time. Every step is logged to JSONL. Model backends use only the standard library:

* the Anthropic Messages API, including extended thinking, with thinking blocks preserved across
  tool turns;
* any OpenAI-compatible endpoint: OpenAI, DeepSeek, OpenRouter, or local vLLM/SGLang servers for
  open prover models such as DeepSeek-Prover, Kimina-Prover or Goedel-Prover.

The whole-proof mode implements the usual pass@k protocol, with optional error-feedback repair
rounds.

**Speed.** The verifier keeps a [Lean REPL](https://github.com/leanprover-community/repl) process
with Mathlib and the library loaded. A simple check then takes tens of milliseconds instead of
several seconds for a fresh `lean` process, and all 331 reference proofs verify in under a minute.

## Quick start

You need [elan](https://github.com/leanprover/elan) and Python ≥ 3.10.

```bash
git clone https://github.com/ChongZheng-work/morse-prover-bench && cd morse-prover-bench
(cd lean && lake exe cache get && lake build && lake build repl)   # Mathlib from cache
pip install -e ".[dev]"

morsebench show not_hasOddTheta_of_cofaces            # the prompt a model sees
morsebench check IsFacet.subset --reference            # verify the original proof
morsebench eval --mode hammer --split mini             # automation baseline
```

To run an LLM:

```bash
export ANTHROPIC_API_KEY=...        # or OPENAI_API_KEY / DEEPSEEK_API_KEY / OPENROUTER_API_KEY
morsebench eval --mode agent --model anthropic:claude-sonnet-5-5 --split mini --workers 2
morsebench eval --mode whole --model deepseek:deepseek-reasoner --samples 8 --repair 1 --split all
morsebench eval --mode whole --model local:Goedel-Prover-V2-8B@http://localhost:8000/v1 --samples 32
morsebench report results/*.jsonl
```

Splits:

* `all`;
* `easy`, `medium`, `hard`;
* `mini`: a fixed stratified sample of 10 + 10 + 10 problems;
* `module:<Name>`.

Runs are resumable, and each problem is one JSON line with the full trajectory.

**Running in GitHub Actions.** Add an API key as a repository secret, then start the *LLM eval*
workflow (`.github/workflows/eval.yml`) from the Actions tab. It builds Lean from the Mathlib
cache, runs the chosen model and split, writes a summary table to the run page, and commits the
results file to `results/`. Runs are resumable, so a timed-out run can simply be started again.
With Anthropic models the harness uses prompt caching, so the conversation prefix that an agent
resends every turn is billed at the cached rate.

## Repository layout

```
lean/                         Lean project (requires DiscreteMorse + REPL)
  MorseBench/Cutoff.lean      causal cutoff: which library constants a problem may use
  MorseBench/Check.lean       #bench_check: statement / axioms / cutoff / audit
  MorseBench/Extract.lean     #bench_extract: declaration dump for the build
  scripts/Extract.lean
benchmark/
  problems.jsonl              331 problems (statement, opens, docstring, context, tier, ...)
  premises.jsonl              all 514 library declarations with source (for the tools)
  reference.jsonl             original proofs (never shown to models)
  imports.json, build_report.json
src/morsebench/
  build.py, pipeline.py       extraction → statements → validation
  lean.py, verify.py          Lean CLI / REPL backends, verdicts
  sanitize.py                 lexical screen
  search.py, tools.py         BM25 premise search, agent tools
  models/                     Anthropic, OpenAI-compatible, scripted/mock
  agent.py, baselines.py      tool-use agent, whole-proof prover, hammer
  evaluate.py, report.py, cli.py
tests/                        unit tests (no Lean) + Lean integration tests
results/hammer-all.jsonl      baseline run
```

## Development

```bash
pytest -m "not lean"      # fast unit tests: parsing, rendering, models over a local HTTP stub, agent loop
pytest -m lean            # against the real checker: reference proofs, and that cheating is caught
morsebench build          # re-extract and re-validate; CI checks the result matches benchmark/
ruff check src tests
```

The Lean integration tests check the adversarial cases end to end:

* citing the target or a later result;
* `sorry` and `native_decide`;
* weakened statements;
* smuggled helper declarations.

## Related work

The cutoff follows the "in-file context" setting of context-dependent benchmarks such as miniCTX.
The prover protocols follow DeepSeek-Prover, Kimina-Prover and Goedel-Prover (whole proofs,
pass@k) and agentic provers with tool use. LeanDojo and the Lean REPL pioneered the interaction
interface.

## License and citation

Apache 2.0. The underlying library is described in Chong Zheng, *On the Morse ensemble recurrences
of a simplicial complex* (revised version of arXiv:2605.24689), and in the
[DiscreteMorse](https://github.com/ChongZheng-work/discrete-morse-lean) repository.
