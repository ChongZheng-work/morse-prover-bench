import DiscreteMorse
import MorseBench.Extract

/-! Run from `lean/`: `lake env lean scripts/Extract.lean`. -/

open DiscreteMorse

set_option pp.funBinderTypes true
set_option pp.unicode.fun true
set_option pp.proofs true

#bench_extract "../benchmark/raw/decls.jsonl"
