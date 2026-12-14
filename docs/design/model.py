"""Offline DOGlove design study. SI units except for the remote display in grams."""
import argparse
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile

FINGERS = ('thumb', 'index', 'middle', 'ring', 'pinky')
MESH = Path(__file__).resolve().parents[2] / 'DOGlove_meshes'


def select(names):
    """Map physical fingers to original ADC slots and bus IDs."""
    if not names or len(set(names)) != len(names) or set(names) - set(FINGERS):
        raise ValueError('Choose unique, known fingers')
    result = {}
    for i, finger in enumerate(FINGERS):
        if finger in names:
            result[finger] = (tuple(range(3*i+1 if i else 0, 3*i+4)), i)
    return result


def reflect(tree):
    """Reflect this MJCF across Y=0. Retain anatomical angles and physical IDs.

    Local and parent frames both change handedness: R' = S R S.
    This function targets the source XML's hinge joints and diagonal inertias.
    """
    def flip(element, key, signs):
        components = map(float, element.attrib[key].split())
        values = [v*s for v, s in zip(components, signs, strict=True)]
        element.set(key, ' '.join(str(v) for v in values))

    for item in tree.iter():
        if 'pos' in item.attrib:
            flip(item, 'pos', (1, -1, 1))
        if 'quat' in item.attrib:
            flip(item, 'quat', (1, -1, 1, -1))
        if 'euler' in item.attrib:
            flip(item, 'euler', (-1, 1, -1))
        if 'axis' in item.attrib:
            if item.tag != 'joint' or item.get('type', 'hinge') != 'hinge':
                raise ValueError('Unsupported axis convention')
            flip(item, 'axis', (-1, 1, -1))
        if item.tag == 'mesh' and 'file' in item.attrib:
            item.attrib.setdefault('scale', '1 1 1')
            flip(item, 'scale', (1, -1, 1))
    return tree


def reduce_xml(names, mirror=False):
    """Keep the original palm, world transforms and named actuator references."""
    selected = select(names)
    tree = ET.parse(MESH / 'DOGlove-v3.xml')
    for parent in tree.iter():
        for child in list(parent):
            if child.tag not in {'body', 'exclude', 'mesh', 'position'}:
                continue
            prefix = child.get('body2', child.get('name', '')).split('_')[0]
            if prefix in FINGERS and prefix not in selected:
                parent.remove(child)
    return reflect(tree) if mirror else tree


@dataclass(frozen=True)
class Drive:
    # Hypothetical motor output limit, pulley radii, efficiency and moment arm.
    limit: float = .10
    radius: float = .008
    joint_radius: float = .008
    efficiency: float = .8
    arm: float = .05

    def __post_init__(self):
        if self.efficiency > 1 or any(not math.isfinite(v) or v <= 0
                                     for v in vars(self).values()):
            raise ValueError('Invalid drive parameters')

    @property
    def capacity(self):
        return self.efficiency * self.limit * self.joint_radius / self.radius / self.arm


def wall(drive, penetration, speed, enabled=True, stiffness=500., damping=2.):
    """Magnitude of resistance [N]; positive speed goes into the wall."""
    if not all(map(math.isfinite, (penetration, speed, stiffness, damping))):
        raise ValueError('Non-finite input')
    if min(stiffness, damping) < 0:
        raise ValueError('Negative impedance')
    if not enabled or penetration <= 0:
        return 0.
    return min(drive.capacity, max(0., stiffness * penetration + damping * speed))


def remote(grams):
    """Vibration, force gate and normalized gain fraction, not a force command."""
    if not math.isfinite(grams):
        raise ValueError('Invalid reading')
    return 10 < grams < 100, grams > 50, min(3000., max(0., grams)) / 3000.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fingers', nargs='+', choices=FINGERS, default=FINGERS)
    for field, default in vars(Drive()).items():
        parser.add_argument('--'+field.replace('_', '-'), type=float, default=default)
    parser.add_argument('--mirror', action='store_true', help='Reflect the MJCF across Y=0')
    parser.add_argument('--out', type=Path, help='New directory for standalone MJCF and STL')
    args = vars(parser.parse_args())
    names, out = args.pop('fingers'), args.pop('out')
    mirror = args.pop('mirror')
    drive = Drive(**args)
    print(select(names))
    print(f'per finger: cap={drive.capacity:.4f} N, example={wall(drive,.002,.1):.4f} N')
    if out:
        tree = reduce_xml(names, mirror)
        out.mkdir(parents=True, exist_ok=False)
        for asset in tree.findall('asset/mesh'):
            filename = asset.attrib['file']
            copyfile(MESH / filename, out / filename)
        tree.write(out / 'glove.xml', encoding='utf-8')


if __name__ == '__main__':
    main()
