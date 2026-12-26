import Mathlib.Data.Nat.Digits.Lemmas
import Mathlib.Data.List.Count
import Mathlib.Data.List.Nodup
import Mathlib.Data.List.GetD

/-!
# `av_driver.rules.history`: the folders of an all-versions mount

A branch or tag name becomes one folder name that no filesystem refuses, the name can be read back (so two refs never share
an encoding), and the folders stay distinct even on a system that ignores case.
-/

namespace AetherVaultFormal.DriverHistory

def bad (c : Char) : Bool := "%/\\:<>\"|?*~".toList.contains c || c.toNat < 32 || c.toNat == 127

def reserved : List (List Char) :=
  ["CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
   "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"].map String.toList

def upper (c : Char) : Char := if 'a' ≤ c ∧ c ≤ 'z' then Char.ofNat (c.toNat - 32) else c

def lower (c : Char) : Char := if 'A' ≤ c ∧ c ≤ 'Z' then Char.ofNat (c.toNat + 32) else c

def isReserved (name : List Char) : Bool := reserved.contains ((name.takeWhile (· != '.')).map upper)

def hexDigit (d : Nat) : Char := "0123456789ABCDEF".toList.getD d '0'

def unhex (c : Char) : Nat := "0123456789ABCDEF".toList.idxOf c

def esc (c : Char) : List Char := ['%', hexDigit (c.toNat / 16), hexDigit (c.toNat % 16)]

/-- Must `c` be written as `%XX`? `first` says whether it starts a reserved device name, `last` whether nothing follows. -/
def mustEscape (first last : Bool) (c : Char) : Bool := bad c || (last && (c == '.' || c == ' ')) || first

def encodeFrom : Bool → List Char → List Char
  | _, [] => []
  | first, c :: r => (if mustEscape first r.isEmpty c then esc c else [c]) ++ encodeFrom false r

def encode (name : List Char) : List Char := encodeFrom (isReserved name) name

def decode : List Char → List Char
  | '%' :: h :: l :: r => Char.ofNat (16 * unhex h + unhex l) :: decode r
  | c :: r => c :: decode r
  | [] => []

theorem unhex_hexDigit : ∀ d < 16, unhex (hexDigit d) = d := by decide

/-- Everything that is ever escaped is plain ASCII, so two hex digits are enough. -/
def Ascii (name : List Char) : Prop := ∀ c ∈ name, c.toNat < 256

theorem decode_esc (c : Char) (hc : c.toNat < 256) (r : List Char) : decode (esc c ++ r) = c :: decode r := by
  have h1 := unhex_hexDigit (c.toNat / 16) (Nat.div_lt_of_lt_mul hc)
  have h2 := unhex_hexDigit (c.toNat % 16) (Nat.mod_lt _ (by omega))
  show decode ('%' :: hexDigit (c.toNat / 16) :: hexDigit (c.toNat % 16) :: r) = _
  rw [decode, h1, h2, Nat.div_add_mod, Char.ofNat_toNat]

theorem decode_plain (c : Char) (hc : c ≠ '%') (r : List Char) : decode (c :: r) = c :: decode r := by
  rw [decode]
  intro h l r' e _
  exact hc e

/-- Only characters below 256 may need escaping: a reserved name is made of such characters. -/
def Escapable : Bool → List Char → Prop
  | _, [] => True
  | first, c :: r => (mustEscape first r.isEmpty c = true → c.toNat < 256) ∧ Escapable false r

theorem decode_encodeFrom : ∀ (name : List Char) (first : Bool), Escapable first name → decode (encodeFrom first name) = name
  | [], _, _ => by simp [encodeFrom, decode]
  | c :: r, first, h => by
    have ih := decode_encodeFrom r false h.2
    unfold encodeFrom
    split
    · rename_i hm
      rw [decode_esc c (h.1 hm), ih]
    · rename_i hm
      have hc : c ≠ '%' := by
        intro e
        subst e
        exact hm (by simp [mustEscape, bad])
      rw [List.singleton_append, decode_plain c hc, ih]

/-- A name that can be read back cannot be shared: distinct refs get distinct encodings. -/
theorem encode_injective (a b : List Char) (ha : Escapable (isReserved a) a) (hb : Escapable (isReserved b) b)
    (h : encode a = encode b) : a = b := by
  have h1 := decode_encodeFrom a _ ha
  have h2 := decode_encodeFrom b _ hb
  unfold encode at h
  rw [← h1, ← h2, h]

