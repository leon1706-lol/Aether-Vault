import Mathlib.Algebra.Order.Field.Rat

/-!
# `stage_math`: the worker pool sizes are at least 1, never above their caps, and monotone in free RAM
-/

namespace AetherVaultFormal.StageWorkers

def poolSize (threads cpus poolMax : Nat) : Nat :=
  max 1 (min (if threads > 0 then threads else cpus) poolMax)

def nativeCap (req ceiling : Nat) : Nat := max 1 (min req ceiling)

def budget (bufferCapBytes : Nat) : Nat := bufferCapBytes / (1024 * 1024) + 2

/-- Free-RAM cap in whole workers: `floor((avail - reserve) / budget)`, at least 1. Reals are modelled as `Int`
MB, which is exact for the grid the tests use. -/
def byRam (avail reserve : Int) (budget : Nat) : Nat :=
  max 1 ((avail - reserve) / (budget : Int)).toNat

def ramCap (pool : Nat) (avail : Option Int) (reserve : Int) (budget : Nat) : Nat :=
  match avail with
  | none => pool
  | some a => min pool (byRam a reserve budget)

def hardCap (w : Nat) : Option Nat → Nat
  | some h => if h > 0 then min w h else w
  | none => w

def stageWorkers (threads pool : Nat) (avail : Option Int) (reserve : Int) (budget : Nat) (hardMax : Option Nat) : Nat :=
  if threads = 1 then 1 else max 1 (hardCap (ramCap pool avail reserve budget) hardMax)

theorem pool_ge_one (t c m : Nat) : 1 ≤ poolSize t c m := by simp [poolSize]

theorem pool_le_max (t c m : Nat) (hm : 1 ≤ m) : poolSize t c m ≤ m := by
  unfold poolSize
  omega

theorem explicit_threads_win (t c m : Nat) (ht : 0 < t) : poolSize t c m = poolSize t 0 m := by
  simp [poolSize, ht]

theorem native_cap_ge_one (r c : Nat) : 1 ≤ nativeCap r c := by simp [nativeCap]

theorem native_cap_le_ceiling (r c : Nat) (hc : 1 ≤ c) : nativeCap r c ≤ c := by
  unfold nativeCap
  omega

theorem ram_cap_le_pool (p : Nat) (a : Option Int) (r : Int) (b : Nat) : ramCap p a r b ≤ p := by
  unfold ramCap
  cases a <;> simp

theorem hard_cap_le (w : Nat) (h : Option Nat) : hardCap w h ≤ w := by
  unfold hardCap
  cases h with
  | none => simp
  | some h => simp only [hardCap]; split_ifs <;> omega

theorem hard_cap_le_limit (w h : Nat) (hh : 0 < h) : hardCap w (some h) ≤ h := by
  simp [hardCap, hh]

theorem workers_ge_one (t p : Nat) (a : Option Int) (r : Int) (b : Nat) (h : Option Nat) :
    1 ≤ stageWorkers t p a r b h := by
  unfold stageWorkers
  split_ifs <;> omega

theorem serial_when_one_thread (p : Nat) (a : Option Int) (r : Int) (b : Nat) (h : Option Nat) :
    stageWorkers 1 p a r b h = 1 := by simp [stageWorkers]

theorem workers_le_pool (t p : Nat) (a : Option Int) (r : Int) (b : Nat) (h : Option Nat) (hp : 1 ≤ p) :
    stageWorkers t p a r b h ≤ p := by
  have h1 := ram_cap_le_pool p a r b
  have h2 := hard_cap_le (ramCap p a r b) h
  unfold stageWorkers
  split_ifs <;> omega

theorem workers_le_explicit_cap (t p : Nat) (a : Option Int) (r : Int) (b h : Nat) (hh : 1 ≤ h) :
    stageWorkers t p a r b (some h) ≤ h := by
  have h2 := hard_cap_le_limit (ramCap p a r b) h hh
  unfold stageWorkers
  split_ifs <;> omega

theorem by_ram_mono (a a' r : Int) (b : Nat) (h : a ≤ a') (hb : 0 < b) : byRam a r b ≤ byRam a' r b := by
  unfold byRam
  have : (a - r) / (b : Int) ≤ (a' - r) / (b : Int) := Int.ediv_le_ediv (by exact_mod_cast hb) (by omega)
  omega

theorem hard_cap_mono (w w' : Nat) (h : Option Nat) (hw : w ≤ w') : hardCap w h ≤ hardCap w' h := by
  unfold hardCap
  cases h with
  | none => simpa using hw
  | some h => simp only [hardCap]; split_ifs <;> omega

theorem workers_mono_available_mb (t p : Nat) (a a' : Int) (r : Int) (b : Nat) (hh : Option Nat) (h : a ≤ a') (hb : 0 < b) :
    stageWorkers t p (some a) r b hh ≤ stageWorkers t p (some a') r b hh := by
  have h1 := by_ram_mono a a' r b h hb
  have h2 : ramCap p (some a) r b ≤ ramCap p (some a') r b := by simp [ramCap]; omega
  have h3 := hard_cap_mono _ _ hh h2
  unfold stageWorkers
  split_ifs <;> omega

/-- Above the floor of 1, the RAM cap never plans for more memory than is free above the reserve. -/
theorem reserve_respected (a r : Int) (b : Nat) (hb : 0 < b) (hw : 2 ≤ byRam a r b) :
    ((byRam a r b : Nat) : Int) * b ≤ a - r := by
  have hx : 2 ≤ ((a - r) / (b : Int)).toNat := by unfold byRam at hw; omega
  have hnn : 0 ≤ (a - r) / (b : Int) := by omega
  have hbyram : byRam a r b = ((a - r) / (b : Int)).toNat := by unfold byRam; omega
  rw [hbyram, Int.toNat_of_nonneg hnn]
  exact Int.ediv_mul_le _ (by omega)

end AetherVaultFormal.StageWorkers
