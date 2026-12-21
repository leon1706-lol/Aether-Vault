import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.ipcauth`: who may talk to the runtime

A request carries a nonce, a timestamp and a MAC over both and the body. `decide` accepts it only if the MAC is valid,
the timestamp is within the window, and the nonce was not seen inside that window. An accepted nonce is remembered for as
long as a replay of it could still look fresh, and the memory is bounded: when it is full, requests are refused.
-/

namespace AetherVaultFormal.DriverIpcAuth

structure Req where
  nonce : Nat
  ts : Nat
  now : Nat
  macOk : Bool

inductive Verdict
  | accept
  | badMac
  | stale
  | replay
  | busy
  deriving DecidableEq

abbrev Seen := List (Nat × Nat)

/-- Forget nonces whose timestamp is too old to pass the freshness check any more. -/
def prune (window now : Nat) (seen : Seen) : Seen := seen.filter fun e => now ≤ e.2 + window

/-- The verdict for one request against the current memory. -/
def classify (window cap : Nat) (seen : Seen) (r : Req) : Verdict :=
  if r.macOk = false then .badMac
  else if r.ts + window < r.now ∨ r.now + window < r.ts then .stale
  else if r.nonce ∈ (prune window r.now seen).map Prod.fst then .replay
  else if cap ≤ (prune window r.now seen).length then .busy
  else .accept

/-- Only an accept changes the memory: the nonce is added to the pruned memory. -/
def decide' (window cap : Nat) (seen : Seen) (r : Req) : Verdict × Seen :=
  (classify window cap seen r,
   if classify window cap seen r = .accept then (r.nonce, r.ts) :: prune window r.now seen else seen)

/-- Process requests in order; the verdicts and the final memory. -/
def runAll (window cap : Nat) : Seen → List Req → List Verdict × Seen
  | seen, [] => ([], seen)
  | seen, r :: rs =>
    let (v, seen') := decide' window cap seen r
    let (vs, final) := runAll window cap seen' rs
    (v :: vs, final)

theorem accept_needs_mac (w c : Nat) (seen : Seen) (r : Req) (h : classify w c seen r = .accept) : r.macOk = true := by
  unfold classify at h
  split_ifs at h with h1
  all_goals simp_all

theorem accept_needs_fresh (w c : Nat) (seen : Seen) (r : Req) (h : classify w c seen r = .accept) :
    ¬ (r.ts + w < r.now ∨ r.now + w < r.ts) := by
  unfold classify at h
  split_ifs at h
  all_goals simp_all

theorem accept_needs_new_nonce (w c : Nat) (seen : Seen) (r : Req) (h : classify w c seen r = .accept) :
    r.nonce ∉ (prune w r.now seen).map Prod.fst := by
  unfold classify at h
  split_ifs at h
  all_goals simp_all

theorem accept_has_room (w c : Nat) (seen : Seen) (r : Req) (h : classify w c seen r = .accept) :
    (prune w r.now seen).length < c := by
  unfold classify at h
  split_ifs at h with h1 h2 h3 h4
  omega

/-- The memory never grows past its bound. -/
theorem memory_bounded (w c : Nat) (seen : Seen) (r : Req) (h : seen.length ≤ c) :
    (decide' w c seen r).2.length ≤ c := by
  unfold decide'
  split_ifs with hacc
  · have := accept_has_room w c seen r hacc
    simp only [List.length_cons]
    omega
  · exact h

/-- Only an accept changes the memory. -/
theorem refused_keeps_memory (w c : Nat) (seen : Seen) (r : Req) (h : classify w c seen r ≠ .accept) :
    (decide' w c seen r).2 = seen := by
  unfold decide'
  simp [h]

/-- Once a nonce was accepted, its entry stays in the memory for as long as a replay of the same message could be fresh. -/
theorem entry_survives (w c : Nat) (seen : Seen) (r : Req) (n ts : Nat) (hnow : r.now ≤ ts + w) (hin : (n, ts) ∈ seen) :
    (n, ts) ∈ (decide' w c seen r).2 := by
  unfold decide'
  split_ifs with hacc
  · apply List.mem_cons_of_mem
    simp only [prune, List.mem_filter, decide_eq_true_eq]
    exact ⟨hin, hnow⟩
  · exact hin

/-- The replay guard: after `(n, ts)` was accepted, no later request with the same nonce and timestamp is accepted,
whatever requests came between (as long as time does not run backwards). -/
theorem replay_refused (w c : Nat) :
    ∀ (reqs : List Req) (seen : Seen) (t : Nat) (n ts : Nat) (final : Req),
      ((n, ts) ∈ seen ∨ ts + w < t) →
      (∀ r ∈ reqs, t ≤ r.now) →
      (reqs.Pairwise fun a b => a.now ≤ b.now) →
      (∀ r ∈ reqs, r.now ≤ final.now) →
      t ≤ final.now →
      final.nonce = n → final.ts = ts → final.macOk = true →
      classify w c (runAll w c seen reqs).2 final ≠ .accept := by
  intro reqs
  induction reqs with
  | nil =>
    intro seen t n ts final hin _ _ _ htf hn hts hmac
    simp only [runAll]
    intro hacc
    have := accept_needs_new_nonce w c _ final hacc
    have hfresh := accept_needs_fresh w c _ final hacc
    rcases hin with hin | hold
    · -- the entry is still there and still within its window
      apply this
      simp only [prune, List.mem_map, List.mem_filter, decide_eq_true_eq]
      refine ⟨(n, ts), ⟨hin, ?_⟩, by simp [hn]⟩
      rw [hts] at hfresh
      omega
    · -- the entry may be gone, but then the timestamp is already too old
      apply hfresh
      left
      omega
  | cons r rs ih =>
    intro seen t n ts final hin ht hpair hle htf hn hts hmac
    simp only [runAll]
    have hr : t ≤ r.now := ht r (by simp)
    have key : ((n, ts) ∈ (decide' w c seen r).2 ∨ ts + w < r.now) := by
      rcases hin with hin | hold
      · by_cases hw : r.now ≤ ts + w
        · exact Or.inl (entry_survives w c seen r n ts hw hin)
        · exact Or.inr (by omega)
      · exact Or.inr (by omega)
    have := ih (decide' w c seen r).2 r.now n ts final key
      (fun x hx => (List.pairwise_cons.mp hpair).1 x hx) (List.pairwise_cons.mp hpair).2
      (fun x hx => hle x (List.mem_cons_of_mem _ hx)) (hle r (by simp)) hn hts hmac
    exact this

example : classify 10 4 [] ⟨1, 5, 6, true⟩ = .accept := by decide
example : classify 10 4 [(1, 5)] ⟨1, 5, 7, true⟩ = .replay := by decide
example : classify 10 4 [] ⟨1, 5, 7, false⟩ = .badMac := by decide
example : classify 10 4 [] ⟨1, 5, 99, true⟩ = .stale := by decide

end AetherVaultFormal.DriverIpcAuth
