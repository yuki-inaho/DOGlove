"""Compare all nonempty subsets with the original at two configurations."""
from itertools import combinations
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from model import FINGERS, MESH, reduce_xml, reflect


def pose(model, angle):
    data = mj.MjData(model)
    for j in range(model.njnt):
        data.joint(model.joint(j).name).qpos[0] = angle * (1 + len(model.joint(j).name))
    mj.mj_forward(model, data)
    return data


def check():
    full = mj.MjModel.from_xml_path(str(MESH / 'DOGlove-v3.xml'))
    assets = {p.name: p.read_bytes() for p in MESH.glob('*.STL')}
    def compile_tree(tree):
        return mj.MjModel.from_xml_string(ET.tostring(tree.getroot(), encoding='unicode'), assets)

    twice = compile_tree(reflect(reduce_xml(FINGERS, mirror=True)))
    for field in ('jnt_axis', 'body_pos', 'body_quat', 'body_iquat', 'site_pos', 'mesh_vert'):
        np.testing.assert_allclose(getattr(twice, field), getattr(full, field), atol=1e-10, rtol=0)
    S = np.array([1., -1., 1.])
    for count in range(1, 6):
        for names in combinations(FINGERS, count):
            small = compile_tree(reduce_xml(names))
            reflected = compile_tree(reduce_xml(names, mirror=True))
            assert small.nq == small.nu == 4*count + ('thumb' in names)
            assert small.nsite == count
            for angle in (0., -.015):
                a, b = pose(full, angle), pose(small, angle)
                c = pose(reflected, angle)
                np.testing.assert_allclose(c.xanchor, b.xanchor*S, atol=1e-10, rtol=0)
                np.testing.assert_allclose(c.xaxis, -b.xaxis*S, atol=1e-10, rtol=0)
                for finger in names:
                    tip = finger + '_tip_site'
                    np.testing.assert_allclose(c.site(tip).xpos, b.site(tip).xpos*S,
                                               atol=1e-10, rtol=0)
                    np.testing.assert_allclose(a.site(tip).xpos, b.site(tip).xpos,
                                               atol=1e-10, rtol=0)
    print('31 subsets x 2 poses: original and mirrored tips, anchors, axes and double reflection pass')


if __name__ == '__main__':
    check()
