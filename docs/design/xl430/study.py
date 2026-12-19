"""Reusable, offline XL430 / distal rotational-spring design study.

All physical quantities use SI units. ``angle_ratio = phi/theta = r_m/r_j``;
its reciprocal is the ideal torque ratio. Values in config.json are design
examples, not hardware calibration, measured bandwidth, or safety guarantees.
There is deliberately no serial, SDK, socket, or hardware connection code.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

HERE = Path(__file__).resolve().parent
TAU = 2.0 * math.pi


def finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def positive(value: float, name: str) -> float:
    result = finite(value, name)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def clamp(value: float, lower: float, upper: float) -> float:
    return min(upper, max(lower, value))


@dataclass(frozen=True)
class Motor:
    model: str
    supported_modes: tuple[int, ...]
    selected_mode: int
    position_counts_per_turn: int
    command_speed_limit_rad_s: float
    position_lag_s: float
    lag_basis: str

    def __post_init__(self) -> None:
        if self.selected_mode not in self.supported_modes:
            raise ValueError(f"{self.model}: unsupported operating mode {self.selected_mode}")
        if self.selected_mode != 3:
            raise ValueError("This position-goal study implements only operating mode 3")
        if self.position_counts_per_turn < 2:
            raise ValueError("Position resolution must be at least two counts")
        positive(self.command_speed_limit_rad_s, "command_speed_limit_rad_s")
        positive(self.position_lag_s, "position_lag_s")


@dataclass(frozen=True)
class Finger:
    name: str
    physical_id: int
    bus_id: int
    joint_count: int
    motor: Motor
    motor_radius_m: float
    joint_radius_m: float
    forward_efficiency_assumption: float
    spring_nm_rad: float
    spring_fractional_tolerance: float
    spring_soft_limit_rad: float
    spring_mechanical_limit_rad: float
    slip_nominal_nm: float
    slip_tolerance_nm: float
    torque_command_limit_nm: float
    initial_test_torque_nm: float
    demo_torque_limit_nm: float
    torque_slew_nm_s: float
    q_min_rad: float
    q_max_rad: float
    q_speed_limit_rad_s: float
    force_loop_gain_s_inv: float
    freshness_limit_s: float
    motor_zero_rad: float
    motor_sign: int
    mirror_motor_sign: int
    joint_sensor_sign: int
    mirror_joint_sensor_sign: int
    input_sensor_sign: int
    mirror_input_sensor_sign: int
    joint_zero_rad: float
    input_zero_rad: float
    measurement: str
    equivalent_arm_m: float | None

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ValueError("Each finger must have a nonempty name")
        if isinstance(self.physical_id, bool) or not isinstance(self.physical_id, int) or self.physical_id < 0:
            raise ValueError("physical_id must be a nonnegative integer")
        if not isinstance(self.bus_id, int) or not 0 <= self.bus_id <= 252:
            raise ValueError("bus_id must be an individual Protocol 2.0 ID")
        if not isinstance(self.joint_count, int) or self.joint_count < 1:
            raise ValueError("joint_count must be positive")
        positive_fields = (
            "motor_radius_m", "joint_radius_m", "spring_nm_rad",
            "spring_soft_limit_rad", "spring_mechanical_limit_rad",
            "slip_nominal_nm", "torque_command_limit_nm", "initial_test_torque_nm",
            "demo_torque_limit_nm", "torque_slew_nm_s", "q_speed_limit_rad_s",
            "force_loop_gain_s_inv", "freshness_limit_s",
        )
        for key in positive_fields:
            positive(getattr(self, key), key)
        for key in ("q_min_rad", "q_max_rad", "motor_zero_rad", "joint_zero_rad", "input_zero_rad"):
            finite(getattr(self, key), key)
        if not 0 < finite(self.forward_efficiency_assumption, "efficiency") <= 1:
            raise ValueError("Efficiency assumption must be in (0, 1]")
        if not 0 <= finite(self.spring_fractional_tolerance, "spring tolerance") < 1:
            raise ValueError("Spring fractional tolerance must be in [0, 1)")
        if not 0 <= finite(self.slip_tolerance_nm, "slip tolerance") < self.slip_nominal_nm:
            raise ValueError("Slip tolerance must be nonnegative and less than nominal")
        if self.q_min_rad >= self.q_max_rad:
            raise ValueError("q_min_rad must be less than q_max_rad")
        for key in ("motor_sign", "mirror_motor_sign", "joint_sensor_sign", "mirror_joint_sensor_sign", "input_sensor_sign", "mirror_input_sensor_sign"):
            if getattr(self, key) not in (-1, 1):
                raise ValueError(f"{key} must be +1 or -1")
        if self.measurement != "distal_rotational_spring":
            raise ValueError("Force study requires distal spring sensing; Present Load is not torque sensing")
        if self.equivalent_arm_m is not None:
            positive(self.equivalent_arm_m, "equivalent_arm_m")
        if self.torque_command_limit_nm > self.spring_nm_rad * self.spring_soft_limit_rad + 1e-12:
            raise ValueError("Torque target exceeds nominal spring soft envelope")
        if max(self.demo_torque_limit_nm, self.initial_test_torque_nm) > self.torque_command_limit_nm:
            raise ValueError("Demo and initial torque must fit the design command limit")
        if self.slip_max_nm / self.spring_min_nm_rad >= self.spring_mechanical_limit_rad:
            raise ValueError("Worst static slip angle does not fit the mechanical elastic range")
        if self.spring_soft_limit_rad >= self.spring_mechanical_limit_rad:
            raise ValueError("Soft range must be smaller than the elastic mechanical range")
        # Mode 3 is single-turn: validate the entire signed, zero-shifted range.
        for mirrored in (False, True):
            for theta in self.canonical_motor_bounds:
                raw = self.motor_zero_rad + self.motor_polarity(mirrored) * theta
                if not 0 <= raw <= TAU * (self.motor.position_counts_per_turn - 1) / self.motor.position_counts_per_turn:
                    raise ValueError("Requested motor excursion does not fit calibrated mode-3 position range")

    @property
    def angle_ratio(self) -> float:
        return self.motor_radius_m / self.joint_radius_m

    @property
    def torque_ratio(self) -> float:
        return 1.0 / self.angle_ratio

    @property
    def spring_min_nm_rad(self) -> float:
        return self.spring_nm_rad * (1.0 - self.spring_fractional_tolerance)

    @property
    def slip_max_nm(self) -> float:
        return self.slip_nominal_nm + self.slip_tolerance_nm

    @property
    def canonical_motor_bounds(self) -> tuple[float, float]:
        return (
            (self.q_min_rad - self.spring_soft_limit_rad) / self.angle_ratio,
            (self.q_max_rad + self.spring_soft_limit_rad) / self.angle_ratio,
        )

    def motor_polarity(self, mirrored: bool) -> int:
        return self.mirror_motor_sign if mirrored else self.motor_sign


@dataclass(frozen=True)
class Design:
    fingers: tuple[Finger, ...]
    simulation: dict
    basis: str

    def select(self, names: Iterable[str] | None = None) -> tuple[Finger, ...]:
        if names is None:
            return self.fingers
        requested = tuple(names)
        if not requested or len(requested) != len(set(requested)):
            raise ValueError("Select at least one unique finger name")
        present = {finger.name for finger in self.fingers}
        unknown = set(requested) - present
        if unknown:
            raise ValueError(f"Unknown finger names: {sorted(unknown)}")
        # Physical configuration order, never a renumbered array index.
        return tuple(f for f in self.fingers if f.name in requested)


def load_design(path: Path = HERE / "config.json") -> Design:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != "doglove-xl430-study/1":
        raise ValueError("Unsupported configuration schema")
    if data.get("basis") != "synthetic_design_example_not_hardware_calibration":
        raise ValueError("This study accepts only explicitly synthetic configurations")
    motors = {
        key: Motor(**{**value, "supported_modes": tuple(value["supported_modes"])})
        for key, value in data["motors"].items()
    }
    fingers = []
    for entry in data["fingers"]:
        fields = {**data["defaults"], **entry}
        motor_key = fields["motor"]
        if motor_key not in motors:
            raise ValueError(f"Unknown motor profile: {motor_key}")
        fields["motor"] = motors[motor_key]
        fingers.append(Finger(**fields))
    if not fingers:
        raise ValueError("At least one finger is required")
    for attribute in ("name", "physical_id", "bus_id"):
        values = [getattr(finger, attribute) for finger in fingers]
        if len(values) != len(set(values)):
            raise ValueError(f"Duplicate {attribute}")
    simulation = data["simulation"]
    hz = simulation["integration_hz"]
    for name in ("controller_hz", "output_hz"):
        rate = simulation[name]
        if not isinstance(hz, int) or not isinstance(rate, int) or rate <= 0 or hz % rate or hz < rate:
            raise ValueError("Integration frequency must be an integer multiple of control and output frequencies")
    for field in ("duration_s", "wall_stiffness_nm_rad", "wall_damping_nm_s_rad", "sensor_fault_start_s"):
        positive(simulation[field], field)
    if simulation["duration_s"] < 14:
        raise ValueError("The defined motion and fault scenario requires at least 14 seconds")
    if simulation["fault_mechanics"] != "frozen_motor_shaft_counterexample":
        raise ValueError("Unknown synthetic fault mechanics")
    return Design(tuple(fingers), simulation, data["basis"])


def envelope(finger: Finger) -> dict[str, float | str | int | None]:
    """Static sizing and a simultaneous motion/torque-rate design requirement."""
    low, high = finger.canonical_motor_bounds
    worst_angle = finger.slip_max_nm / finger.spring_min_nm_rad
    torque = finger.torque_command_limit_nm
    return {
        "name": finger.name,
        "physical_id": finger.physical_id,
        "bus_id": finger.bus_id,
        "motor": finger.motor.model,
        "angle_ratio_phi_per_theta": finger.angle_ratio,
        "ideal_torque_ratio": finger.torque_ratio,
        "motor_excursion_rad": high - low,
        "motor_excursion_deg": math.degrees(high - low),
        "single_cable_excursion_m": finger.motor_radius_m * (high - low),
        "required_motor_torque_nm_assuming_efficiency": finger.angle_ratio * torque / finger.forward_efficiency_assumption,
        "required_motor_speed_rad_s_nominal": (
            finger.q_speed_limit_rad_s + finger.torque_slew_nm_s / finger.spring_nm_rad
        ) / finger.angle_ratio,
        "required_motor_speed_rad_s_low_spring_rate": (
            finger.q_speed_limit_rad_s + finger.torque_slew_nm_s / finger.spring_min_nm_rad
        ) / finger.angle_ratio,
        "configured_motor_speed_rad_s": finger.motor.command_speed_limit_rad_s,
        "worst_static_slip_deflection_rad": worst_angle,
        "remaining_elastic_angle_rad": finger.spring_mechanical_limit_rad - worst_angle,
        "nominal_soft_energy_j": 0.5 * finger.spring_nm_rad * finger.spring_soft_limit_rad**2,
        "spring_torque_at_soft_limit_nm_low_rate": finger.spring_min_nm_rad * finger.spring_soft_limit_rad,
        "equivalent_force_n_constrained_rig": None if finger.equivalent_arm_m is None else torque / finger.equivalent_arm_m,
        "basis": "design_requirement_and_synthetic_assumptions_not_measurement",
    }


def summary(design: Design, names: Iterable[str] | None = None) -> dict:
    fingers = design.select(names)
    joint_count = sum(f.joint_count for f in fingers)
    return {
        "basis": design.basis,
        "finger_count": len(fingers),
        "physical_ids": [f.physical_id for f in fingers],
        "bus_ids": [f.bus_id for f in fingers],
        "direct_joint_angle_channels": joint_count,
        "additional_joint_angle_channels_over_original": len(fingers),
        "spring_input_angle_channels": len(fingers),
        "motor_angle_channels_separate": len(fingers),
        "fingers": [envelope(f) for f in fingers],
    }


def raw_angle(canonical: float, zero: float, sign: int) -> float:
    return zero + sign * canonical


def calibrated_angle(raw: float, zero: float, sign: int) -> float:
    return sign * (raw - zero)


def torque_from_measurement(finger: Finger, q: float, phi: float, kind: str = "distal_rotational_spring") -> float:
    if kind != "distal_rotational_spring":
        raise ValueError("Estimated load / PWM are not a measured torque")
    return finger.spring_nm_rad * (finite(phi, "phi") - finite(q, "q"))


def normal_force_residual(arms_m: Iterable[float], active_index: int, force_n: float) -> tuple[float, ...]:
    """Unrealized generalized torque for an exact normal force with free joints.

    ``arms_m`` are signed columns of n^T J. The active joint supplies its
    required component; all other columns remain as an explicit residual.
    """
    arms = tuple(finite(value, "moment arm") for value in arms_m)
    finite(force_n, "normal force")
    if not arms or not 0 <= active_index < len(arms):
        raise ValueError("A valid active joint is required")
    return tuple(0. if i == active_index else -force_n * arm for i, arm in enumerate(arms))


@dataclass(frozen=True)
class Observation:
    q: float | None
    phi: float | None
    q_dot: float | None
    now: float
    timestamp: float
    calibrated: bool


@dataclass(frozen=True)
class TorqueTarget:
    value_nm: float | None
    timestamp: float | None


@dataclass(frozen=True)
class Command:
    canonical_angle: float
    valid: bool
    fault_reason: str
    fault_requested: bool


def observation_fault(finger: Finger, sample: Observation) -> str:
    if not sample.calibrated:
        return "uncalibrated"
    values = (sample.q, sample.phi, sample.q_dot, sample.now, sample.timestamp)
    if any(v is None or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return "missing_or_nonfinite"
    if sample.timestamp > sample.now + 1e-12 or sample.now - sample.timestamp > finger.freshness_limit_s + 1e-12:
        return "stale_or_future"
    if not finger.q_min_rad <= sample.q <= finger.q_max_rad:
        return "joint_range"
    if abs(sample.q_dot) > finger.q_speed_limit_rad_s + 1e-12:
        return "joint_speed"
    if abs(sample.phi - sample.q) > finger.spring_soft_limit_rad + 1e-12:
        return "spring_soft_range"
    return ""


def controller_step(finger: Finger, sample: Observation, previous: float, target: TorqueTarget, dt: float) -> Command:
    """Incremental position-goal policy; it does not represent a force guarantee."""
    positive(dt, "dt")
    finite(previous, "previous position goal")
    fault = observation_fault(finger, sample)
    if fault:
        return Command(previous, False, fault, True)
    if any(v is None or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (target.value_nm, target.timestamp)):
        return Command(previous, False, "target_missing_or_nonfinite", True)
    if target.timestamp > sample.now + 1e-12 or sample.now - target.timestamp > finger.freshness_limit_s + 1e-12:
        return Command(previous, False, "target_stale_or_future", True)
    desired = clamp(target.value_nm, -finger.torque_command_limit_nm, finger.torque_command_limit_nm)
    measured = torque_from_measurement(finger, sample.q, sample.phi)
    rate = sample.q_dot / finger.angle_ratio + finger.force_loop_gain_s_inv * (desired - measured) / (finger.spring_nm_rad * finger.angle_ratio)
    rate = clamp(rate, -finger.motor.command_speed_limit_rad_s, finger.motor.command_speed_limit_rad_s)
    goal = previous + dt * rate
    low, high = finger.canonical_motor_bounds
    if goal < low or goal > high:
        return Command(previous, False, "motor_goal_range", True)
    return Command(goal, True, "", False)


def motion(t: float) -> tuple[float, float, str]:
    """Prescribed one-joint test motion. It is not a human or contact dynamics model."""
    intervals = (
        (0., 2., -.55, -.15, "approach"),
        (2., 5., -.15, .40, "press"),
        (5., 7., .40, .40, "hold"),
        (7., 10., .40, -.55, "release"),
        (10., 13., -.55, .30, "repress"),
        (13., 14., .30, .30, "sensor_fault"),
    )
    for start, end, a, b, phase in intervals:
        if t <= end + 1e-12:
            u = clamp((t - start) / (end - start), 0., 1.)
            q = a + (b - a) * (1. - math.cos(math.pi * u)) / 2.
            q_dot = (b - a) * math.pi * math.sin(math.pi * u) / (2. * (end - start))
            return q, q_dot, phase
    return .30, 0., "sensor_fault"


def simulate(design: Design, names: Iterable[str] | None = None, *, mirrored: bool = False, sample_every: int | None = None, use_design_torque_limit: bool = False) -> list[dict]:
    """Integrate a synthetic actuator lag with prescribed q and distal spring torque.

    On a fault this counterexample freezes the motor shaft. No zero-torque
    outcome is asserted. The limiter is upstream of the sensed spring input.
    Its ideal quasi-static clipping is an assumption, not a physical test.
    """
    spec = design.simulation
    hz = spec["integration_hz"]
    dt = 1. / hz
    control_stride = hz // spec["controller_hz"]
    control_dt = 1. / spec["controller_hz"]
    stride = sample_every or hz // spec["output_hz"]
    if not isinstance(stride, int) or stride <= 0:
        raise ValueError("sample_every must be a positive integer")
    result = []
    for finger in design.select(names):
        q0 = motion(0.)[0]
        theta = theta_command = q0 / finger.angle_ratio
        slip_offset = 0.
        target = 0.
        latched_fault = ""
        control_time = sensor_timestamp = target_timestamp = 0.
        feedback_torque = 0.
        for tick in range(round(spec["duration_s"] * hz) + 1):
            t = tick * dt
            q, q_dot, phase = motion(t)
            beta = finger.angle_ratio * theta
            phi = beta + slip_offset
            candidate_torque = torque_from_measurement(finger, q, phi)
            slipping = abs(candidate_torque) > finger.slip_nominal_nm
            if slipping:
                phi = q + math.copysign(finger.slip_nominal_nm / finger.spring_nm_rad, candidate_torque)
                slip_offset = phi - beta
            jsign = finger.mirror_joint_sensor_sign if mirrored else finger.joint_sensor_sign
            isign = finger.mirror_input_sensor_sign if mirrored else finger.input_sensor_sign
            q_raw = raw_angle(q, finger.joint_zero_rad, jsign)
            phi_raw = raw_angle(phi, finger.input_zero_rad, isign)
            measured_q = calibrated_angle(q_raw, finger.joint_zero_rad, jsign)
            measured_phi = calibrated_angle(phi_raw, finger.input_zero_rad, isign)
            measured_tau = torque_from_measurement(finger, measured_q, measured_phi)
            penetration = q - spec["wall_contact_q_rad"]
            limit = finger.torque_command_limit_nm if use_design_torque_limit else finger.demo_torque_limit_nm
            request = -min(limit, max(0., spec["wall_stiffness_nm_rad"] * penetration + spec["wall_damping_nm_s_rad"] * q_dot)) if penetration > 0 else 0.
            if tick % control_stride == 0:
                control_time = t
                target_timestamp = t
                sensor_timestamp = t - (2 * finger.freshness_limit_s if t >= spec["sensor_fault_start_s"] else 0.)
                feedback_torque = measured_tau
                target += clamp(request - target, -finger.torque_slew_nm_s * control_dt, finger.torque_slew_nm_s * control_dt)
                sample = Observation(measured_q, measured_phi, q_dot, t, sensor_timestamp, True)
                command = controller_step(finger, sample, theta_command, TorqueTarget(target, target_timestamp), control_dt)
                if command.fault_requested and not latched_fault:
                    latched_fault = command.fault_reason
                if not latched_fault:
                    theta_command = command.canonical_angle
            raw_goal = raw_angle(theta_command, finger.motor_zero_rad, finger.motor_polarity(mirrored))
            raw_ticks = round(raw_goal / TAU * finger.motor.position_counts_per_turn)
            arm = finger.equivalent_arm_m
            # A one-joint rig; displayed geometry is not a reconstruction of a complete finger.
            radius = arm if arm is not None else .15
            px, py = radius * math.cos(q), radius * math.sin(q)
            if mirrored:
                py = -py
            if tick % stride == 0:
                result.append({
                    "time_s": t, "finger": finger.name, "physical_id": finger.physical_id,
                    "bus_id": finger.bus_id, "mirrored": int(mirrored), "phase": phase,
                    "q_rad": q, "q_dot_rad_s": q_dot, "phi_rad": phi, "delta_rad": phi - q,
                    "q_raw_rad": q_raw, "phi_raw_rad": phi_raw,
                    "tau_request_nm": request, "tau_target_nm": target, "tau_actual_nm": measured_tau,
                    "tau_feedback_nm": feedback_torque,
                    "control_time_s": control_time, "integration_period_s": dt,
                    "control_period_s": control_dt,
                    "sensor_timestamp_s": sensor_timestamp, "target_timestamp_s": target_timestamp,
                    "theta_command_rad": theta_command, "theta_actual_rad": theta,
                    "goal_raw_rad": raw_goal, "goal_position_ticks": raw_ticks,
                    "motor_model": finger.motor.model, "angle_ratio": finger.angle_ratio,
                    "torque_limit_nm": finger.torque_command_limit_nm,
                    "demo_torque_limit_nm": limit, "spring_nm_rad": finger.spring_nm_rad,
                    "spring_soft_limit_rad": finger.spring_soft_limit_rad,
                    "slipping": int(slipping), "fault_requested": int(bool(latched_fault)),
                    "fault_reason": latched_fault, "torque_command_permitted": int(not latched_fault),
                    "equivalent_force_n": "" if arm is None else -measured_tau / arm,
                    "equivalent_force_scope": "other_axes_fixed_rig" if arm is not None else "not_defined",
                    "tip_x_m": px, "tip_y_m": py,
                    "basis": "synthetic_not_measured",
                })
            if not latched_fault:
                # A held goal is integrated at 1200 Hz, separately from 100 Hz control.
                # The nominal Euler ratio dt/lag is 0.02778, not a measured servo rate.
                rate = clamp((theta_command - theta) / finger.motor.position_lag_s,
                             -finger.motor.command_speed_limit_rad_s,
                             finger.motor.command_speed_limit_rad_s)
                theta += dt * rate
    return result


def asymmetric_example(design: Design, name: str) -> Design:
    """A weaker configured channel; equal geometry does not imply equal force."""
    design.select([name])
    fingers = tuple(replace(f, torque_command_limit_nm=.05, demo_torque_limit_nm=.04, initial_test_torque_nm=.02) if f.name == name else f for f in design.fingers)
    return replace(design, fingers=fingers)


def write_csv(rows: list[dict], path: Path) -> None:
    if not rows:
        raise ValueError("Cannot export an empty simulation")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=HERE / "config.json")
    parser.add_argument("--fingers", nargs="+")
    parser.add_argument("--mirror", action="store_true")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--json", type=Path, help="Write the design envelope summary")
    arguments = parser.parse_args()
    design = load_design(arguments.config)
    document = summary(design, arguments.fingers)
    text = json.dumps(document, ensure_ascii=False, indent=2)
    print(text)
    if arguments.json:
        arguments.json.parent.mkdir(parents=True, exist_ok=True)
        arguments.json.write_text(text + "\n", encoding="utf-8")
    if arguments.csv:
        write_csv(simulate(design, arguments.fingers, mirrored=arguments.mirror), arguments.csv)


if __name__ == "__main__":
    main()