theorem hexDigit_safe : ∀ d < 16, hexDigit d ≠ '/' ∧ hexDigit d ≠ '~' := by decide

theorem no_separator_from : ∀ (name : List Char) (first : Bool), Escapable first name →
    '/' ∉ encodeFrom first name ∧ '~' ∉ encodeFrom first name
  | [], _, _ => by simp [encodeFrom]
  | c :: r, first, h => by
    have ih := no_separator_from r false h.2
    unfold encodeFrom
    split
    · rename_i hm
      have hc := h.1 hm
      have a := hexDigit_safe (c.toNat / 16) (Nat.div_lt_of_lt_mul hc)
      have b := hexDigit_safe (c.toNat % 16) (Nat.mod_lt _ (by omega))
      simp only [esc, List.cons_append, List.nil_append, List.mem_cons, not_or]
      exact ⟨⟨by decide, a.1.symm, b.1.symm, ih.1⟩, ⟨by decide, a.2.symm, b.2.symm, ih.2⟩⟩
    · rename_i hm
      have h1 : c ≠ '/' := fun e => hm (by subst e; simp [mustEscape, bad])
      have h2 : c ≠ '~' := fun e => hm (by subst e; simp [mustEscape, bad])
      simp only [List.singleton_append, List.mem_cons, not_or]
      exact ⟨⟨h1.symm, ih.1⟩, ⟨h2.symm, ih.2⟩⟩

/-! ## Distinct folders -/

def digitChar (d : Nat) : Char := "0123456789".toList.getD d '0'

def number (i : Nat) : List Char := (Nat.digits 10 i).map digitChar

theorem digitChar_inj : ∀ a < 10, ∀ b < 10, digitChar a = digitChar b → a = b := by decide

theorem map_digitChar_inj : ∀ (x y : List Nat), (∀ d ∈ x, d < 10) → (∀ d ∈ y, d < 10) → x.map digitChar = y.map digitChar → x = y
  | [], [], _, _, _ => rfl
  | [], _ :: _, _, _, h => by simp at h
  | _ :: _, [], _, _, h => by simp at h
  | a :: x, b :: y, hx, hy, h => by
    simp only [List.map_cons, List.cons.injEq] at h
    rw [digitChar_inj a (hx a (by simp)) b (hy b (by simp)) h.1,
      map_digitChar_inj x y (fun d hd => hx d (by simp [hd])) (fun d hd => hy d (by simp [hd])) h.2]

theorem number_injective (i j : Nat) (h : number i = number j) : i = j := by
  have hd : Nat.digits 10 i = Nat.digits 10 j :=
    map_digitChar_inj _ _ (fun d hd => Nat.digits_lt_base (by omega) hd) (fun d hd => Nat.digits_lt_base (by omega) hd) h
  exact Nat.digits.injective 10 hd

/-- The `i`-th folder: the encoding, suffixed when another name looks the same after `fold`. -/
def folder (fold : Char → Char) (encoded : List (List Char)) (i : Nat) : List Char :=
  let e := encoded.getD i []
  if 1 < (encoded.map (·.map fold)).count (e.map fold) then e ++ '~' :: number i else e

def folders (fold : Char → Char) (encoded : List (List Char)) : List (List Char) :=
  (List.range encoded.length).map (folder fold encoded)

theorem split_at_tilde : ∀ (a b x y : List Char), '~' ∉ a → '~' ∉ b → a ++ '~' :: x = b ++ '~' :: y → x = y
  | [], [], x, y, _, _, h => by simpa using h
  | [], c :: b, x, y, _, hb, h => by
    simp only [List.nil_append, List.cons_append, List.cons.injEq] at h
    exact absurd (h.1 ▸ List.mem_cons_self) hb
  | c :: a, [], x, y, ha, _, h => by
    simp only [List.nil_append, List.cons_append, List.cons.injEq] at h
    exact absurd (h.1 ▸ List.mem_cons_self) ha
  | c :: a, d :: b, x, y, ha, hb, h => by
    simp only [List.cons_append, List.cons.injEq] at h
    exact split_at_tilde a b x y (fun m => ha (List.mem_cons_of_mem _ m)) (fun m => hb (List.mem_cons_of_mem _ m)) h.2

