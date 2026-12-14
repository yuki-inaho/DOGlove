import Std

/-!
# 手に触覚を返す機構の離散仕様
図1〜3の構造を基準にした一姿勢・一法線の局所モデル。
長さ mm、力 mN、トルク µN m、角速度 rad/s。整数格子でのみ等式を主張する。
一般の連成行列のうち、各軸に独立な駆動を付ける場合を扱う。
軸の順序は掌から先端へ。荷重経路と接触の有無は設計側が検査する前提。
-/
namespace Mechanism

inductive Sensor where
  | none | direct | shaft
  deriving DecidableEq, Repr

structure Motor where
  name : String
  limit : Nat  -- 使用条件での出力軸上限。停止トルクを代入しない。
  deriving Repr

structure Transmission where
  motor : Motor
  shaftRadius : Nat
  jointRadius : Nat
  efficiency : Nat  -- 千分率
  valid : 0 < shaftRadius ∧ 0 < jointRadius ∧ 0 < efficiency ∧ efficiency ≤ 1000

/-- C = η G L。トルクの小数部を切り捨てる。 -/
def Transmission.cap (d : Transmission) : Nat :=
  d.motor.limit * d.jointRadius * d.efficiency / (d.shaftRadius * 1000)

structure Joint where
  name : String
  sensor : Sensor
  drive : Option Transmission
  arm : Int -- nᵀ J の当該列。符号を含む。

def Joint.cap (j : Joint) : Nat :=
  match j.drive with
  | some d => d.cap
  | none => 0

/-- 軸角の読取経路。軸センサ経由の場合は伝達部があり、滑りがないと仮定。 -/
def Joint.readable (j : Joint) : Prop :=
  j.sensor = .direct ∨ (j.sensor = .shaft ∧ j.drive.isSome = true)

/-- 法線抵抗 F に対応する一般化力。 -/
def Joint.demand (j : Joint) (F : Nat) : Int := -(F : Int) * j.arm

def Joint.canSupply (j : Joint) (F : Nat) : Prop :=
  (j.demand F).natAbs ≤ j.cap

theorem passive_obstruction (j : Joint) (F : Nat) (p : j.drive = none)
    (nonzero : j.demand F ≠ 0) : ¬ j.canSupply F := by
  unfold Joint.canSupply
  simp [Joint.cap, p, nonzero]

structure Finger where
  chain : List Joint
  pad : Bool       -- 指腹との機械的結合
  anchored : Bool  -- 支持部までの荷重経路
  vibrator : Bool

def Finger.tracked (f : Finger) : Prop :=
  f.chain ≠ [] ∧ ∀ j ∈ f.chain, j.readable

def Finger.tactile (f : Finger) : Prop := f.pad = true ∧ f.vibrator = true

/-- 全軸自由での静的な一法線要求。腕長が全て零の退化姿勢は除く。 -/
def Finger.renders (f : Finger) (F : Nat) : Prop :=
  f.pad = true ∧ f.anchored = true ∧ 0 < F ∧
  (∃ j ∈ f.chain, j.arm ≠ 0) ∧ ∀ j ∈ f.chain, j.canSupply F

theorem free_axis_blocks (f : Finger) (F : Nat) (j : Joint) (mem : j ∈ f.chain)
    (p : j.drive = none) (nz : j.demand F ≠ 0) : ¬ f.renders F := by
  intro h
  exact passive_obstruction j F p nz (h.2.2.2.2 j mem)

theorem no_anchor (f : Finger) (F : Nat) (a : f.anchored = false) :
    ¬ f.renders F := by
  intro h
  exact Bool.noConfusion (a.symm.trans h.2.1)

/-- 軸とその角速度を対にして、鎖の長さに依らず仮想仕事を比較する。 -/
def speed : List (Joint × Int) → Int
  | [] => 0
  | (j, v) :: rest => j.arm * v + speed rest

def power (F : Nat) : List (Joint × Int) → Int
  | [] => 0
  | (j, v) :: rest => j.demand F * v + power F rest

