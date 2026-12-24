/-!
# `av_driver.rules.urls`: `av://` addresses

What is printed parses back, an accepted text has exactly one spelling, no accepted name can leave its folder, and knowing a
digest alone opens nothing.
-/

namespace AetherVaultFormal.DriverUrl

abbrev Text := List Char

def codes : List (Char × Char × Char) :=
  [('%', '2', '5'), ('@', '4', '0'), ('#', '2', '3'), ('/', '2', 'F'), ('?', '3', 'F'), (':', '3', 'A')]

def control (c : Char) : Bool := c.toNat < 32 || c.toNat == 127

def code (c : Char) : Option (Char × Char × Char) := codes.find? (fun t => t.1 == c)

def uncode (h l : Char) : Option Char := (codes.find? (fun t => t.2.1 == h && t.2.2 == l)).map (·.1)

def encode : Text → Text
  | [] => []
  | c :: rest =>
    match code c with
    | some t => '%' :: t.2.1 :: t.2.2 :: encode rest
    | none => c :: encode rest

def decode : Text → Option Text
  | [] => some []
  | '%' :: h :: l :: more =>
    match uncode h l, decode more with
    | some d, some t => some (d :: t)
    | _, _ => none
  | c :: rest => if (code c).isSome || control c then none else (decode rest).map (c :: ·)

def plain (s : Text) : Bool := s.all (fun c => !control c)

theorem code_some {c : Char} {t : Char × Char × Char} (h : code c = some t) : t.1 = c ∧ uncode t.2.1 t.2.2 = some c := by
  have hm : t ∈ codes := List.mem_of_find?_eq_some h
  have he : t.1 = c := by simpa using List.find?_some h
  subst he
  refine ⟨rfl, ?_⟩
  simp [codes] at hm
  rcases hm with rfl | rfl | rfl | rfl | rfl | rfl <;> decide

theorem uncode_some {h l d : Char} (hu : uncode h l = some d) : code d = some (d, h, l) := by
  unfold uncode at hu
  cases hf : codes.find? (fun t => t.2.1 == h && t.2.2 == l) with
  | none => simp [hf] at hu
  | some t =>
    have hm : t ∈ codes := List.mem_of_find?_eq_some hf
    have he : t.2.1 = h ∧ t.2.2 = l := by simpa using List.find?_some hf
    simp [hf] at hu
    subst hu
    obtain ⟨rfl, rfl⟩ := he
    simp [codes] at hm
    rcases hm with rfl | rfl | rfl | rfl | rfl | rfl <;> decide

theorem code_percent : (code '%').isSome = true := by decide

theorem decode_other (c : Char) (rest : Text) (h : c ≠ '%') :
    decode (c :: rest) = if (code c).isSome || control c then none else (decode rest).map (c :: ·) := by
  rw [decode]
  intro x y z hc
  exact absurd hc h

theorem decode_percent (h l : Char) (more : Text) :
    decode ('%' :: h :: l :: more) = match uncode h l, decode more with
      | some d, some t => some (d :: t)
      | _, _ => none := by
  rw [decode]

theorem decode_encode : ∀ s : Text, plain s = true → decode (encode s) = some s
  | [], _ => by simp [encode, decode]
  | c :: rest, h => by
    have hc : control c = false ∧ plain rest = true := by simpa [plain] using h
    have ih := decode_encode rest hc.2
    cases hk : code c with
    | some t =>
      have := (code_some hk).2
      simp [encode, hk, decode_percent, this, ih]
    | none =>
      have hp : c ≠ '%' := by
        intro e
        subst e
        have := code_percent
        simp [hk] at this
      simp [encode, hk, decode_other c _ hp, hc.1, ih]

theorem uncode_plain {h l d : Char} (hu : uncode h l = some d) : control d = false := by
  have hm : (d, h, l) ∈ codes := List.mem_of_find?_eq_some (uncode_some hu)
  simp [codes] at hm
  rcases hm with ⟨rfl, _⟩ | ⟨rfl, _⟩ | ⟨rfl, _⟩ | ⟨rfl, _⟩ | ⟨rfl, _⟩ | ⟨rfl, _⟩ <;> decide

