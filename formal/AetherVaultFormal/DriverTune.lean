/-!
# `av_driver.rules.tune`: what tuning may choose

Only an implementation that passed its self-test and is usable here is ever chosen, and never a slower one than the simplest
usable one. Tuned limits stay inside the user's, the company's and the machine's; repeat checks stay at or above the user's and
the company's, and at once per start unless the user opted in.
-/

namespace AetherVaultFormal.DriverTune

structure C where
  passed : Bool
  usable : Bool
  median : Nat
  spread : Nat

def ok (c : C) : Bool := c.passed && c.usable

def beats (c held : C) : Bool :=
  decide (c.median * 100 ≥ held.median * 105) && decide (held.median + held.spread + c.spread < c.median)

def step (held c : C) : C := if ok c && beats c held then c else held

/-- The chosen row: the first usable one, replaced by each later usable one that clearly beats what is held. -/
def pick : List C → Option C
  | [] => none
  | c :: r => if ok c then some (r.foldl step c) else pick r

def clamp (wanted user company machine : Nat) : Nat :=
  let l := min wanted (min user machine)
  max 1 (if company > 0 then min l company else l)

def verifyChoice (wanted user company : Nat) (optedIn : Bool) : Nat :=
  max wanted (max user (max company (if optedIn then 0 else 1)))

theorem step_ok (h c : C) (hh : ok h = true) : ok (step h c) = true := by
  unfold step
  split
  · rename_i hc
    simp only [Bool.and_eq_true] at hc
    exact hc.1
  · exact hh

theorem step_no_slower (h c : C) : h.median ≤ (step h c).median := by
  unfold step
  split
  · rename_i hc
    simp only [Bool.and_eq_true, beats, decide_eq_true_eq] at hc
    omega
  · exact Nat.le_refl _

theorem fold_ok : ∀ (r : List C) (h : C), ok h = true → ok (r.foldl step h) = true
  | [], _, hh => hh
  | c :: r, h, hh => fold_ok r (step h c) (step_ok h c hh)

theorem fold_no_slower : ∀ (r : List C) (h : C), h.median ≤ (r.foldl step h).median
  | [], _ => Nat.le_refl _
  | c :: r, h => Nat.le_trans (step_no_slower h c) (fold_no_slower r (step h c))

theorem chosen_passed_and_usable : ∀ (l : List C) (c : C), pick l = some c → c.passed = true ∧ c.usable = true
  | [], c, h => by cases h
  | x :: r, c, h => by
    unfold pick at h
    split at h
    · rename_i hx
      injection h with h
      subst h
      have := fold_ok r x hx
      simpa [ok] using this
    · exact chosen_passed_and_usable r c h

theorem never_slower_than_the_simplest (x : C) (r : List C) (c : C) (hx : ok x = true) (h : pick (x :: r) = some c) :
    x.median ≤ c.median := by
  simp only [pick, hx, if_true] at h
  injection h with h
  subst h
  exact fold_no_slower r x

theorem nothing_usable_nothing_chosen : ∀ l : List C, (∀ c ∈ l, ok c = false) → pick l = none
  | [], _ => rfl
  | c :: r, h => by
    have hc := h c List.mem_cons_self
    simp [pick, hc, nothing_usable_nothing_chosen r (fun x hx => h x (List.mem_cons_of_mem _ hx))]

theorem clamp_within (w u c m : Nat) (hu : 1 ≤ u) (hm : 1 ≤ m) :
    1 ≤ clamp w u c m ∧ clamp w u c m ≤ u ∧ clamp w u c m ≤ m ∧ (0 < c → clamp w u c m ≤ c) := by
  by_cases hc : c > 0
  · have e : clamp w u c m = max 1 (min (min w (min u m)) c) := by simp [clamp, hc]
    rw [e]; omega
  · have e : clamp w u c m = max 1 (min w (min u m)) := by simp [clamp, hc]
    rw [e]; omega

theorem checks_never_below_the_limits (w u c : Nat) (o : Bool) :
    u ≤ verifyChoice w u c o ∧ c ≤ verifyChoice w u c o ∧ (o = false → 1 ≤ verifyChoice w u c o) := by
  unfold verifyChoice
  cases o <;> simp <;> omega

example : (pick [⟨true, true, 100, 1⟩, ⟨true, true, 104, 1⟩]).map C.median = some 100 := by decide
example : (pick [⟨true, true, 100, 1⟩, ⟨false, true, 900, 1⟩, ⟨true, true, 120, 2⟩]).map C.median = some 120 := by decide

end AetherVaultFormal.DriverTune
