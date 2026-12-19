import Std

/-!
# XL430を用いる弾性伝達型の手の力覚装置

参照：docs/design/xl430/README.md、sources.md。既存のMechanism.leanの
Motor → Transmission → Joint → Finger → Handの階層に、制御能力と
出力側の観測可能性を追加した独立に実行できる仕様です。

機械的な順序は
  モーター → 拮抗索 → プーリーβ → リミッタ → SEA入力φ → ばね → 関節q。
φはリミッタの後、qは弾性要素の後で直接読みます。

数値格子：角度 mrad、角速度 mrad/s、トルク µN m、剛性 µN m/mrad。
したがって剛性400は0.4 N m/rad、角度差250は0.25 rad、トルク100000は
0.10 N mです。トルク×角速度の単位はnW、剛性×角度差²の単位はnJです。
この整数格子の式のみを証明します。連続時間の安定性、校正精度、ばね疲労、
摩擦、通信の実時間応答、人体の安全性は証明対象に含めません。

ばねモデルは準静的・線形・減衰なし。物理出力との対応には実測した剛性、
零点、符号、使用範囲が必要です。以下の400や250は設計例で、実測値ではありません。
対応モードの集合は公式仕様の採録であり、接続された現物の識別を代替しません。
-/
namespace XL430

/-! ## 1. モーターが提供する能力 -/

inductive ControlMode where
  | velocity | position | extendedPosition | pwm | current | currentPosition
  deriving DecidableEq, Repr

def ControlMode.code : ControlMode → Nat
  | .velocity => 1
  | .position => 3
  | .extendedPosition => 4
  | .pwm => 16
  | .current => 0
  | .currentPosition => 5

structure MotorModel where
  name : String
  supports : ControlMode → Bool
  measuredCurrent : Bool

def xl430Model : MotorModel :=
  ⟨"XL430-W250-T", fun m => match m with
    | .velocity | .position | .extendedPosition | .pwm => true
    | .current | .currentPosition => false, false⟩

theorem position_control_available : xl430Model.supports .position = true := rfl
theorem current_control_unavailable : xl430Model.supports .current = false := rfl
theorem current_position_unavailable : xl430Model.supports .currentPosition = false := rfl
theorem no_measured_motor_current : xl430Model.measuredCurrent = false := rfl

-- 126番の推定負荷には、測定トルク／測定電流という型を与えません。
structure EstimatedLoad where
  permille : Int

structure MotorUnit where
  model : MotorModel
  busId : Nat
  idRange : busId ≤ 252

/-! ## 2. 弾性伝達と関節を組み合わせて成立する観測 -/

inductive EncoderLocation where
  | absent | beforeLimiter | afterLimiter
  deriving DecidableEq, Repr

structure ElasticTransmission where
  motor : MotorUnit
  inputEncoder : EncoderLocation
  stiffness : Nat
  positiveStiffness : 0 < stiffness
  calibrated : Bool

structure Joint where
  name : String
  directAngle : Bool
  transmission : Option ElasticTransmission

/-- モーターの型番だけでは力を測れません。二つの末端角と校正が必要です。 -/
def Joint.torqueObservable (j : Joint) : Prop :=
  j.directAngle = true ∧ ∃ t, j.transmission = some t ∧
    t.inputEncoder = .afterLimiter ∧ t.calibrated = true

/-- 本設計の位置目標型の外側力制御を使うための追加条件。 -/
def Joint.positionFeedbackReady (j : Joint) : Prop :=
  j.torqueObservable ∧ ∃ t, j.transmission = some t ∧
    t.motor.model.supports .position = true

theorem no_joint_encoder_no_torque (j : Joint) (h : j.directAngle = false) :
    ¬ j.torqueObservable := by
  intro ready
  exact Bool.noConfusion (h.symm.trans ready.1)

theorem before_limiter_is_insufficient (name : String) (direct : Bool)
    (t : ElasticTransmission) (whereIs : t.inputEncoder = .beforeLimiter) :
    ¬ (Joint.mk name direct (some t)).torqueObservable := by
  rintro ⟨_, other, same, location, _⟩
  have eq : t = other := Option.some.inj same
  subst other
  rw [whereIs] at location
  cases location

