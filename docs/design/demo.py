"""Generate a kinematic demonstration, without sending any hardware commands."""
import argparse
import csv
from dataclasses import replace
from functools import lru_cache
import json
import math
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from model import Drive, FINGERS, MESH, reduce_xml, select, wall

HERE = Path(__file__).resolve().parent
NAMES = dict(zip(FINGERS, ('親指', '人差指', '中指', '薬指', '小指')))
CONTACT = .38
SECONDS = 14
TEAL, ORANGE, INK, GRAY = '#00756b', '#ba4920', '#142f46', '#456276'


def profiles(path):
    config = json.loads(path.read_text(encoding='utf-8'))
    motors = {}
    for name, fields in config['motors'].items():
        if set(fields) != {'limit', 'radius', 'joint_radius', 'efficiency'}:
            raise ValueError('Specify all drive parameters except arm, which is measured')
        if any(type(x) not in (int, float) for x in fields.values()):
            raise ValueError('Drive parameters must be numbers')
        motors[name] = Drive(**fields)
    mapping = config['fingers']
    select(list(mapping))
    if set(mapping.values()) - motors.keys():
        raise ValueError('Motor profile not defined')
    return {finger: motors[key] for finger, key in mapping.items()}


def smooth(t):
    return .5 - .5 * math.cos(math.pi * min(1., max(0., t)))


def trajectory(t, radius):
    """A full curl cycle, then one proximal joint pushing 4 mm past a plane."""
    if t < 4:
        return .67 * math.sin(math.pi*t/4)**2
    # Slow the approach near contact to resolve the 4 mm penetration.
    near = CONTACT - math.asin(.004/radius)
    travel = 2*(CONTACT-near)
    return (near*smooth((t-4)/2) + travel*smooth((t-6)/2.5)
            - travel*smooth((t-9)/2.5) - near*smooth((t-11.5)/2))


class Fixture:
    def __init__(self, names, focus, mirror=False):
        if focus not in names:
            raise ValueError('Focus must be a retained finger')
        self.names, self.focus = names, focus
        tree = reduce_xml(names, mirror)
        texture = tree.find('asset/texture')
        for key in ('rgb1', 'rgb2'):
            texture.set(key, '.07 .15 .22')
        tree.find('visual/global').attrib.update(offwidth='640', offheight='600')
        for geom in tree.findall('.//geom[@mesh]'):
            active = geom.get('mesh').startswith(focus+'_')
            geom.set('rgba', '.98 .48 .12 1' if active else '.52 .77 .78 1')
        assets = {m.get('file'): (MESH / m.get('file')).read_bytes()
                  for m in tree.findall('asset/mesh')}
        self.model = mj.MjModel.from_xml_string(ET.tostring(tree.getroot(), encoding='unicode'), assets)
        self.data = mj.MjData(self.model)
        self.joint = self.model.joint(focus+'_bend_3').id
        self.origin, tangent = self.move(CONTACT, False)
        self.radius = float(np.linalg.norm(tangent))
        if self.radius <= .004:
            raise ValueError('Insufficient rotation radius')
        self.normal = -tangent / self.radius

    def move(self, alpha, coordinated):
        self.data.qpos[:] = 0
        if coordinated:
            for name in self.names:
                for j, ratio in enumerate((.70, 1., 1.), 1):
                    self.data.joint(f'{name}_bend_{j}').qpos[0] = -alpha * ratio
        else:
            self.data.qpos[self.joint] = -alpha
        mj.mj_forward(self.model, self.data)
        p = self.data.site(self.focus+'_tip_site').xpos.copy()
        return p, np.cross(self.data.xaxis[self.joint], p-self.data.xanchor[self.joint])

    def samples(self, drive, fps):
        last = None
        for i in range(SECONDS*fps):
            t = i/fps
            alpha = trajectory(t, self.radius)
            p, tangent = self.move(alpha, t < 4)
            row = dict(frame=i, time_s=t, finger=self.focus, q_rad=-alpha,
                       px_m=p[0], py_m=p[1], pz_m=p[2], limit_Nm=drive.limit,
                       phase='curl', x_m=None, speed_m_s=None, h_m=None,
                       cap_N=None, force_N=None, half_N=None, torque_Nm=None)
            if t >= 4:
                x = float(self.normal @ (p-self.origin))
                h = float(self.normal @ tangent)
                if abs(h) < 1e-6:
                    raise ValueError('Singular normal lever')
                v = 0 if last is None else (x-last)*fps
                last = x
                current = replace(drive, arm=abs(h))
                force = wall(current, x, v)
                half = wall(replace(current, limit=current.limit/2), x, v)
                phase = ('approach' if t < 8.5 else 'release') if x <= 0 else (
                    'hold' if 8.5 <= t < 9 else 'push' if t < 8.5 else 'unload')
                row.update(phase=phase, x_m=x, speed_m_s=v, h_m=h, cap_N=current.capacity,
                           force_N=force, half_N=half, torque_Nm=-h*force)
            yield row


