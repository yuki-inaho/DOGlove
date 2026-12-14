"""Render two independently compiled MJCFs with matching anatomical motion."""
from contextlib import ExitStack
from pathlib import Path
import argparse
import subprocess
import tempfile

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw

from demo import Fixture, HERE, NAMES, SECONDS, font, profiles
from model import FINGERS, select


def verify(a, b):
    keys = ('q_rad', 'px_m', 'py_m', 'pz_m', 'x_m', 'h_m', 'speed_m_s',
            'cap_N', 'force_N', 'torque_Nm')
    for key in keys:
        if a[key] is None and b[key] is None:
            continue
        np.testing.assert_allclose(a[key], (-1 if key == 'py_m' else 1)*b[key],
                                   atol=1e-10, rtol=0, err_msg=key)
    if a['force_N'] is not None:
        np.testing.assert_allclose(a['speed_m_s']*a['force_N'],
                                   b['speed_m_s']*b['force_N'], atol=1e-10, rtol=0)


def render(target, names, focus, drive, fps):
    fixtures = [Fixture(names, focus, mirror) for mirror in (False, True)]
    rows = [list(f.samples(drive, fps)) for f in fixtures]
    with ExitStack() as stack:
        renderers = [stack.enter_context(mj.Renderer(f.model, 600, 640)) for f in fixtures]
        cmd = ['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','1280x720',
               '-r',str(fps),'-i','-','-an','-c:v','libx264','-crf','21','-pix_fmt',
               'yuv420p','-movflags','+faststart',str(target)]
        proc = stack.enter_context(subprocess.Popen(cmd, stdin=subprocess.PIPE))
        for pair in zip(*rows, strict=True):
            verify(*pair)
            t = pair[0]['time_s']
            img = Image.new('RGB',(1280,720),'#122638')
            draw = ImageDraw.Draw(img)
            for i, (fixture, renderer, row) in enumerate(zip(fixtures, renderers, pair)):
                fixture.move(-row['q_rad'], t < 4)
                camera = mj.MjvCamera()
                camera.lookat[:] = [.008, .111*(-1)**i, .394]
                camera.azimuth, camera.elevation, camera.distance = 180, -14, .51
                renderer.update_scene(fixture.data, camera=camera)
                img.paste(Image.fromarray(renderer.render()), (640*i, 46))
                center = 320 + 640*i
                draw.text((center, 34), ('原モデル','鏡映モデル')[i],
                          font=font(26,True), fill='white', anchor='mm')
                value = (f"根元角  {row['q_rad']:.3f} rad" if t < 4 else
                         f"壁への侵入  {1000*max(0,row['x_m']):.2f} mm     抵抗  {row['force_N']:.3f} N")
                draw.text((center,620),value,font=font(22,True),fill='#ffc581',anchor='mm')
            draw.line((640,20,640,640),fill='#56838f',width=2)
            draw.text((640,680),f"{t:05.2f} s    /    {NAMES[focus]}    同じ関節角で左右を比較    ・    順運動学による計算例",
                      font=font(21,False),fill='white',anchor='mm')
            proc.stdin.write(img.tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError('Encoding failed')
    print(f'{SECONDS*fps} independently mirrored frames verified')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('out',type=Path)
    cli.add_argument('--profiles',type=Path,default=HERE/'profiles.json')
    cli.add_argument('--focus',choices=FINGERS,default='index')
    cli.add_argument('--fingers',nargs='+',choices=FINGERS)
    cli.add_argument('--fps',type=int,choices=(12,24,30),default=24)
    args = cli.parse_args()
    assignments = profiles(args.profiles)
    names = args.fingers or list(assignments)
    if set(select(names))-assignments.keys() or args.focus not in names:
        cli.error('Every selected finger including focus must have a motor assignment')
    if args.out.exists() or args.out.suffix != '.mp4':
        cli.error('Choose a new MP4 output')
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        ready = Path(tmp)/'mirror.mp4'
        render(ready,names,args.focus,assignments[args.focus],args.fps)
        ready.rename(args.out)
