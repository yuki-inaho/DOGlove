"""XL430-W250-T register semantics and an OFFLINE initialization specification.

No serial port is opened and no packet is sent. A generated plan is a review
artifact, not a motor driver. Numbers in the default example are hypothetical
readbacks; the physical implementation must obtain and validate its own values.
Source: ROBOTIS XL430-W250 e-Manual, control table, accessed 2026-12-19.
"""
from dataclasses import asdict, dataclass
import json


@dataclass(frozen=True)
class Register:
    address: int
    size: int
    signed: bool = False
    scale: float = 1
    unit: str = 'raw'


REGISTERS = {
    'model_number': Register(0, 2),
    'firmware_version': Register(6, 1),
    'drive_mode': Register(10, 1),
    'operating_mode': Register(11, 1),
    'pwm_limit': Register(36, 2, scale=.113, unit='percent voltage duty'),
    'max_position_limit': Register(48, 4, unit='count'),
    'min_position_limit': Register(52, 4, unit='count'),
    'startup_configuration': Register(60, 1),
    'torque_enable': Register(64, 1),
    'hardware_error_status': Register(70, 1),
    'bus_watchdog': Register(98, 1, True, 20, 'ms; raw -1 is a fault'),
    'goal_pwm': Register(100, 2, True, .113, 'percent voltage duty'),
    'profile_acceleration': Register(108, 4, scale=214.577, unit='rpm/min'),
    'profile_velocity': Register(112, 4, scale=.229, unit='rpm'),
    'goal_position': Register(116, 4, True, unit='count'),
    'present_pwm': Register(124, 2, True, .113, 'percent voltage duty'),
    'present_load': Register(126, 2, True, .1, 'percent estimated load'),
    'present_velocity': Register(128, 4, True, .229, 'rpm'),
    'present_position': Register(132, 4, True, unit='count'),
    'present_input_voltage': Register(144, 2, scale=.1, unit='V'),
    'present_temperature': Register(146, 1, unit='degC'),
}


def decode(name: str, payload: bytes):
    """Decode width/sign/scaling; semantic fault bits need separate validation."""
    if name == 'bus_watchdog':
        raise ValueError('Bus Watchdog mixes time and fault state; use decode_watchdog')
    reg = REGISTERS[name]
    if len(payload) != reg.size:
        raise ValueError(f'{name}: expected {reg.size} bytes, got {len(payload)}')
    raw = int.from_bytes(payload, 'little', signed=reg.signed)
    return raw * reg.scale


@dataclass(frozen=True)
class WatchdogState:
    fault: bool
    timeout_ms: int | None


def decode_watchdog(payload: bytes) -> WatchdogState:
    """The sentinel -1 is a fault, never a negative duration."""
    if len(payload) != 1:
        raise ValueError('Bus Watchdog requires one byte')
    raw = int.from_bytes(payload, 'little', signed=True)
    if raw < -1:
        raise ValueError('Invalid Bus Watchdog value')
    return WatchdogState(raw == -1, None if raw <= 0 else raw * 20)


def load_as_torque(_load):
    """Reject a tempting but unsupported conversion, irrespective of its input."""
    raise ValueError('Present Load is estimated load; no calibrated torque conversion exists')


def validate_status(communication_result: int, packet_error: int, hardware_error: int):
    """The protocol Alert bit is a fault requiring diagnosis, not a warning to drop."""
    if any((communication_result, packet_error, hardware_error)):
        raise ValueError('Communication, packet or hardware fault; do not reuse stale data')


@dataclass(frozen=True)
class Action:
    kind: str
    register: str | None
    value: int | None
    condition: str


def _integer(name, value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f'{name} must be an integer in [{lower}, {upper}]')