theorem uncalibrated_is_insufficient (name : String) (direct : Bool)
    (t : ElasticTransmission) (h : t.calibrated = false) :
    ¬ (Joint.mk name direct (some t)).torqueObservable := by
  rintro ⟨_, other, same, _, calibrated⟩
  have eq : t = other := Option.some.inj same
  subst other
  exact Bool.noConfusion (h.symm.trans calibrated)

theorem unavailable_position_mode_blocks_controller (name : String) (direct : Bool)
    (t : ElasticTransmission) (unsupported : t.motor.model.supports .position = false) :
    ¬ (Joint.mk name direct (some t)).positionFeedbackReady := by
  rintro ⟨_, other, same, supported⟩
  have eq : t = other := Option.some.inj same
  subst other
  exact Bool.noConfusion (unsupported.symm.trans supported)

/-- これらは独立な機械座標です。モーターと末端を等しいとは仮定しません。 -/
structure State where
  motor : Int
  beforeLimiter : Int
  input : Int
  joint : Int
  deriving DecidableEq, Repr

def deflection (s : State) : Int := s.input - s.joint
def torque (k : Nat) (s : State) : Int := (k : Int) * deflection s
def twiceEnergy (k : Nat) (s : State) : Int :=
  (k : Int) * deflection s * deflection s

theorem terminal_readings_determine_torque (k : Nat) (s t : State)
    (inputSame : s.input = t.input) (jointSame : s.joint = t.joint) :
    torque k s = torque k t := by
  simp [torque, deflection, inputSame, jointSame]

/-- 同じモーター角でも、関節が動けばばね変形が異なります。 -/
theorem motor_angle_is_not_joint_or_force :
    ∃ s t : State, s.motor = t.motor ∧
      s.joint ≠ t.joint ∧ torque 400 s ≠ torque 400 t := by
  exact ⟨⟨250, 250, 250, 0⟩, ⟨250, 250, 250, 100⟩, by decide⟩

/-- モーター角とqとリミッタ前のβまで同じでも、滑り後のφは異なり得ます。 -/
theorem slipping_limiter_requires_downstream_sensor :
    ∃ s t : State, s.motor = t.motor ∧ s.beforeLimiter = t.beforeLimiter ∧
      s.joint = t.joint ∧ torque 400 s ≠ torque 400 t := by
  exact ⟨⟨250, 250, 250, 0⟩, ⟨250, 250, 100, 0⟩, by decide⟩

/-- 両端の仕事率差はばね変位の仕事率。散逸・慣性を含まない式です。 -/
theorem spring_power_balance (k : Nat) (s : State) (inputSpeed jointSpeed : Int) :
    torque k s * (inputSpeed - jointSpeed) =
      torque k s * inputSpeed - torque k s * jointSpeed := by
  exact Int.mul_sub _ _ _

/-- 標本間の変位増分にも二次のエネルギー項が残ります。2Eの単位はnJです。
    この等式だけから、離散制御器の受動性は導けません。 -/
theorem exact_spring_energy_increment (k : Nat) (e increment : Int) :
    (k : Int) * (e + increment) * (e + increment) - (k : Int) * e * e =
      2 * ((k : Int) * e * increment) + (k : Int) * increment * increment := by
  have mixed : (k : Int) * increment * e = (k : Int) * e * increment := by
    rw [Int.mul_assoc, Int.mul_comm increment e, ← Int.mul_assoc]
  simp only [Int.mul_add, Int.add_mul]
  rw [mixed]
  omega

example : torque 400 ⟨0, 0, 250, 0⟩ = 100000 := by decide
-- 2E = 25,000,000 nJ、従ってE = 0.0125 J。
example : twiceEnergy 400 ⟨0, 0, 250, 0⟩ = 25000000 := by decide

/-! ## 3. 左右の生値ではなく、校正済みの解剖学的座標を一致させる -/

inductive Direction where
  | positive | negative
  deriving DecidableEq, Repr

