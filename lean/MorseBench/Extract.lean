import MorseBench.Cutoff

/-!
# Extracting the benchmark

`#bench_extract "path.jsonl"` writes one JSON record per declaration of the
benchmark library that has its own source range: name, kind, module, source
lines, pretty-printed signature, docstring, the library constants occurring in
its type and value, and whether it is a `@[simp]` lemma. The Python side turns
these records into problems (theorems) and a premise index (everything).

The signature is printed with the pretty-printer options in scope, so the
extraction script sets the options it wants before running the command; every
problem statement is then re-elaborated and checked against the original
(`#bench_check`), so a lossy printout can never yield a wrong problem.
-/

namespace MorseBench

open Lean Meta Elab Command

/-- One extracted declaration. -/
structure DeclRecord where
  name : Name
  kind : String
  module : Name
  line : Nat
  endLine : Nat
  selLine : Nat
  selCol : Nat
  selEndCol : Nat
  signature : String
  signatureAnalyze : String
  signatureExplicit : String
  levelParams : List Name
  doc : Option String
  typeConsts : Array Name
  valueConsts : Array Name
  isSimp : Bool
  isPrivate : Bool
  isProjection : Bool
  deriving ToJson

/-- Library constants occurring in an expression. -/
def libConsts (env : Environment) (e : Expr) : Array Name :=
  (e.getUsedConstants.filter fun c => match moduleOf? env c with
    | some m => isLibModule m
    | none => false).qsort (·.lt ·)

/-- Coarse kind of a constant. -/
def kindOf (env : Environment) (c : Name) : ConstantInfo → String
  | .thmInfo _ => "theorem"
  | .defnInfo _ => if isInstanceCore env c then "instance" else "def"
  | .axiomInfo _ => "axiom"
  | .opaqueInfo _ => "opaque"
  | .quotInfo _ => "quot"
  | .inductInfo _ => if isStructure env c then "structure" else "inductive"
  | .ctorInfo _ => "constructor"
  | .recInfo _ => "recursor"

/-- Give names `inst`, `inst_1`, ... to anonymous instance binders, so that a
fully explicit printout can refer to them. -/
def nameInstBinders : Expr → (k : Nat := 0) → Expr
  | .forallE n t b bi, k =>
    if bi.isInstImplicit && (n.hasMacroScopes || n.isAnonymous) then
      let nm := if k == 0 then `inst else Name.mkSimple s!"inst_{k}"
      .forallE nm t (nameInstBinders b (k + 1)) bi
    else .forallE n t (nameInstBinders b k) bi
  | e, _ => e

/-- Records for all library declarations with their own source range. -/
def extractRecords : CommandElabM (Array DeclRecord) := do
  let env ← getEnv
  let simps ← liftCoreM getSimpTheorems
  let mut out := #[]
  for i in [0:env.header.moduleNames.size] do
    let m := env.header.moduleNames[i]!
    unless isLibModule m do continue
    for c in env.header.moduleData[i]!.constNames do
      let some ci := env.find? c | continue
      let some r ← liftCoreM <| findDeclarationRanges? c | continue
      let pp (f : Options → Options) (named : Bool) : CommandElabM String := liftTermElabM do
        withOptions f do
          if named then
            let tmp := `_morsebench_tmp
            withoutModifyingEnv do
              addDecl (.axiomDecl { name := tmp, levelParams := ci.levelParams,
                                    type := nameInstBinders ci.type, isUnsafe := false })
              return (← PrettyPrinter.ppSignature tmp).fmt.pretty
          else
            return (← PrettyPrinter.ppSignature c).fmt.pretty
      let sig ← pp id false
      let sigA ← pp (·.setBool `pp.analyze true) true
      let sigE ← pp (·.setBool `pp.explicit true) true
      let doc ← findDocString? env c
      let value := (ci.value? (allowOpaque := true)).getD (mkConst ``True)
      out := out.push {
        name := c, kind := kindOf env c ci, module := m
        line := r.range.pos.line, endLine := r.range.endPos.line
        selLine := r.selectionRange.pos.line, selCol := r.selectionRange.pos.column
        selEndCol := r.selectionRange.endPos.column
        signature := sig, signatureAnalyze := sigA, signatureExplicit := sigE
        levelParams := ci.levelParams, doc
        typeConsts := libConsts env ci.type, valueConsts := libConsts env value
        isSimp := simps.isLemma (.decl c)
        isPrivate := isPrivateName c
        isProjection := (env.getProjectionFnInfo? c).isSome }
  return out

/-- `#bench_extract "out.jsonl"` — see the module docstring. -/
syntax (name := benchExtract) "#bench_extract " str : command

@[command_elab benchExtract]
def elabBenchExtract : CommandElab
  | `(#bench_extract $path:str) => do
    let recs ← extractRecords
    let lines := recs.map fun r => (toJson r).compress
    IO.FS.writeFile path.getString (String.intercalate "\n" lines.toList ++ "\n")
    logInfo m!"wrote {recs.size} records to {path.getString}"
  | _ => throwUnsupportedSyntax

end MorseBench