/-- What `decode` accepts is the one spelling of what it returns, and holds no control character. -/
theorem decode_sound : ∀ (n : Nat) (t s : Text), t.length ≤ n → decode t = some s → encode s = t ∧ plain s = true := by
  intro n
  induction n with
  | zero =>
    intro t s hn h
    cases t with
    | nil =>
      simp [decode] at h
      subst h
      exact ⟨rfl, rfl⟩
    | cons c rest => simp at hn
  | succ n ih =>
    intro t s hn h
    cases t with
    | nil =>
      simp [decode] at h
      subst h
      exact ⟨rfl, rfl⟩
    | cons c rest =>
      by_cases hp : c = '%'
      · subst hp
        match rest, h, hn with
        | [], h, _ => simp [decode, code, codes] at h
        | [_], h, _ => simp [decode, code, codes] at h
        | a :: b :: more, h, hn =>
          rw [decode_percent] at h
          split at h
          · rename_i d u hd hmore
            simp at h
            subst h
            have r := ih more u (by simp at hn; omega) hmore
            refine ⟨by simp [encode, uncode_some hd, r.1], ?_⟩
            have q := r.2
            simp [plain] at q ⊢
            exact ⟨uncode_plain hd, q⟩
          · simp at h
      · rw [decode_other c rest hp] at h
        split at h
        · simp at h
        · rename_i hg
          simp at hg
          cases hr : decode rest with
          | none => simp [hr] at h
          | some u =>
            simp [hr] at h
            subst h
            have r := ih rest u (by simp at hn; omega) hr
            refine ⟨by simp [encode, hg.1, r.1], ?_⟩
            have q := r.2
            simp [plain] at q ⊢
            exact ⟨hg.2, q⟩

theorem encode_decode (t s : Text) (h : decode t = some s) : encode s = t := (decode_sound t.length t s (Nat.le_refl _) h).1

theorem encode_clean (x : Char) (hx : x = '/' ∨ x = '@' ∨ x = '#') : ∀ s : Text, x ∉ encode s
  | [] => by simp [encode]
  | c :: rest => by
    have ih := encode_clean x hx rest
    cases hk : code c with
    | some t =>
      have hm : t ∈ codes := List.mem_of_find?_eq_some hk
      simp [codes] at hm
      rcases hm with rfl | rfl | rfl | rfl | rfl | rfl <;> rcases hx with rfl | rfl | rfl <;> simp [encode, hk, ih]
    | none =>
      have hne : x ≠ c := by
        intro e
        subst e
        rcases hx with rfl | rfl | rfl <;> exact absurd hk (by decide)
      simp [encode, hk, ih, hne]

/-! ### cutting a text at a separator -/

def cut (x : Char) : Text → Text × Option Text
  | [] => ([], none)
  | c :: rest => if c = x then ([], some rest) else ((c :: (cut x rest).1), (cut x rest).2)

def glue (x : Char) : Text × Option Text → Text
  | (a, none) => a
  | (a, some b) => a ++ x :: b

theorem glue_cut (x : Char) : ∀ t : Text, glue x (cut x t) = t
  | [] => rfl
  | c :: rest => by
    have ih := glue_cut x rest
    unfold cut
    split
    · rename_i h
      simp [glue, h]
    · cases hr : cut x rest with
      | mk a b =>
        rw [hr] at ih
        cases b <;> simp_all [glue]

theorem cut_none (x : Char) : ∀ a : Text, x ∉ a → cut x a = (a, none)
  | [], _ => rfl
  | c :: rest, h => by
    have hc : c ≠ x := fun e => h (by simp [e])
    have ih := cut_none x rest (fun m => h (by simp [m]))
    simp [cut, hc, ih]

theorem cut_some (x : Char) (b : Text) : ∀ a : Text, x ∉ a → cut x (a ++ x :: b) = (a, some b)
  | [], _ => by simp [cut]
  | c :: rest, h => by
    have hc : c ≠ x := fun e => h (by simp [e])
    have ih := cut_some x b rest (fun m => h (by simp [m]))
    simp [cut, hc, ih]

def split : Text → List Text
  | [] => [[]]
  | c :: rest =>
    if c = '/' then [] :: split rest
    else match split rest with
      | [] => [[c]]
      | p :: ps => (c :: p) :: ps

def join : List Text → Text
  | [] => []
  | [p] => p
  | p :: q :: r => p ++ '/' :: join (q :: r)