theorem virtual_work (F : Nat) (xs : List (Joint × Int)) :
    power F xs = -(F : Int) * speed xs := by
  induction xs with
  | nil => simp [power, speed]
  | cons pair rest ih =>
    rcases pair with ⟨j, v⟩
    simp only [power, speed, ih, Joint.demand, Int.mul_add, Int.mul_assoc]

/-- 物理IDの型を固定しない。実装時は有限のID型を使う。 -/
structure Hand (ι : Type) where
  finger : ι → Finger
  enabled : ι → Bool
  commonPalm : Bool

variable {ι : Type}

def Hand.haptic (h : Hand ι) : Prop :=
  ∃ i, h.enabled i = true ∧ ((h.finger i).tactile ∨
    ∃ F, (h.finger i).renders F)

/-- 同一の掌で二つの異なる接点に逆向きの局所法線をとる。
    同じ大きさを返すための構造的条件。物体の安定把持までは主張しない。 -/
def Hand.pair (h : Hand ι) (i k : ι) (F : Nat) : Prop :=
  h.commonPalm = true ∧ i ≠ k ∧ h.enabled i = true ∧ h.enabled k = true ∧
  (h.finger i).renders F ∧ (h.finger k).renders F

theorem pair_implies_haptic (h : Hand ι) (i k : ι) (F : Nat) (p : h.pair i k F) :
    h.haptic := by
  exact ⟨i, p.2.2.1, Or.inr ⟨F, p.2.2.2.2.1⟩⟩

theorem one_contact_insufficient (h : Hand ι) (i : ι) (F : Nat) :
    ¬ h.pair i i F := fun p => p.2.1 rfl

theorem deleted_contact (h : Hand ι) (i k : ι) (F : Nat) (off : h.enabled k = false) :
    ¬ h.pair i k F := by
  intro p
  exact Bool.noConfusion (off.symm.trans p.2.2.2.1)

theorem greater_budget (a b : Joint) (F : Nat) (same : a.arm = b.arm)
    (more : a.cap ≤ b.cap) (ok : a.canSupply F) : b.canSupply F := by
  unfold Joint.canSupply Joint.demand at ok ⊢
  rw [← same]
  exact Nat.le_trans ok more

/-! 例。8 mm等径、低減係数0.8。機種と指の構造を分離する。 -/
def equalPulleys (m : Motor) : Transmission := ⟨m, 8, 8, 800, by decide⟩
def baseJoint (m : Motor) (a : Int) : Joint :=
  ⟨"bend_3", .shaft, some (equalPulleys m), a⟩
def passive (name : String) (a : Int) : Joint := ⟨name, .direct, none, a⟩

def dogFinger (thumb : Bool) (m : Motor) (arms : String → Int) : Finger :=
  let extra := if thumb then [passive "mcp" (arms "mcp")] else []
  ⟨extra ++ [passive "split" (arms "split"), baseJoint m (arms "bend_3"),
    passive "bend_2" (arms "bend_2"), passive "bend_1" (arms "bend_1")],
    true, true, true⟩

def original (motors : Fin 5 → Motor) (arms : Fin 5 → String → Int) : Hand (Fin 5) :=
  ⟨fun i => dogFinger (i == 0) (motors i) (arms i), fun _ => true, true⟩

def axes (h : Hand (Fin 5)) : Nat :=
  (List.finRange 5).map (fun i => (h.finger i).chain.length) |>.sum

theorem twenty_one (motors : Fin 5 → Motor) (arms : Fin 5 → String → Int) :
    axes (original motors arms) = 21 := by rfl

def standard : Motor := ⟨"A", 100000⟩
def smaller : Motor := ⟨"B", 50000⟩

-- 根元だけを動かす治具。457 mN と 458 mN の境界を独立に検査。
example : (baseJoint standard (-175)).canSupply 457 := by
  unfold Joint.canSupply
  decide
example : ¬ (baseJoint standard (-175)).canSupply 458 := by
  unfold Joint.canSupply
  decide
example : ¬ (baseJoint smaller (-175)).canSupply 457 := by
  unfold Joint.canSupply
  decide

