"""Round trip for the supplied SolidCraft 0.64 AP242 gauge, not a general STEP reader."""
import argparse
import json
import math
from pathlib import Path
import re
import subprocess


def run(*args):
    process = subprocess.run(['solidcraft-cli', 'run', *args, '--param-check', 'strict'],
                             check=True, capture_output=True, text=True)
    bodies = json.loads(process.stdout)['bodies']
    if len(bodies) != 1 or not bodies[0]['closed']:
        raise ValueError('Expected one closed solid')
    body = bodies[0]
    if body['bbox'] != {'min': [0, 0, 0], 'max': [24, 36, 3]}:
        raise ValueError('Wrong stock dimensions')
    if not math.isclose(body['volume_mm3'], 24*36*3 - 4*math.pi*1.2**2*3, abs_tol=1e-5):
        raise ValueError('Unexpected removed volume')
    return body['volume_mm3']


def inspect(step, pitch):
    data = step.read_text()
    if 'SI_UNIT(.MILLI.,.METRE.)' not in data:
        raise ValueError('Expected millimetres')
    entities = dict(re.findall(r"^(#\d+)=(.*);$", data, re.M))

    def vector(key, kind):
        value = entities[key]
        if not value.startswith(kind):
            raise ValueError('Unexpected geometry')
        return [float(v) for v in value.split('(')[-1].rstrip(')').split(',')]

    found = []
    for ref, radius in re.findall(r"CYLINDRICAL_SURFACE\('',(#\d+),([^)]+)\)", data):
        point, direction, _ = re.findall(r'#\d+', entities[ref])
        x, y, _ = vector(point, 'CARTESIAN_POINT')
        dx, dy, dz = vector(direction, 'DIRECTION')
        if math.hypot(dx, dy) > 1e-7 or abs(abs(dz)-1) > 1e-7:
            raise ValueError('Tilted cylinder')
        found.append((round(x, 6), round(y, 6), round(float(radius), 6)))
    expected = [(12 + sign*pitch/2, y, 1.2) for sign in (-1, 1) for y in (6, 30)]
    if sorted(found) != expected:
        raise ValueError(f'Wrong axes for pitch {pitch}: {found}')


def main(folder):
    folder.mkdir(parents=True, exist_ok=False)
    base, changed = folder / 'p14.step', folder / 'p18.step'
    design = folder / 'plate.sc'
    v1 = run(Path(__file__).with_name('plate.json'), '--save', design, '--out', base)
    v2 = run('--in', design, '--param', 'pitch=18', '--out', changed)
    inspect(base, 14)
    inspect(changed, 18)
    if not math.isclose(v1, v2):
        raise ValueError('Negative control requires identical volumes')
    try:
        inspect(base, 18)
    except ValueError as exc:
        if not str(exc).startswith('Wrong axes'):
            raise
        print(f'14 and 18 mm pass, {v1:.6f} mm³ each. Swapped file rejected.')
        return
    raise RuntimeError('False acceptance of the old pitch')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    main(parser.parse_args().folder)