def initialization_plan(*, pwm_limit: int, position: int = 2048,
                        model_number: int = 1060, firmware: int = 45,
                        mode: int = 3, minimum: int = 1100,
                        maximum: int = 3000, watchdog_ms: int = 60):
    """Create a reviewable, torque-disabled plan for the selected mode-3 design.

    Input position denotes a hypothetical measurement AFTER the mode and drive
    convention have been established. Live mode changes can reset position, so
    a real implementation must repeat that measurement. PWM is a voltage cap,
    never a torque cap. No action in this plan enables torque.
    """
    for name, value, lo, hi in (
        ('pwm_limit', pwm_limit, 1, 885), ('firmware', firmware, 0, 255),
        ('minimum', minimum, 0, 4095), ('maximum', maximum, 0, 4095),
        ('position', position, 0, 4095), ('watchdog_ms', watchdog_ms, 20, 2540),
    ):
        _integer(name, value, lo, hi)
    if model_number != 1060 or type(model_number) is not int:
        raise ValueError('Read Model Number first; this plan is for XL430-W250 only')
    if mode != 3 or type(mode) is not int:
        raise ValueError('This design uses position mode 3; XL430 has no mode 5')
    if not minimum <= position <= maximum or minimum == maximum:
        raise ValueError('Measured position must be inside the calibrated travel window')
    if watchdog_ms % 20:
        raise ValueError('Bus Watchdog is quantized in 20 ms units')
    result = []

    def checked_write(name, value, reason):
        result.append(Action('write', name, value, reason))
        result.append(Action('verify', name, value, 'Read back exactly; otherwise latch fault'))

    checked_write('torque_enable', 0, 'Mechanically unloaded bench; confirm output disabled')
    result.extend([
        Action('verify', 'model_number', model_number, 'Match the physical label and ping result'),
        Action('verify', 'firmware_version', firmware, 'Record actual version; verify watchdog behavior'),
        Action('require', None, None, 'Confirm voltage, release path, valid sensors and single-turn calibration'),
        Action('read', 'bus_watchdog', None, 'Inspect a pre-existing watchdog fault while torque is disabled'),
        Action('require', None, None, 'A watchdog fault may be cleared ONLY after diagnosis and explicit reset'),
    ])
    # A latched watchdog makes Goal registers read-only. Recovery must precede
    # the first Goal PWM/Position write, not merely precede torque enabling.
    checked_write('bus_watchdog', 0, 'Disabled diagnostic recovery before any Goal register write')
    # Drive Mode=0 selects ordinary direction and a velocity-based profile;
    # anatomical sign is handled by calibration, not a second reversal here.
    checked_write('drive_mode', 0, 'Disable automatic torque-on-by-goal; use velocity-based profile')
    checked_write('operating_mode', 3, 'One-byte write; mode change resets gains/profiles/Goal PWM')
    if firmware >= 45:
        checked_write('startup_configuration', 0, 'Disable startup torque-on and RAM restoration')
    else:
        result.append(Action('require', None, None, 'Verify torque-off on power-up for this firmware'))
    for name, value, reason in (
        ('pwm_limit', pwm_limit, 'Bench voltage ceiling chosen by test, not a torque rating'),
        ('min_position_limit', minimum, 'Calibrated single-turn minimum'),
        ('max_position_limit', maximum, 'Calibrated single-turn maximum'),
        ('profile_acceleration', 10, 'Nonzero: about 3.745 rad/s^2; zero means unlimited'),
        ('profile_velocity', 34, 'Nonzero: about 0.815 rad/s; zero means unlimited'),
        ('goal_pwm', 0, 'Remove reset-to-limit PWM value before any future arming'),
        ('bus_watchdog', watchdog_ms // 20, 'Bus silence monitor; separate goal/sensor age monitor required'),
    ):
        checked_write(name, value, reason)
    result.append(Action('verify', 'present_position', position,
                         'Remeasure AFTER all mode/sign changes; reject mismatch, do not modulo-wrap'))
    checked_write('goal_position', position, 'Set the verified position as a future target; electrical output remains disabled')
    result.append(Action('require', None, None,
                         'STOP here. Separate physical commissioning must validate calibration, '
                         'zero spring load, release, fresh measurements and explicit arm. '
                         'Enabling torque can reset position: re-read and reconcile before raising PWM.'))
    return result


def packet_budget(count: int, baud: int = 1_000_000):
    """Wire-time lower bound: Sync Read 120..146 and Sync Write Goal Position.

    Normal Protocol 2.0 packets, 8N1 = 10 bits/byte. Excludes byte stuffing,
    return delays, USB/OS scheduling, turnarounds, retries and external sensors.
    It is NOT a guaranteed control frequency or worst-case deadline.
    """
    _integer('count', count, 1, 253)
    _integer('baud', baud, 1, 4_500_000)
    read_request = 14 + count
    status_packets = count * (11 + 27)
    write_request = 14 + count * 5
    total = read_request + status_packets + write_request
    return {'bytes_without_stuffing': total, 'serial_time_s': total * 10 / baud,
            'kind': 'lower_bound_not_a_deadline'}


if __name__ == '__main__':
    print(json.dumps({'purpose': 'offline hypothetical initialization; no serial I/O',
                      'actions': [asdict(a) for a in initialization_plan(pwm_limit=100)],
                      'five_motor_wire_budget': packet_budget(5)}, indent=2))