def buzz : Finger := ⟨[], true, false, true⟩
example : buzz.tactile ∧ ∀ F, ¬ buzz.renders F :=
  ⟨⟨rfl, rfl⟩, fun F => no_anchor buzz F rfl⟩

def reader : Finger := ⟨[passive "bend_2" 105], true, true, false⟩
example : reader.tracked ∧ ¬ reader.renders 100 := by
  constructor
  · simp [Finger.tracked, reader, Joint.readable, passive]
  · exact free_axis_blocks reader 100 (passive "bend_2" 105) (by simp [reader]) rfl (by decide)

#print axioms virtual_work
#print axioms free_axis_blocks
#print axioms twenty_one

/-- 二つの一軸治具で局所法線に沿った対向抵抗を検査する。
    0番側を固定し、1番側だけを交換する。 -/
def rig (m : Motor) : Finger := ⟨[baseJoint m (-175)], true, true, false⟩
def two (m : Motor) : Hand (Fin 2) :=
  ⟨fun i => if i == 0 then rig standard else rig m, fun _ => true, true⟩

theorem standard_renders : (rig standard).renders 400 := by
  simp [Finger.renders, rig, baseJoint, Joint.canSupply, Joint.demand, Joint.cap,
    Transmission.cap, equalPulleys, standard]

theorem balanced_pair : (two standard).pair 0 1 400 :=
  ⟨rfl, by decide, rfl, rfl, standard_renders, standard_renders⟩

theorem replaced_motor_breaks_pair : ¬ (two smaller).pair 0 1 400 := by
  intro paired
  have right : (rig smaller).renders 400 := paired.2.2.2.2.2
  have impossible : ¬ (baseJoint smaller (-175)).canSupply 400 := by
    unfold Joint.canSupply
    decide
  exact impossible (right.2.2.2.2 (baseJoint smaller (-175)) (by simp [rig]))

/-- 同一直線上の等大反対力。共通座標の速度差が接点間距離の変化率。 -/
theorem squeeze_power (F left right : Int) :
    F * left + (-F) * right = -(F * (right - left)) := by
  rw [Int.mul_sub, Int.neg_sub, Int.neg_mul, Int.sub_eq_add_neg]

#print axioms balanced_pair
#print axioms replaced_motor_breaks_pair
end Mechanism

/-! 鏡映 S = diag(1,-1,1)。軸性ベクトルは det(S) S で変換する。
    符号の代数のみを扱い、実際の幾何は MuJoCo で独立に検査する。 -/
namespace Reflection

structure V where
  x : Int
  y : Int
  z : Int

def polar (v : V) : V := ⟨v.x, -v.y, v.z⟩
def axial (v : V) : V := ⟨-v.x, v.y, -v.z⟩
def dot (a b : V) := a.x*b.x + a.y*b.y + a.z*b.z
def cross (a b : V) : V :=
  ⟨a.y*b.z - a.z*b.y, a.z*b.x - a.x*b.z, a.x*b.y - a.y*b.x⟩

theorem polar_twice (v : V) : polar (polar v) = v := by simp [polar]
theorem axial_twice (v : V) : axial (axial v) = v := by simp [axial]
theorem same_power (force velocity : V) :
    dot (polar force) (polar velocity) = dot force velocity := by
  simp [polar, dot, Int.neg_mul, Int.mul_neg]

theorem same_column (axis radius : V) :
    cross (axial axis) (polar radius) = polar (cross axis radius) := by
  simp [cross, axial, polar, Int.neg_mul, Int.mul_neg]
  <;> omega

theorem same_arm (normal axis radius : V) :
    dot (polar normal) (cross (axial axis) (polar radius)) =
    dot normal (cross axis radius) := by
  rw [same_column, same_power]

-- 誤実装。軸を位置と同じ規則で鏡映すると、接線方向が逆になる。
example : cross (polar ⟨0, 0, 1⟩) (polar ⟨1, 0, 0⟩) ≠
    polar (cross ⟨0, 0, 1⟩ ⟨1, 0, 0⟩) := by
  intro h
  have bad : (1 : Int) = -1 := congrArg V.y h
  omega

#print axioms same_arm
end Reflection