def Direction.act : Direction → Int → Int
  | .positive, value => value
  | .negative, value => -value

def Direction.flip : Direction → Direction
  | .positive => .negative
  | .negative => .positive

def calibratedAngle (zero raw : Int) (direction : Direction) : Int :=
  direction.act (raw - zero)

/-- 左右の零点は異なってよいものとします。 -/
def mirroredRaw (leftZero rightZero raw : Int) : Int :=
  rightZero - (raw - leftZero)

theorem local_coordinate_preserved (leftZero rightZero raw : Int) (d : Direction) :
    calibratedAngle rightZero (mirroredRaw leftZero rightZero raw) d.flip =
      calibratedAngle leftZero raw d := by
  cases d <;> simp only [calibratedAngle, mirroredRaw, Direction.flip, Direction.act]
  all_goals omega

theorem raw_reflection_twice (leftZero rightZero raw : Int) :
    mirroredRaw rightZero leftZero (mirroredRaw leftZero rightZero raw) = raw := by
  unfold mirroredRaw
  omega

theorem reflected_terminal_torque (k : Nat) (zi zj ri rj : Int)
    (wi wj : Int) (di dj : Direction) :
    (k : Int) *
      (calibratedAngle wi (mirroredRaw zi wi ri) di.flip -
       calibratedAngle wj (mirroredRaw zj wj rj) dj.flip) =
    (k : Int) * (calibratedAngle zi ri di - calibratedAngle zj rj dj) := by
  rw [local_coordinate_preserved, local_coordinate_preserved]

/-- 左右の校正で変形が一致し、同じ剛性を用いるなら2Eも一致します。
    実機の校正精度は仮定せず、校正済み座標の一致を明示的な前提にします。 -/
theorem reflected_spring_energy (k : Nat) (s t : State)
    (sameDeflection : deflection s = deflection t) :
    twiceEnergy k s = twiceEnergy k t := by
  simp only [twiceEnergy, sameDeflection]

theorem reflected_joint_power (k : Nat) (s t : State) (v w : Int)
    (inputSame : s.input = t.input) (jointSame : s.joint = t.joint)
    (speedSame : v = w) : torque k s * v = torque k t * w := by
  rw [terminal_readings_determine_torque k s t inputSame jointSame, speedSame]

-- 鏡像の形状だけでは不足します。ばねの剛性も対応している必要があります。
theorem different_stiffness_breaks_response :
    torque 400 ⟨0, 0, 250, 0⟩ ≠ torque 200 ⟨0, 0, 250, 0⟩ := by decide

/-! ## 4. 指と手への構成。観測できることと、力を実現できることは別です。 -/

structure Finger where
  chain : List Joint
  padAttached : Bool
  anchored : Bool

/-- 構造上、反力の閉ループ化を開始できる条件。実現力・安定性の認証ではありません。 -/
def Finger.feedbackReady (f : Finger) : Prop :=
  f.padAttached = true ∧ f.anchored = true ∧
    ∃ j ∈ f.chain, j.positionFeedbackReady

structure Hand (ι : Type) where
  finger : ι → Finger
  active : List ι

def Hand.feedbackReady {ι : Type} (h : Hand ι) : Prop :=
  ∃ i ∈ h.active, (h.finger i).feedbackReady

def Hand.select {ι : Type} (h : Hand ι) (ids : List ι) : Hand ι :=
  {h with active := ids}

theorem retained_finger_structure {ι : Type} (h : Hand ι) (ids : List ι) (i : ι) :
    (h.select ids).finger i = h.finger i := rfl

theorem empty_hand_has_no_feedback {ι : Type} (h : Hand ι) :
    ¬ (h.select []).feedbackReady := by
  simp [Hand.feedbackReady, Hand.select]

theorem retained_feedback {ι : Type} (h : Hand ι) (ids : List ι) (i : ι)
    (member : i ∈ ids) (ready : (h.finger i).feedbackReady) :
    (h.select ids).feedbackReady := by
  exact ⟨i, member, ready⟩

/-- 元の外付けセンサ群に、各駆動関節のqとφを追加します。 -/
def externalSensorCount (originalSensors drivenJoints : Nat) : Nat :=
  originalSensors + 2 * drivenJoints

