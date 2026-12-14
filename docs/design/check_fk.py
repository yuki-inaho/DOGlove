"""Compare all nonempty subsets with the original at two configurations."""
from itertools import combinations
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from model import FINGERS, MESH, reduce_xml


def pose(model, angle):
    data = mj.MjData(model)
    for j in range(model.njnt):
        data.joint(model.joint(j).name).qpos[0] = angle * (1 + len(model.joint(j).name))
    mj.mj_forward(model, data)
    return data


def check():
    full = mj.MjModel.from_xml_path(str(MESH / 'DOGlove-v3.xml'))
    assets = {p.name: p.read_bytes() for p in MESH.glob('*.STL')}
    for count in range(1, 6):
        for names in combinations(FINGERS, count):
            tree = reduce_xml(names)
            tree.find('compiler').set('meshdir', '.')
            small = mj.MjModel.from_xml_string(ET.tostring(tree.getroot(), encoding='unicode'), assets)
            assert small.nq == small.nu == 4*count + ('thumb' in names)
            assert small.nsite == count
            for angle in (0., -.015):
                a, b = pose(full, angle), pose(small, angle)
                for finger in names:
                    tip = finger + '_tip_site'
                    np.testing.assert_allclose(a.site(tip).xpos, b.site(tip).xpos,
                                               atol=1e-10, rtol=0)
    print('31 subsets, 2 poses: all retained tips agree within 1e-10 m')


if __name__ == '__main__':
    check()