theorem split_ne : ∀ t : Text, split t ≠ []
  | [] => by simp [split]
  | c :: rest => by
    unfold split
    split
    · simp
    · split <;> simp

theorem join_split : ∀ t : Text, join (split t) = t
  | [] => rfl
  | c :: rest => by
    have ih := join_split rest
    have hne := split_ne rest
    unfold split
    split
    · rename_i h
      cases hs : split rest with
      | nil => exact absurd hs hne
      | cons p ps =>
        rw [hs] at ih
        simp [join, ih, h]
    · cases hs : split rest with
      | nil => exact absurd hs hne
      | cons p ps =>
        rw [hs] at ih
        cases ps <;> simp_all [join]

theorem split_one : ∀ p : Text, '/' ∉ p → split p = [p]
  | [], _ => rfl
  | c :: rest, h => by
    have hc : c ≠ '/' := fun e => h (by simp [e])
    have ih := split_one rest (fun m => h (by simp [m]))
    simp [split, hc, ih]

theorem split_step (t : Text) : ∀ p : Text, '/' ∉ p → split (p ++ '/' :: t) = p :: split t
  | [], _ => by simp [split]
  | c :: rest, h => by
    have hc : c ≠ '/' := fun e => h (by simp [e])
    have ih := split_step t rest (fun m => h (by simp [m]))
    simp [split, hc, ih]

theorem split_join : ∀ ps : List Text, ps ≠ [] → (∀ p ∈ ps, '/' ∉ p) → split (join ps) = ps
  | [], h, _ => absurd rfl h
  | [p], _, hs => split_one p (hs p (by simp))
  | p :: q :: r, _, hs => by
    have ih := split_join (q :: r) (by simp) (fun x hx => hs x (by simp [hx]))
    simp only [join]
    rw [split_step _ p (hs p (by simp)), ih]

theorem not_mem_join (x : Char) (hx : x ≠ '/') : ∀ ps : List Text, (∀ p ∈ ps, x ∉ p) → x ∉ join ps
  | [], _ => by simp [join]
  | [p], h => h p (by simp)
  | p :: q :: r, h => by
    have ih := not_mem_join x hx (q :: r) (fun y hy => h y (by simp [hy]))
    simp [join, h p (by simp), hx, ih]

/-! ### names -/

def name (s : Text) : Bool := s != [] && s != ['.'] && s != ['.', '.'] && !s.contains '\\' && plain s
def segment (s : Text) : Bool := name s && !s.contains '/'

def part (ok : Text → Bool) (t : Text) : Option Text :=
  match decode t with
  | some s => if ok s then some s else none
  | none => none

def parts (ok : Text → Bool) : List Text → Option (List Text)
  | [] => some []
  | t :: ts =>
    match part ok t, parts ok ts with
    | some s, some ss => some (s :: ss)
    | _, _ => none

theorem part_sound {ok : Text → Bool} {t s : Text} (h : part ok t = some s) : encode s = t ∧ ok s = true := by
  unfold part at h
  split at h
  · rename_i u hu
    split at h
    · rename_i hk
      simp at h
      subst h
      exact ⟨encode_decode t u hu, hk⟩
    · simp at h
  · simp at h

theorem parts_sound {ok : Text → Bool} : ∀ (ts ss : List Text), parts ok ts = some ss →
    ss.map encode = ts ∧ ∀ s ∈ ss, ok s = true
  | [], ss, h => by
    simp [parts] at h
    subst h
    simp
  | t :: ts, ss, h => by
    unfold parts at h
    split at h
    · rename_i s rest hs hr
      simp at h
      subst h
      have a := part_sound hs
      have b := parts_sound ts rest hr
      exact ⟨by simp [a.1, b.1], by simpa [a.2] using b.2⟩
    · simp at h

theorem parts_complete {ok : Text → Bool} (hok : ∀ s, ok s = true → plain s = true) :
    ∀ ss : List Text, (∀ s ∈ ss, ok s = true) → parts ok (ss.map encode) = some ss
  | [], _ => rfl
  | s :: ss, h => by
    have hs := h s (by simp)
    have ih := parts_complete hok ss (fun x hx => h x (by simp [hx]))
    simp [parts, part, decode_encode s (hok s hs), hs, ih]

theorem name_plain (s : Text) (h : name s = true) : plain s = true := by
  simp [name] at h
  exact h.2