@lru_cache(None)
def font(size, bold):
    style = 'Bold' if bold else 'Regular'
    return ImageFont.truetype(f'NotoSansCJK-{style}.ttc', size, index=0)


def frame(render, row, fixture, history, peak):
    img = Image.new('RGB', (1280, 720), '#f5f8f8')
    draw = ImageDraw.Draw(img)

    def label(x, y, msg, size=22, color=INK, bold=False, anchor='lm'):
        draw.text((x, y), msg, font=font(size, bold), fill=color, anchor=anchor)

    t = row['time_s']
    phase = row['phase']
    names = dict(curl='手を閉じて開く', approach='壁へ近づく', push='押し込む',
                 hold='押したまま保つ', unload='荷重を抜く', release='壁から離れる')
    draw.rectangle((0, 0, 639, 719), fill='#122638')
    img.paste(Image.fromarray(render), (0, 62))
    label(30, 35, 'DOGlove    /    指定角度による運動例', 23, 'white', True)
    label(35, 680, NAMES[fixture.focus]+'  ・  着目する指', 21, '#ffc581', True)
    label(605, 680, f'{t:05.2f}  /  14 s', 20, 'white', anchor='rm')
    label(684, 51, '01    全体の連動' if t < 4 else '02    一軸の仮想壁試験', 21, TEAL, True)
    label(682, 112, names[phase], 40, INK, True)
    if t < 4:
        label(685, 185, '指ごとに三つの屈曲角を与えます。', 24)
        label(685, 228, 'この区間では反力を計算しません。', 21, GRAY)
        for j, name in enumerate(FINGERS):
            y = 310+55*j
            selected = name in fixture.names
            color = ORANGE if name == fixture.focus else TEAL
            label(685, y, NAMES[name], 21, INK if selected else GRAY)
            if selected:
                draw.rectangle((790, y-8, 1100, y+8), fill='#dce8e8')
                a = abs(math.degrees(row['q_rad']))
                draw.rectangle((790, y-8, 790+a/40*310, y+8), fill=color)
                label(1226, y, f'{a:.1f}°', 21, color, True, 'rm')
            else:
                label(790, y, '構成から除外', 19, GRAY)
        label(685, 595, '棒の長さは根元の曲げ角の大きさ（0〜40°）', 20, GRAY)
    else:
        label(685, 176, f"出力軸上限  {row['limit_Nm']:.3f} N m    ／    半減時との比較", 20, GRAY)
        for j, (name, value, color) in enumerate((
                ('侵入量', f"{max(0,row['x_m'])*1000:.2f} mm", INK),
                ('抵抗', f"{row['force_N']:.3f} N", TEAL),
                ('半減時', f"{row['half_N']:.3f} N", ORANGE))):
            label(685+185*j, 236, name, 19, color)
            label(685+185*j, 281, value, 28, color, True)
        label(685, 354, '抵抗の大きさ  [N]', 20, INK, True)
        label(1220, 354, f"腕長  {abs(row['h_m'])*1000:.1f} mm", 19, GRAY, anchor='rm')
        for j in range(3):
            y = 560-j*80
            draw.line((762, y, 1220, y), fill='#c8d8db', width=2)
            label(750, y, f'{peak*j/2:.2f}', 17, GRAY, anchor='rm')
        for sec in range(4, 15, 2):
            label(762+(sec-4)*45.8, 583, str(sec)+' s', 17, GRAY, anchor='mm')
        for key, color in [('force_N', TEAL), ('half_N', ORANGE)]:
            points = [(762+(r['time_s']-4)*45.8, 560-160*r[key]/peak) for r in history]
            if len(points) > 1:
                draw.line(points, fill=color, width=5)
            x, y = points[-1]
            draw.ellipse((x-5, y-5, x+5, y+5), fill=color)
        label(685, 626, '先端位置（拡大）', 18, GRAY)
        draw.rectangle((1030, 614, 1220, 638), fill='#c7dfdc')
        draw.line((840, 626, 1220, 626), fill=GRAY, width=2)
        draw.line((1030, 606, 1030, 644), fill=TEAL, width=3)
        label(1040, 608, '壁', 15, TEAL)
        offset = row['x_m']*38000
        if offset >= -190:
            draw.ellipse((1021+offset, 617, 1039+offset, 635), fill=ORANGE)
        else:
            label(846, 613, '← 5 mm 以上外側', 15, GRAY)
    label(685, 677, '計算例  /  実測・人体試験ではありません', 19, GRAY)
    draw.rectangle((0, 714, int(1280*t/SECONDS), 719), fill='#22bda5')
    return img