theorem one_lt_count_of_two (l : List (List Char)) (i j : Nat) (hi : i < l.length) (hj : j < l.length) (hne : i ≠ j)
    (h : l[i] = l[j]) : 1 < l.count l[i] := by
  by_contra hc
  have hpos : 0 < l.count l[i] := List.count_pos_iff.mpr (List.getElem_mem hi)
  have h1 : l.count l[i] = 1 := by omega
  have hnodup : ∀ (a b : Nat) (ha : a < l.length) (hb : b < l.length), a < b → l[a] = l[b] → 1 < l.count l[a] := by
    intro a b ha hb hab he
    have hsplit : l = l.take b ++ l.drop b := (List.take_append_drop b l).symm
    have m1 : l[a] ∈ l.take b := by
      rw [List.mem_iff_getElem]
      exact ⟨a, by rw [List.length_take]; omega, by rw [List.getElem_take]⟩
    have m2 : l[a] ∈ l.drop b := by
      rw [List.mem_iff_getElem]
      exact ⟨0, by rw [List.length_drop]; omega, by simp [he]⟩
    have c1 := List.count_pos_iff.mpr m1
    have c2 := List.count_pos_iff.mpr m2
    have c3 : l.count l[a] = (l.take b).count l[a] + (l.drop b).count l[a] := by
      conv_lhs => arg 2; rw [hsplit]
      rw [List.count_append]
    omega
  rcases Nat.lt_or_gt_of_ne hne with hlt | hgt
  · exact hc (hnodup i j hi hj hlt h)
  · have := hnodup j i hj hi hgt h.symm
    rw [← h] at this
    exact hc this

/-- No two folders look the same, even to a system that ignores case. -/
theorem folders_distinct (fold : Char → Char) (encoded : List (List Char)) (hfold : ∀ c, fold c = '~' ↔ c = '~')
    (hdig : ∀ i, (number i).map fold = number i) (hplain : ∀ e ∈ encoded, '~' ∉ e) :
    ((folders fold encoded).map (·.map fold)).Nodup := by
  unfold folders
  rw [List.map_map]
  refine (List.nodup_range (n := encoded.length)).map_on ?_
  intro i hi j hj h
  rw [List.mem_range] at hi hj
  have ht : fold '~' = '~' := (hfold '~').mpr rfl
  have clean : ∀ k, k < encoded.length → '~' ∉ (encoded.getD k []).map fold := by
    intro k hk hm
    obtain ⟨c, hc, he⟩ := List.mem_map.mp hm
    rw [List.getD_eq_getElem _ _ hk] at hc
    rw [(hfold c).mp he] at hc
    exact hplain _ (List.getElem_mem hk) hc
  simp only [Function.comp, folder] at h
  by_cases ci : 1 < (encoded.map (·.map fold)).count ((encoded.getD i []).map fold)
  <;> by_cases cj : 1 < (encoded.map (·.map fold)).count ((encoded.getD j []).map fold)
  <;> simp only [ci, cj, if_true, if_false, List.map_append, List.map_cons, ht, hdig] at h
  · exact number_injective i j (split_at_tilde _ _ _ _ (clean i hi) (clean j hj) h)
  · exact absurd (h ▸ List.mem_append_right _ List.mem_cons_self) (clean j hj)
  · exact absurd (h.symm ▸ List.mem_append_right _ List.mem_cons_self) (clean i hi)
  · by_contra hne
    have hl : (encoded.map (·.map fold)).length = encoded.length := List.length_map ..
    have gi : (encoded.map (·.map fold))[i]'(by omega) = (encoded.getD i []).map fold := by
      rw [List.getElem_map, List.getD_eq_getElem _ _ hi]
    have gj : (encoded.map (·.map fold))[j]'(by omega) = (encoded.getD j []).map fold := by
      rw [List.getElem_map, List.getD_eq_getElem _ _ hj]
    have := one_lt_count_of_two (encoded.map (·.map fold)) i j (by omega) (by omega) hne (by rw [gi, gj, h])
    rw [gi] at this
    exact ci this

example : encode "feature/x".toList = "feature%2Fx".toList := by decide
example : encode "..".toList = ".%2E".toList := by decide
example : encode "con.txt".toList = "%63on.txt".toList := by decide
example : folders lower ["Main".toList, "main".toList, "dev".toList] = ["Main~".toList, "main~1".toList, "dev".toList] := by
  decide

end AetherVaultFormal.DriverHistory