theorem segment_plain (s : Text) (h : segment s = true) : plain s = true := by
  simp only [segment, Bool.and_eq_true] at h
  exact name_plain s h.1

/-! ### addresses -/

inductive Target
  | object (digest : Text)
  | named (who : List Text) (ref : Text) (path : List Text)
  deriving DecidableEq, Repr

structure Address where
  target : Target
  tensor : Option Text
  deriving DecidableEq, Repr

def scheme : Text := ['a', 'v', ':', '/', '/']
def marker : Text := ['@', 's', 'h', 'a', '2', '5', '6', ':']
def label : Text := ['t', 'e', 'n', 's', 'o', 'r', '=']

def hex (c : Char) : Bool := "0123456789abcdef".toList.contains c
def digestText (d : Text) : Bool := d.length == 64 && d.all hex

def validTarget : Target → Bool
  | .object d => digestText d
  | .named who ref path => (who.length == 1 || who.length == 2) && who.all name && name ref && path.all segment

def validTensor : Option Text → Bool
  | none => true
  | some n => n != [] && plain n

def valid (a : Address) : Bool := validTarget a.target && validTensor a.tensor

def body : Target → Text
  | .object d => marker ++ d
  | .named who ref path => join (who.map encode) ++ '@' :: join ((ref :: path).map encode)

def fragment : Option Text → Text
  | none => []
  | some n => '#' :: (label ++ encode n)

def render (a : Address) : Text := scheme ++ (body a.target ++ fragment a.tensor)

def after (p t : Text) : Option Text := if t.take p.length = p then some (t.drop p.length) else none

theorem after_sound {p t r : Text} (h : after p t = some r) : p ++ r = t := by
  unfold after at h
  split at h
  · rename_i e
    simp at h
    subst h
    conv => rhs; rw [← List.take_append_drop p.length t]
    rw [e]
  · simp at h

theorem after_append (p r : Text) : after p (p ++ r) = some r := by simp [after]

def parseTensor : Option Text → Option (Option Text)
  | none => some none
  | some f =>
    match after label f with
    | none => none
    | some rest =>
      match decode rest with
      | some n => if n = [] then none else some (some n)
      | none => none

def parseNamed (authority tail : Text) : Option Target :=
  match parts name (split authority), split tail with
  | some who, r :: p =>
    if who.length ≤ 2 then
      match part name r, parts segment p with
      | some ref, some path => some (.named who ref path)
      | _, _ => none
    else none
  | _, _ => none

def parseTarget (b : Text) : Option Target :=
  match after marker b with
  | some d => if digestText d then some (.object d) else none
  | none =>
    match cut '@' b with
    | (authority, some tail) => parseNamed authority tail
    | (_, none) => none

def parseBody (t : Text) : Option Address :=
  match parseTarget (cut '#' t).1, parseTensor (cut '#' t).2 with
  | some target, some tensor => some ⟨target, tensor⟩
  | _, _ => none

def parse (t : Text) : Option Address :=
  match after scheme t with
  | some rest => parseBody rest
  | none => none

/-! ### theorems -/

theorem digest_clean (x : Char) (hx : hex x = false) (d : Text) (h : digestText d = true) : x ∉ d := by
  intro m
  simp only [digestText, Bool.and_eq_true, List.all_eq_true] at h
  have := h.2 x m
  simp [hx] at this

theorem target_no_hash (t : Target) (h : validTarget t = true) : '#' ∉ body t := by
  cases t with
  | object d =>
    have hd := digest_clean '#' (by decide) d h
    simp [body, marker, hd]
  | named who ref path =>
    have a : '#' ∉ join (who.map encode) := by
      refine not_mem_join '#' (by decide) _ (fun p hp => ?_)
      obtain ⟨s, _, rfl⟩ := List.mem_map.mp hp
      exact encode_clean '#' (by simp) s
    have b : '#' ∉ join ((ref :: path).map encode) := by
      refine not_mem_join '#' (by decide) _ (fun p hp => ?_)
      obtain ⟨s, _, rfl⟩ := List.mem_map.mp hp
      exact encode_clean '#' (by simp) s
    simp only [body, List.mem_append, List.mem_cons, not_or]
    exact ⟨a, by decide, b⟩

