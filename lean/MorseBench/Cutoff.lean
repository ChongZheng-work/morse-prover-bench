import Lean

/-!
# Causal cutoff for repository-level problems

A benchmark problem asks for a proof of a library theorem `t`. The proof may use
everything that the library author had available when proving `t`:

* every constant that does not belong to the benchmark library (Lean core,
  Batteries, Mathlib, ...);
* every library constant declared in a module that the module of `t`
  transitively imports;
* every library constant declared earlier in the same module as `t`.

Everything else in the library is *forbidden*: `t` itself, any later lemma (in
particular every lemma whose proof depends on `t`), and modules that are not
upstream of `t`. This rules out the trivial "proof" `exact t` as well as
proofs through downstream corollaries, while keeping all the infrastructure the
original proof used.
-/

namespace MorseBench

open Lean Meta

/-- Root of the module namespace of the benchmark library. -/
def libRoot : Name := `DiscreteMorse

/-- Whether a module belongs to the benchmark library. -/
def isLibModule (m : Name) : Bool := libRoot.isPrefixOf m

/-- The module that declares `c`, if `c` is imported (not declared in the current file). -/
def moduleOf? (env : Environment) (c : Name) : Option Name := do
  let i ← env.getModuleIdxFor? c
  env.header.moduleNames[i.toNat]?

/-- Transitive imports of the module `m` (not including `m`). -/
def transImports (env : Environment) (m : Name) : NameSet := Id.run do
  let mut seen : NameSet := {}
  let mut stack : Array Name := #[m]
  let mut fuel := env.header.moduleNames.size * env.header.moduleNames.size + 1
  while fuel > 0 do
    fuel := fuel - 1
    match stack.back? with
    | none => break
    | some cur =>
      stack := stack.pop
      if let some i := env.getModuleIdx? cur then
        for imp in env.header.moduleData[i.toNat]!.imports do
          unless seen.contains imp.module do
            seen := seen.insert imp.module
            stack := stack.push imp.module
  return seen

/-- Start line of the declaration of `c`, falling back to the closest enclosing
declaration for auxiliary constants such as `foo.match_1` or `foo.eq_1`. -/
partial def declLine? (c : Name) : CoreM (Option Nat) := do
  if let some r ← findDeclarationRanges? c then
    return some r.range.pos.line
  match c with
  | .str p _ | .num p _ => if p.isAnonymous then return none else declLine? p
  | .anonymous => return none

/-- The cutoff determined by a target theorem. -/
structure Cutoff where
  target : Name
  module : Name
  line : Nat
  imports : NameSet

/-- Compute the cutoff of an imported library theorem. -/
def Cutoff.ofTarget (t : Name) : CoreM Cutoff := do
  let env ← getEnv
  let some m := moduleOf? env t
    | throwError "target {t} is not an imported constant"
  unless isLibModule m do
    throwError "target {t} is declared in {m}, outside the benchmark library"
  let some l ← declLine? t
    | throwError "no declaration range for {t}"
  return { target := t, module := m, line := l, imports := transImports env m }

/-- Whether a constant may be used in a proof of the cutoff's target. Constants
declared in the current file are not judged here (see `usedConstants`). -/
def Cutoff.allows (cut : Cutoff) (c : Name) : CoreM Bool := do
  let env ← getEnv
  match moduleOf? env c with
  | none => return true
  | some m =>
    if !isLibModule m then return true
    if cut.imports.contains m then return true
    if m != cut.module then return false
    match ← declLine? c with
    | some l => return l < cut.line
    -- no position information: harmless for definitions, refuse theorems
    | none => return !(env.find? c matches some (.thmInfo _))

/-- Imported constants reachable from `root` through the types and values of
constants declared in the current file (the theorem itself and auxiliary
declarations such as `root._proof_1` or `_auxLemma`s). -/
def usedConstants (root : Name) : CoreM NameSet := do
  let env ← getEnv
  let mut visited : NameSet := {}
  let mut out : NameSet := {}
  let mut stack : Array Name := #[root]
  let mut fuel := 100000
  while fuel > 0 do
    fuel := fuel - 1
    match stack.back? with
    | none => break
    | some c =>
      stack := stack.pop
      if visited.contains c then continue
      visited := visited.insert c
      let some ci := env.find? c | continue
      let mut used := ci.type.getUsedConstants
      if let some v := ci.value? (allowOpaque := true) then
        used := used ++ v.getUsedConstants
      for u in used do
        if (env.getModuleIdxFor? u).isNone then
          stack := stack.push u
        else
          out := out.insert u
  return out

end MorseBench