def generate(folder, names, focus, drives, fps):
    fixture = Fixture(names, focus)
    drive = drives[focus]
    rows = list(fixture.samples(drive, fps))
    peak = 1.12 * max(r['force_N'] or 0 for r in rows)
    camera = mj.MjvCamera()
    camera.lookat[:] = [.008, .111, .394]
    camera.distance, camera.elevation = .51, -14
    folder.mkdir(parents=True, exist_ok=False)
    cmd = ['ffmpeg', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
           '-s', '1280x720', '-r', str(fps), '-i', '-', '-an', '-c:v', 'libx264',
           '-crf', '20', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(folder/'demo.mp4')]
    history = []
    with mj.Renderer(fixture.model, 600, 640) as renderer, subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for row in rows:
            t = row['time_s']
            camera.azimuth = 156 - 27*smooth(t/4)
            fixture.move(-row['q_rad'], t < 4)
            renderer.update_scene(fixture.data, camera=camera)
            if t >= 4:
                history.append(row)
            proc.stdin.write(frame(renderer.render(), row, fixture, history, peak).tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError('ffmpeg failed')
    with (folder/'demo.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(folder, len(rows), 'frames, peak', peak/1.12, 'N')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('--profiles', type=Path, default=HERE/'profiles.json')
    cli.add_argument('--fingers', nargs='+', choices=FINGERS)
    cli.add_argument('--focus', choices=FINGERS, default='index')
    cli.add_argument('--fps', type=int, choices=(12, 24, 30), default=24)
    args = cli.parse_args()
    drives = profiles(args.profiles)
    names = args.fingers or list(drives)
    if set(select(names)) - drives.keys():
        cli.error('Missing motor assignment')
    # A reader must never see an MP4 that still lacks its final index.
    args.folder.parent.mkdir(parents=True, exist_ok=True)
    if args.folder.exists():
        cli.error('Choose a new output folder')
    with tempfile.TemporaryDirectory(dir=args.folder.parent) as staging:
        ready = Path(staging)/'ready'
        generate(ready, names, args.focus, drives, args.fps)
        ready.rename(args.folder)
    print(args.folder)