theorem encode_head_not_at (s : Text) (h : s ≠ []) : ∃ c r, encode s = c :: r ∧ c ≠ '@' := by
  cases s with
  | nil => exact absurd rfl h
  | cons c rest =>
    have := encode_clean '@' (by simp) (c :: rest)
    cases he : encode (c :: rest) with
    | nil =>
      cases hk : code c <;> simp [encode, hk] at he
    | cons d r =>
      refine ⟨d, r, rfl, fun e => this ?_⟩
      simp [he, e]

theorem parseTarget_body (t : Target) (h : validTarget t = true) : parseTarget (body t) = some t := by
  cases t with
  | object d => simp [parseTarget, body, after_append, validTarget] at h ⊢; exact h
  | named who ref path =>
    simp only [validTarget, Bool.and_eq_true, Bool.or_eq_true, beq_iff_eq, List.all_eq_true] at h
    obtain ⟨⟨⟨hl, hw⟩, hr⟩, hp⟩ := h
    have hne : who.map encode ≠ [] := by
      cases who <;> simp at hl ⊢
    have hslash : ∀ (l : List Text), ∀ p ∈ l.map encode, '/' ∉ p := by
      intro l p hp
      obtain ⟨s, _, rfl⟩ := List.mem_map.mp hp
      exact encode_clean '/' (by simp) s
    have hat : '@' ∉ join (who.map encode) := by
      refine not_mem_join '@' (by decide) _ (fun p hp => ?_)
      obtain ⟨s, _, rfl⟩ := List.mem_map.mp hp
      exact encode_clean '@' (by simp) s
    have hmark : after marker (body (.named who ref path)) = none := by
      cases who with
      | nil => simp at hl
      | cons w ws =>
        have hw' : w ≠ [] := by
          have := hw w (by simp)
          intro e
          simp [e, name] at this
        obtain ⟨c, r, he, hc⟩ := encode_head_not_at w hw'
        have : ∃ more, body (.named (w :: ws) ref path) = c :: more := by
          cases ws <;> simp [body, join, he]
        obtain ⟨more, hm⟩ := this
        simp [after, hm, marker, hc]
    unfold parseTarget
    rw [hmark]
    simp only [body]
    rw [cut_some '@' _ _ hat]
    simp only [parseNamed]
    rw [split_join _ hne (hslash who), parts_complete name_plain who hw,
      split_join _ (by simp) (hslash (ref :: path))]
    have hlen : who.length ≤ 2 := by omega
    have href : part name (encode ref) = some ref := by simp [part, decode_encode ref (name_plain ref hr), hr]
    simp [List.map_cons, hlen, href, parts_complete segment_plain path hp]

theorem parseTensor_fragment (n : Option Text) (h : validTensor n = true) :
    parseTensor (n.map (fun x => label ++ encode x)) = some n := by
  cases n with
  | none => rfl
  | some x =>
    simp [validTensor] at h
    simp [parseTensor, after_append, decode_encode x h.2, h.1]

/-- What is printed parses back to the same address. -/
theorem parse_render (a : Address) (h : valid a = true) : parse (render a) = some a := by
  simp only [valid, Bool.and_eq_true] at h
  have hn := target_no_hash a.target h.1
  have hc : cut '#' (body a.target ++ fragment a.tensor)
      = (body a.target, a.tensor.map (fun x => label ++ encode x)) := by
    cases ht : a.tensor with
    | none => simpa [fragment] using cut_none '#' _ hn
    | some x => simpa [fragment] using cut_some '#' (label ++ encode x) _ hn
  simp [parse, render, after_append, parseBody, hc, parseTarget_body a.target h.1, parseTensor_fragment a.tensor h.2]