example : externalSensorCount 16 5 = 26 := by decide
-- 親指4個＋薬指3個の既存センサ。関節角9個とφ2個で外付け11個。
example : externalSensorCount 7 2 = 11 := by decide

/-! ## 5. 指令の制限と物理出力の保証を分ける -/

structure Gate where
  armed : Bool
  calibrated : Bool
  sensorsFresh : Bool
  targetFresh : Bool
  hardwareHealthy : Bool
  deriving Repr

def Gate.ready (g : Gate) : Bool :=
  g.armed && g.calibrated && g.sensorsFresh && g.targetFresh && g.hardwareHealthy

def clamp (cap : Nat) (requested : Int) : Int :=
  max (-(cap : Int)) (min (cap : Int) requested)

def command (g : Gate) (cap : Nat) (requested : Int) : Int :=
  if g.ready then clamp cap requested else 0

theorem clamp_bounds (cap : Nat) (x : Int) :
    -(cap : Int) ≤ clamp cap x ∧ clamp cap x ≤ (cap : Int) := by
  unfold clamp
  omega

theorem command_bounds (g : Gate) (cap : Nat) (requested : Int) :
    -(cap : Int) ≤ command g cap requested ∧ command g cap requested ≤ (cap : Int) := by
  unfold command
  split
  · exact clamp_bounds cap requested
  · omega

theorem stale_target_disables_command (g : Gate) (cap : Nat) (x : Int)
    (stale : g.targetFresh = false) : command g cap x = 0 := by
  simp [command, Gate.ready, stale]

theorem uncalibrated_disables_command (g : Gate) (cap : Nat) (x : Int)
    (uncalibrated : g.calibrated = false) : command g cap x = 0 := by
  simp [command, Gate.ready, uncalibrated]

theorem stale_sensors_disable_command (g : Gate) (cap : Nat) (x : Int)
    (stale : g.sensorsFresh = false) : command g cap x = 0 := by
  simp [command, Gate.ready, stale]

/-- 物理量との誤差に上下界が実測で与えられたときだけ、物理上界を導けます。 -/
theorem physical_bound_requires_tracking (g : Gate) (cap tolerance : Nat)
    (requested actual : Int)
    (lower : -(tolerance : Int) ≤ actual - command g cap requested)
    (upper : actual - command g cap requested ≤ (tolerance : Int)) :
    -((cap : Int) + tolerance) ≤ actual ∧ actual ≤ (cap : Int) + tolerance := by
  have bounds := command_bounds g cap requested
  omega

def disabled : Gate := ⟨false, true, true, true, true⟩

/-- 零指令と非零の蓄積エネルギーは同時に成立します。解除試験の代替にはなりません。 -/
theorem zero_command_can_leave_spring_load :
    command disabled 30000 0 = 0 ∧
    torque 400 ⟨0, 0, 250, 0⟩ = 100000 ∧
    0 < twiceEnergy 400 ⟨0, 0, 250, 0⟩ := by decide

/-! ## 6. ソフト範囲と機械ストロークの順序 -/

/-- リミッタの上振れと剛性の下振れを別入力にします。積の単位はµN m。 -/
def strokeCoversLimiter (minimumStiffness mechanicalStroke maximumSlip : Nat) : Prop :=
  maximumSlip < minimumStiffness * mechanicalStroke

-- 0.12 N mの設定値そのものではなく、上限0.14 N m、下限剛性0.36を用いる例。
example : strokeCoversLimiter 360 450 140000 := by
  unfold strokeCoversLimiter
  decide
-- 運転範囲0.25radを機械ストロークにすると、この条件を満たしません。
example : ¬ strokeCoversLimiter 360 250 140000 := by
  unfold strokeCoversLimiter
  decide

#print axioms terminal_readings_determine_torque
#print axioms local_coordinate_preserved
#print axioms reflected_spring_energy
#print axioms command_bounds
#print axioms physical_bound_requires_tracking
#print axioms motor_angle_is_not_joint_or_force

end XL430
