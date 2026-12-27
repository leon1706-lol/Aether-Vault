/-!
# `av_driver.rules.receipt`: what a mount served

The served ranges of a file stay sorted and apart, cover exactly the union of what was added, and a file is called fully read
exactly when every one of its bytes was served.
-/

namespace AetherVaultFormal.DriverReceipt

abbrev Ranges := List (Nat × Nat)

def add : Ranges → Nat → Nat → Ranges
  | [], s, e => if s < e then [(s, e)] else []
  | (a, b) :: r, s, e =>
    if e ≤ s then (a, b) :: r
    else if e < a then (s, e) :: (a, b) :: r
    else if b < s then (a, b) :: add r s e
    else add r (min s a) (max e b)

def status (rs : Ranges) (size : Nat) : String :=
  if size = 0 ∨ rs = [(0, size)] then "full" else if rs = [] then "none" else "partial"

/-- Is byte `x` inside one of the ranges? -/
def In (x : Nat) : Ranges → Prop
  | [] => False
  | (a, b) :: r => (a ≤ x ∧ x < b) ∨ In x r

/-- Every range is non-empty and starts after `low`, which the previous one pushes past its end. -/
def Normal : Nat → Ranges → Prop
  | _, [] => True
  | low, (a, b) :: r => low ≤ a ∧ a < b ∧ Normal (b + 1) r

theorem weaken : ∀ (r : Ranges) (low low' : Nat), low' ≤ low → Normal low r → Normal low' r
  | [], _, _, _, _ => trivial
  | (_, _) :: _, _, _, h, n => ⟨Nat.le_trans h n.1, n.2.1, n.2.2⟩

theorem add_covers (x : Nat) : ∀ (rs : Ranges) (s e low : Nat), Normal low rs → (In x (add rs s e) ↔ In x rs ∨ (s ≤ x ∧ x < e))
  | [], s, e, _, _ => by
    unfold add
    split
    · simp [In]
    · simp only [In, false_or, false_iff]
      omega
  | (a, b) :: r, s, e, low, n => by
    unfold add
    split
    · simp only [In]
      exact ⟨Or.inl, fun h => h.elim id (fun h => absurd h (by omega))⟩
    · split
      · simp only [In]
        exact Or.comm
      · split
        · simp only [In, add_covers x r s e (b + 1) n.2.2, or_assoc]
        · rw [add_covers x r (min s a) (max e b) (b + 1) n.2.2]
          have := n.2.1
          simp only [In]
          constructor
          · rintro (h | h)
            · exact Or.inl (Or.inr h)
            · by_cases hx : a ≤ x ∧ x < b
              · exact Or.inl (Or.inl hx)
              · exact Or.inr (by omega)
          · rintro ((h | h) | h)
            · exact Or.inr (by omega)
            · exact Or.inl h
            · exact Or.inr (by omega)

theorem add_normal : ∀ (rs : Ranges) (s e low : Nat), Normal low rs → low ≤ s → Normal low (add rs s e)
  | [], s, e, low, _, h => by
    unfold add
    split
    · exact ⟨h, by assumption, trivial⟩
    · trivial
  | (a, b) :: r, s, e, low, n, h => by
    unfold add
    split
    · exact n
    · split
      · exact ⟨h, by omega, by omega, n.2.1, n.2.2⟩
      · split
        · exact ⟨n.1, n.2.1, add_normal r s e (b + 1) n.2.2 (by omega)⟩
        · have h1 := n.1
          have h2 := n.2.1
          refine add_normal r (min s a) (max e b) low (weaken r (b + 1) low (by omega) n.2.2) (by omega)

/-- Every range starts at or after `low`. -/
theorem in_ge (x : Nat) : ∀ (rs : Ranges) (low : Nat), Normal low rs → In x rs → low ≤ x
  | [], _, _, h => h.elim
  | (a, b) :: r, low, n, h => by
    rcases h with h | h
    · have := n.1; omega
    · have := in_ge x r (b + 1) n.2.2 h
      have := n.1
      have := n.2.1
      omega

/-- "full" means full: for a normal list inside the file, being exactly `[0, size)` is the same as serving every byte. -/
theorem full_iff_every_byte (rs : Ranges) (size : Nat) (hs : 0 < size) (n : Normal 0 rs) (inside : ∀ x, In x rs → x < size) :
    rs = [(0, size)] ↔ ∀ x < size, In x rs := by
  constructor
  · intro h x hx
    subst h
    exact Or.inl ⟨Nat.zero_le _, hx⟩
  intro all
  match rs, n, inside, all with
  | [], _, _, all => exact (all 0 hs).elim
  | (a, b) :: r, n, inside, all =>
    have hab := n.2.1
    have ha : a = 0 := by
      rcases all 0 hs with h | h
      · omega
      · have := in_ge 0 r (b + 1) n.2.2 h
        omega
    have hb : b ≤ size := by
      have := inside (b - 1) (Or.inl (by omega))
      omega
    have hb' : b = size := by
      refine Nat.le_antisymm hb (Nat.le_of_not_lt fun hlt => ?_)
      rcases all b hlt with h | h
      · omega
      · have := in_ge b r (b + 1) n.2.2 h
        omega
    have hr : r = [] := by
      match r, n, inside with
      | [], _, _ => rfl
      | (c, d) :: _, n, inside =>
        have h1 : b + 1 ≤ c := n.2.2.1
        have h2 : c < d := n.2.2.2.1
        have := inside c (Or.inr (Or.inl ⟨Nat.le_refl c, h2⟩))
        omega
    rw [ha, hb', hr]

example : add [(0, 4), (8, 12)] 4 8 = [(0, 12)] := by decide
example : status (add [] 0 5) 5 = "full" ∧ status (add [] 1 5) 5 = "partial" ∧ status [] 5 = "none" := by decide

end AetherVaultFormal.DriverReceipt