theorem parseTarget_sound (b : Text) (t : Target) (h : parseTarget b = some t) : body t = b ∧ validTarget t = true := by
  unfold parseTarget at h
  split at h
  · rename_i d hd
    split at h
    · rename_i hk
      simp at h
      subst h
      exact ⟨after_sound hd, hk⟩
    · simp at h
  · split at h
    · rename_i authority tail hc
      unfold parseNamed at h
      split at h
      · rename_i who r p hw hs
        split at h
        · rename_i hl
          split at h
          · rename_i ref path hr hp
            simp at h
            subst h
            have a := parts_sound _ _ hw
            have c := part_sound hr
            have d := parts_sound _ _ hp
            have hb : authority ++ '@' :: tail = b := by
              have := glue_cut '@' b
              rw [hc] at this
              exact this
            have ha : join (who.map encode) = authority := by rw [a.1, join_split]
            have ht : join ((ref :: path).map encode) = tail := by
              rw [List.map_cons, c.1, d.1, ← hs, join_split]
            refine ⟨by simp only [body, ha, ht, hb], ?_⟩
            have hne : who ≠ [] := by
              intro e
              have := a.1
              rw [e] at this
              exact split_ne authority this.symm
            have hlen : who.length = 1 ∨ who.length = 2 := by
              have : who.length ≠ 0 := by simpa using hne
              omega
            simp only [validTarget, Bool.and_eq_true, Bool.or_eq_true, beq_iff_eq, List.all_eq_true]
            exact ⟨⟨⟨hlen, a.2⟩, c.2⟩, d.2⟩
          · simp at h
        · simp at h
      · simp at h
    · simp at h

theorem parseTensor_sound (f : Option Text) (n : Option Text) (h : parseTensor f = some n) :
    f = n.map (fun x => label ++ encode x) ∧ validTensor n = true := by
  unfold parseTensor at h
  split at h
  · simp at h
    subst h
    exact ⟨rfl, rfl⟩
  · rename_i x
    split at h
    · simp at h
    · rename_i rest ha
      split at h
      · rename_i m hm
        split at h
        · simp at h
        · rename_i hne
          simp at h
          subst h
          have e := decode_sound rest.length rest m (Nat.le_refl _) hm
          refine ⟨by simp [e.1, after_sound ha], ?_⟩
          simp [validTensor, hne, e.2]
      · simp at h

/-- An accepted text is the printed form of what it means, so it has no second spelling. -/
theorem render_parse (t : Text) (a : Address) (h : parse t = some a) : render a = t ∧ valid a = true := by
  unfold parse at h
  split at h
  · rename_i rest hr
    unfold parseBody at h
    split at h
    · rename_i target tensor ht hn
      simp at h
      subst h
      have x := parseTarget_sound _ _ ht
      have y := parseTensor_sound _ _ hn
      have g := glue_cut '#' rest
      have : body target ++ fragment tensor = rest := by
        cases tensor with
        | none =>
          have c : cut '#' rest = ((cut '#' rest).1, none) := Prod.ext rfl y.1
          rw [c] at g
          simpa [fragment, glue, x.1] using g
        | some n =>
          have c : cut '#' rest = ((cut '#' rest).1, some (label ++ encode n)) := Prod.ext rfl y.1
          rw [c] at g
          simpa [fragment, glue, x.1] using g
      exact ⟨by simp [render, this, after_sound hr], by simp [valid, x.2, y.2]⟩
    · simp at h
  · simp at h

/-- Two texts that mean the same address are the same text. -/
theorem one_spelling (s t : Text) (a : Address) (hs : parse s = some a) (ht : parse t = some a) : s = t := by
  rw [← (render_parse s a hs).1, ← (render_parse t a ht).1]

/-- No accepted path part is empty, `..`, or holds a separator. -/
theorem names_stay_inside (t : Text) (who : List Text) (ref : Text) (path : List Text) (n : Option Text)
    (h : parse t = some ⟨.named who ref path, n⟩) :
    ∀ p ∈ path, p ≠ [] ∧ p ≠ ['.', '.'] ∧ '/' ∉ p ∧ '\\' ∉ p := by
  intro p hp
  have v := (render_parse t _ h).2
  simp only [valid, validTarget, Bool.and_eq_true, List.all_eq_true] at v
  have := v.1.2 p hp
  simp [segment, name] at this
  exact ⟨this.1.1.1.1.1, this.1.1.1.2, this.2, this.1.1.2⟩

/-! ### a digest is not a key -/

def answer (readable present : Bool) : Bool := readable && present

/-- What a caller who may not read an object is told is what they are told when there is no such object. -/
theorem unreadable_is_missing (present : Bool) : answer false present = answer false false := by simp [answer]

theorem found_needs_right (readable present : Bool) (h : answer readable present = true) : readable = true := by
  simp [answer] at h
  exact h.1

example : parse (render ⟨.named [['p']] ['m'] [['a']], none⟩) = some ⟨.named [['p']] ['m'] [['a']], none⟩ :=
  parse_render _ (by decide)

end AetherVaultFormal.DriverUrl
