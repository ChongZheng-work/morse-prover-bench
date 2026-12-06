import MorseBench.Cutoff

/-!
# The `#bench_check` command

`#bench_check bench_foo against DiscreteMorse.foo` verifies a candidate solution
`bench_foo` of the problem whose reference theorem is `DiscreteMorse.foo`:

1. **statement** — the type of `bench_foo` agrees with the type of the reference
   theorem up to reducible unfolding (after renaming universe parameters), so
   the solver cannot weaken the statement;
2. **axioms** — `bench_foo` depends on no axioms besides `propext`,
   `Classical.choice` and `Quot.sound` (in particular no `sorryAx` and no
   `Lean.ofReduceBool`);
3. **cutoff** — no forbidden library constant (see `MorseBench.Cutoff`) occurs in
   the proof, including auxiliary declarations generated while elaborating it;
4. **audit** — the file declares nothing outside the `bench_*` namespaces apart
   from compiler-internal auxiliary constants.

The verdict is reported as a single information message
`BENCH_RESULT <json>` that the Python harness parses.
-/

namespace MorseBench

open Lean Meta Elab Command

/-- Axioms a solution may depend on. -/
def standardAxioms : List Name := [``propext, ``Classical.choice, ``Quot.sound]

/-- Verdict of `#bench_check`. -/
structure CheckResult where
  bench : Name
  target : Name
  found : Bool := true
  statementOk : Bool := false
  axioms : Array Name := #[]
  badAxioms : Array Name := #[]
  forbidden : Array Name := #[]
  extraDecls : Array Name := #[]
  ok : Bool := false
  error : Option String := none
  deriving ToJson

/-- Whether the statement of `b` is the statement of `t`. -/
def statementMatches (b t : ConstantInfo) : MetaM Bool := do
  if b.levelParams.length != t.levelParams.length then return false
  let tType := t.type.instantiateLevelParams t.levelParams (b.levelParams.map Level.param)
  withReducible <| isDefEq b.type tType

/-- Constants declared in the current file that are neither `bench_*`
declarations (or their auxiliaries) nor compiler-internal. -/
def extraDeclarations : CoreM (Array Name) := do
  let env ← getEnv
  let mut out := #[]
  for (n, _) in env.constants.map₂.toList do
    let root := n.getRoot.toString
    unless root.startsWith "bench_" || n.isInternal do
      out := out.push n
  return out

/-- Run all checks for the candidate `b` against the reference theorem `t`. -/
def runCheck (b t : Name) : CommandElabM CheckResult := do
  let env ← getEnv
  let base : CheckResult := { bench := b, target := t }
  let some bInfo := env.find? b
    | return { base with found := false, error := some s!"unknown declaration {b}" }
  let some tInfo := env.find? t
    | return { base with error := some s!"unknown reference theorem {t}" }
  unless (env.getModuleIdxFor? b).isNone do
    return { base with error := some s!"{b} is not declared in this file" }
  let stmt ← liftTermElabM <| statementMatches bInfo tInfo
  let axioms ← liftCoreM <| collectAxioms b
  let badAxioms := axioms.filter (!standardAxioms.contains ·)
  let cut ← liftCoreM <| Cutoff.ofTarget t
  let used ← liftCoreM <| usedConstants b
  let mut forbidden := #[]
  for c in used.toList do
    unless ← liftCoreM (cut.allows c) do
      forbidden := forbidden.push c
  let extra ← liftCoreM extraDeclarations
  let isThm := bInfo matches .thmInfo _
  let ok := stmt && isThm && badAxioms.isEmpty && forbidden.isEmpty && extra.isEmpty
  return { base with
    statementOk := stmt, axioms, badAxioms, forbidden := forbidden.qsort (·.lt ·),
    extraDecls := extra, ok,
    error := if isThm then none else some s!"{b} is not a theorem" }

/-- `#bench_check bench_foo against DiscreteMorse.foo` — see the module docstring. -/
syntax (name := benchCheck) "#bench_check " ident " against " ident : command

@[command_elab benchCheck]
def elabBenchCheck : CommandElab
  | `(#bench_check $b:ident against $t:ident) => do
    let r ← runCheck b.getId t.getId
    logInfo m!"BENCH_RESULT {(toJson r).compress}"
  | _ => throwUnsupportedSyntax

end MorseBench
