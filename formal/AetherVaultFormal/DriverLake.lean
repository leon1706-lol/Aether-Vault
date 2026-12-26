/-!
# `av_driver.rules.lake`: data that is not in a repository
-/

namespace AetherVaultFormal.DriverLake

def mayServe (pinned now : String) : Bool := pinned == now

def mayUpload (seen current : Option String) : Bool := seen == current

def recordHolds (recorded : Option String) (got : String) : Bool := recorded == none || recorded == some got

/-- What the conflict copy of a name is made of: the parts before and after the inserted marker. -/
def conflictParts (folder stem suffix stamp : String) (dotted : Bool) : String :=
  if dotted then folder ++ stem ++ ".conflict-" ++ stamp ++ "." ++ suffix
  else folder ++ stem ++ ".conflict-" ++ stamp

/-- Only the listed version is served. -/
theorem serves_only_the_pinned_version (pinned now : String) : mayServe pinned now = true ↔ pinned = now := by
  simp [mayServe]

/-- A write never replaces a version that was not seen. -/
theorem never_overwrites_an_unseen_version (seen current : Option String) (h : mayUpload seen current = true) :
    current = seen := by
  simp [mayUpload] at h
  exact h.symm

/-- A new file is only written where nothing is. -/
theorem a_new_file_replaces_nothing (current : Option String) (h : mayUpload none current = true) : current = none :=
  never_overwrites_an_unseen_version none current h

/-- Once a hash is recorded, other content is refused. -/
theorem a_recorded_hash_is_kept (recorded got : String) (h : recordHolds (some recorded) got = true) : got = recorded := by
  simp [recordHolds] at h
  exact h.symm

/-- The conflict copy is never the file itself. -/
theorem a_conflict_copy_is_longer (folder stem suffix stamp : String) :
    (conflictParts folder stem suffix stamp true).length > (folder ++ stem ++ "." ++ suffix).length := by
  have h : ".conflict-".length = 10 := by decide
  simp only [conflictParts, ite_true, String.length_append, h]
  omega

example : mayUpload (some "1") (some "1") = true := by decide

end AetherVaultFormal.DriverLake
