import Std

/-! Discrete specification, independent of the hardware bus.
    Distances in µm, velocity in µm/s, integer K in N/m and B in N·s/m.
    Forces and capacity are in µN. No floating point rounding is modeled. -/
namespace Glove

inductive Mode where
  | off | ready | fault
  deriving DecidableEq, Repr

/-- Reset with healthy inputs returns to off. Arming is a separate event. -/
def advance (m : Mode) (healthy reset arm : Bool) : Mode :=
  if !healthy then .fault
  else if reset then .off
  else if m == .fault then .fault
  else if arm then .ready else m

structure Sample where
  x : Int
  v : Int
  K : Nat
  B : Nat
  cap : Nat

def force (m : Mode) (s : Sample) : Nat :=
  if m = .ready ∧ 0 < s.x then
    min s.cap (s.K * s.x + s.B * s.v : Int).toNat
  else 0

theorem bounded (m : Mode) (s : Sample) : force m s ≤ s.cap := by
  unfold force
  split
  · exact Nat.min_le_left _ _
  · exact Nat.zero_le _

theorem outside (m : Mode) (s : Sample) (hx : s.x ≤ 0) : force m s = 0 := by
  simp [force, Int.not_lt.mpr hx]

theorem no_pull (m : Mode) (s : Sample)
    (h : (s.K * s.x + s.B * s.v : Int) ≤ 0) : force m s = 0 := by
  have hz : (s.K * s.x + s.B * s.v : Int).toNat = 0 := by omega
  simp [force, hz]

theorem invalid_stops (m : Mode) (reset arm : Bool) (s : Sample) :
    force (advance m false reset arm) s = 0 := by
  simp [advance, force]

theorem latched (healthy arm : Bool) :
    advance .fault healthy false arm = .fault := by
  cases healthy <;> rfl

theorem reset_disarms (m : Mode) (arm : Bool) :
    advance m true true arm = .off := by rfl

/-- A subset is a mask over physical identities, never a new numbering. -/
abbrev Finger := Fin 5

def output (active : Finger → Bool) (m : Mode) (samples : Finger → Sample)
    (i : Finger) : Nat :=
  if active i then force m (samples i) else 0

theorem removed (a : Finger → Bool) (m : Mode) (s : Finger → Sample)
    (i : Finger) (h : a i = false) : output a m s i = 0 := by
  simp [output, h]

theorem retained (a b : Finger → Bool) (m : Mode) (s t : Finger → Sample)
    (i : Finger) (ha : a i = b i) (hs : s i = t i) :
    output a m s i = output b m t i := by
  simp [output, ha, hs]

theorem more_capacity (m : Mode) (s : Sample) (c : Nat) (h : s.cap ≤ c) :
    force m s ≤ force m {s with cap := c} := by
  unfold force
  simp only
  split <;> omega

example : force .ready ⟨2000, 100000, 500, 2, 1600000⟩ = 1200000 := by decide
example : force .ready ⟨2000, 100000, 500, 2, 800000⟩ = 800000 := by decide
example : force .ready ⟨2000, -1000000, 500, 2, 1600000⟩ = 0 := by decide

#print axioms bounded
#print axioms no_pull
#print axioms retained
#print axioms more_capacity
/-- Decision on one firmware scan after reception, before counter reload.
    A counter expiration can start another pulse without a new packet. -/
inductive Pulse where
  | stop | play | wait
  deriving DecidableEq, Repr

def scan (wave ticks : Nat) : Pulse :=
  if 0 < wave ∧ wave < 124 then
    if ticks = 0 then .play else .wait
  else .stop

theorem stop_code (ticks : Nat) : scan 222 ticks = .stop := by
  simp [scan]

theorem restart (wave : Nat) (h : 1 ≤ wave ∧ wave ≤ 123) :
    scan wave 0 = .play := by
  have h' : 0 < wave ∧ wave < 124 := by omega
  simp [scan, h']

end Glove
