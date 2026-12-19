"""Generate Japanese figures, CSV cases and a mirrored mechanism explanation.

Run from the repository root with uv run --no-project python followed by this
script. Requires matplotlib, numpy, Pillow, ffmpeg and Noto CJK fonts. The
motion and actuator lag are synthetic; no hardware interface is used.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
from matplotlib.animation import FFMpegWriter
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch

from study import HERE, asymmetric_example, envelope, load_design, simulate, summary, write_csv

NAVY = "#17324D"
TEAL = "#007F78"
ORANGE = "#D16A2C"
RED = "#B63241"
LIGHT = "#E9F3F2"
GRAY = "#5E6B76"
PHASE = {
    "approach": "接近", "press": "押込み", "hold": "保持",
    "release": "解放方向へ動作", "repress": "再び押込み", "sensor_fault": "センサ情報が古化",
}


def configure_fonts() -> None:
    candidates = list(Path("/usr/share/fonts/opentype/noto").glob("NotoSansCJK-*.ttc"))
    if not candidates:
        raise RuntimeError("Install Noto Sans CJK JP before generating the Japanese figures")
    for path in candidates:
        font_manager.fontManager.addfont(str(path))
    regular = next(path for path in candidates if "Regular" in path.name)
    family = font_manager.FontProperties(fname=str(regular)).get_name()
    plt.rcParams.update({
        "font.family": family, "font.size": 11, "axes.unicode_minus": False,
        "axes.labelcolor": NAVY, "text.color": NAVY, "axes.titleweight": "bold",
        "figure.facecolor": "white", "savefig.facecolor": "white",
        "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False,
    })


def save_figure(fig, stem: Path) -> None:
    stem.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(stem.with_suffix(".png"), dpi=180, bbox_inches="tight")
    fig.savefig(stem.with_suffix(".pdf"), bbox_inches="tight",
                metadata={"CreationDate": None, "ModDate": None, "Creator": "DOGlove XL430 offline study"})
    plt.close(fig)


def box(ax, x, y, width, height, text, *, color=TEAL, fill=LIGHT, size=12):
    patch = FancyBboxPatch((x, y), width, height, boxstyle="round,pad=0.02,rounding_size=0.08",
                          edgecolor=color, facecolor=fill, linewidth=1.7)
    ax.add_patch(patch)
    ax.text(x+width/2, y+height/2, text, ha="center", va="center", fontsize=size, color=NAVY)


def arrow(ax, start, end, *, color=TEAL, style="-|>"):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle=style, mutation_scale=13,
                                color=color, linewidth=1.6))


def architecture(out: Path) -> None:
    fig, ax = plt.subplots(figsize=(12.5, 5.1))
    ax.set(xlim=(0, 12.3), ylim=(-.4, 4.5))
    ax.axis("off")
    ax.text(.1, 4.12, "力を作る経路と、力を測る位置", fontsize=20, weight="bold")
    labels = ["XL430\n位置制御 θ", "拮抗索\n掌側プーリー β", "トルクリミッタ\n0.12 ± 0.02 N m", "回転ばね\n入力 φ → 出力 q", "指の根元関節\nbend_3"]
    positions = [.1, 2.55, 5., 7.45, 9.9]
    for i, (x, label) in enumerate(zip(positions, labels)):
        box(ax, x, 2.3, 2.08, .95, label, color=ORANGE if i in (2, 3) else TEAL)
        if i < 4:
            arrow(ax, (x+2.1, 2.77), (positions[i+1]-.05, 2.77), color=ORANGE)
    ax.text(6.2, 1.93, "滑った分は、ばね変形に含めません", ha="center", fontsize=11, color=GRAY)
    box(ax, 6.95, .95, 2.6, .65, "入力角 φ の直接計測", size=11)
    box(ax, 9.8, .95, 2.35, .65, "関節角 q の直接計測", size=11)
    arrow(ax, (7.45, 2.3), (8.25, 1.6))
    arrow(ax, (11., 2.3), (11., 1.6))
    box(ax, .1, .95, 3.4, .65, "外側の力制御 → 位置目標", size=12)
    arrow(ax, (6.9, 1.28), (3.55, 1.28))
    ax.text(5.25, 1.5, r"$\hat{\tau}=k_s(\phi-q)$", ha="center", fontsize=14, color=TEAL)
    ax.plot([11., 11., 2.], [.95, .60, .60], color=TEAL, linewidth=1.6)
    arrow(ax, (2., .60), (2., .93))
    arrow(ax, (1.1, 1.62), (1.1, 2.25))
    ax.text(.1, .18, "ばねは索の摩擦より後で測ります。モーターの推定負荷を、力の測定値へ読み替えません。", fontsize=11)
    ax.text(.1, -.18, "原機の根元1軸駆動を維持する設計案です。ばね・リミッタ・索経路は製作前の校正と評価が必要です。", fontsize=10, color=GRAY)
    save_figure(fig, out / "architecture")


def sizing(finger, out: Path) -> None:
    e = envelope(finger)
    fig, axes = plt.subplots(1, 3, figsize=(12.5, 4.7))
    fig.suptitle("設計値を一緒に満たせるか", fontsize=20, x=.05, ha="left")
    ax = axes[0]
    values = [finger.spring_soft_limit_rad, e["worst_static_slip_deflection_rad"], finger.spring_mechanical_limit_rad]
    ax.barh([2, 1, 0], values, color=[TEAL, ORANGE, GRAY], height=.5)
    ax.set_yticks([2, 1, 0], ["運転用", "滑り開始の上限", "弾性機械域"])
    ax.set_xlim(0, .61)
    ax.set_xlabel("変形角の絶対値 [rad]")
    ax.set_title("ばね・リミッタ", fontsize=13)
    for y, value in zip([2, 1, 0], values):
        ax.text(value+.012, y, f"{value:.3f}", va="center", fontsize=11)
    axes[1].bar([0, 1, 2], [e["required_motor_speed_rad_s_nominal"], e["required_motor_speed_rad_s_low_spring_rate"], e["configured_motor_speed_rad_s"]], color=[TEAL, ORANGE, GRAY], width=.55)
    axes[1].set_xticks([0, 1, 2], ["公称ばね", "ばね下限", "指令上限"])
    axes[1].set_ylim(0, .9)
    axes[1].set_ylabel("モーター角速度 [rad/s]")
    axes[1].set_title("関節の動き＋力の変化", fontsize=13)
    for i, value in enumerate([e["required_motor_speed_rad_s_nominal"], e["required_motor_speed_rad_s_low_spring_rate"], e["configured_motor_speed_rad_s"]]):
        axes[1].text(i, value+.018, f"{value:.3f}", ha="center", fontsize=11)
    axes[2].axis("off")
    axes[2].set_title("巻取り量と出力", fontsize=13)
    lines = [
        f"モーター角幅  {e['motor_excursion_rad']:.3f} rad",
        f"                       {e['motor_excursion_deg']:.2f}°",
        f"各索の行程       {1000*e['single_cable_excursion_m']:.1f} mm",
        f"モーター要求    {e['required_motor_torque_nm_assuming_efficiency']:.3f} N m",
        "                      （効率0.8を仮定）",
        f"ばねの蓄積量   {1000*e['nominal_soft_energy_j']:.1f} mJ",
    ]
    for y, line in zip(np.linspace(.85, .15, len(lines)), lines):
        axes[2].text(.02, y, line, transform=axes[2].transAxes, fontsize=12)
    fig.text(.05, .025, "静的な計算例です。残りの変形余裕、負荷下の速度、熱、反力精度は実測で評価します。", fontsize=10, color=GRAY)
    fig.subplots_adjust(left=.12, right=.98, bottom=.18, top=.80, wspace=.6)
    save_figure(fig, out / "envelope")


def read_csv(path: Path) -> list[dict]:
    text_fields = {"finger", "phase", "motor_model", "fault_reason", "equivalent_force_scope", "basis"}
    with path.open(newline="", encoding="utf-8") as stream:
        return [{key: value if key in text_fields or value == "" else float(value) for key, value in row.items()} for row in csv.DictReader(stream)]


def channel(rows: list[dict], name: str, mirrored: bool = False) -> list[dict]:
    return [row for row in rows if row["finger"] == name and bool(row["mirrored"]) == mirrored]


def response(rows: list[dict], focus: str, out: Path) -> None:
    data = channel(rows, focus)
    t = [row["time_s"] for row in data]
    fig, axes = plt.subplots(3, 1, figsize=(12.0, 7.2), sharex=True)
    fig.suptitle("要求した抵抗と、ばねに残る抵抗", fontsize=20, x=.08, ha="left")
    axes[0].plot(t, [row["q_rad"] for row in data], color=NAVY, label="関節 q")
    axes[0].plot(t, [row["phi_rad"] for row in data], color=ORANGE, label="ばね入力 φ")
    axes[0].set_ylabel("角度 [rad]")
    axes[0].legend(loc="upper left", ncol=2)
    axes[1].plot(t, [-row["tau_target_nm"] for row in data], color=GRAY, linestyle="--", label="計算された要求")
    axes[1].plot(t, [-row["tau_actual_nm"] for row in data], color=TEAL, linewidth=2, label="模擬の出力トルク")
    axes[1].axhline(.10, color=RED, linestyle=":", label="公称ばねの運転上限")
    axes[1].set_ylabel("屈曲への抵抗 [N m]")
    axes[1].set_ylim(-.015, .12)
    axes[1].legend(loc="upper left", ncol=3, fontsize=10)
    axes[2].plot(t, [row["delta_rad"] for row in data], color=ORANGE)
    axes[2].axhline(-.25, color=RED, linestyle=":")
    axes[2].set_ylabel("ばね変形 δ [rad]")
    axes[2].set_xlabel("時刻 [s]")
    for ax in axes:
        ax.axvspan(13, 14, color=RED, alpha=.10)
        ax.grid(axis="x", color="#DCE1E6", linewidth=.7)
        ax.set_xlim(0, 14)
    axes[2].text(13.05, -.04, "停止要求\n力は残る", color=RED, fontsize=10)
    fig.text(.08, .022, "説明用の指定運動＋位置一次遅れです。13秒後は軸が保持される反例。実測・制御安定性の証明ではありません。", fontsize=10, color=GRAY)
    fig.subplots_adjust(left=.10, right=.98, bottom=.10, top=.88, hspace=.18)
    save_figure(fig, out / "response")


def symmetry(rows: list[dict], asymmetric: list[dict], focus: str, out: Path) -> None:
    original, mirror = channel(rows, focus), channel(rows, focus, True)
    variant = [row for row in asymmetric if row["finger"] == focus]
    t = [row["time_s"] for row in original]
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.5))
    fig.suptitle("左右の一致には、機構と設定の対応が必要です", fontsize=19, x=.06, ha="left")
    axes[0].plot(t, [-row["tau_actual_nm"] for row in original], color=TEAL, linewidth=3, label="原側")
    axes[0].plot(t, [-row["tau_actual_nm"] for row in mirror], color=ORANGE, linestyle="--", label="鏡映側（同じ設定）")
    axes[0].set_title("同じ設定：模擬トルクが一致", fontsize=13)
    axes[1].plot(t, [-row["tau_actual_nm"] for row in original], color=TEAL, label="原側の要求上限 0.08 N m")
    axes[1].plot(t, [-row["tau_actual_nm"] for row in variant], color=ORANGE, label="鏡映側だけ 0.04 N m")
    axes[1].set_title("異なる設定：形が鏡像でも応答は異なる", fontsize=13)
    for ax in axes:
        ax.set(xlim=(0, 14), ylim=(-.012, .105), xlabel="時刻 [s]", ylabel="模擬の抵抗トルク [N m]")
        ax.legend(fontsize=10, loc="upper left")
        ax.grid(color="#E3E6EA", linewidth=.6)
    fig.text(.06, .035, "位置と力はS、回転軸は−Sで鏡映します。ここでは校正後の角度とばね条件を対応させています。", fontsize=10, color=GRAY)
    fig.subplots_adjust(left=.08, right=.98, bottom=.18, top=.78, wspace=.28)
    save_figure(fig, out / "symmetry")


def draw_mechanism(ax, row: dict, title: str) -> None:
    ax.clear()
    ax.set(xlim=(-.22, 1.1), ylim=(-.56, .60), aspect="equal")
    ax.axis("off")
    sign = -1 if row["mirrored"] else 1
    q, phi = sign * row["q_rad"], sign * row["phi_rad"]
    ax.set_title(title, fontsize=15, loc="left", pad=8)
    ax.plot([-.13, -.13], [-.24, .24], color=GRAY, linewidth=5)
    ax.plot([-.13, 0], [0, 0], color=GRAY, linewidth=3)
    ax.add_patch(Circle((0, 0), .075, fill=True, facecolor=LIGHT, edgecolor=TEAL, linewidth=2))
    ax.plot([0, .9*math.cos(q)], [0, .9*math.sin(q)], color=NAVY, linewidth=7, solid_capstyle="round")
    ax.plot([0, .62*math.cos(phi)], [0, .62*math.sin(phi)], color=ORANGE, linewidth=3, linestyle="--")
    ax.scatter([.9*math.cos(q)], [.9*math.sin(q)], s=90, color=TEAL, zorder=5)
    angles = np.linspace(phi, q, 100)
    r = .20 + .014 * np.sin(np.linspace(0, 10*math.pi, 100))
    ax.plot(r*np.cos(angles), r*np.sin(angles), color=ORANGE, linewidth=2)
    ax.text(.40, .48, "実線：関節 q    破線：入力 φ", fontsize=10, ha="center", color=GRAY)
    ax.text(.41, -.70, f"δ = {row['delta_rad']:+.3f} rad     τ = {row['tau_actual_nm']:+.3f} N m", fontsize=12, ha="center")
    ax.text(-.12, -.34, "支持部", fontsize=10, ha="center")


def movie(rows: list[dict], focus: str, names: list[str], out: Path, fps: int) -> int:
    original, mirror = channel(rows, focus), channel(rows, focus, True)
    if not original or len(original) != len(mirror):
        raise ValueError("Movie needs matching original and mirrored CSV channels")
    fig = plt.figure(figsize=(12.8, 7.2), dpi=100)
    ax_left = fig.add_axes([.035, .43, .43, .36])
    ax_right = fig.add_axes([.54, .43, .43, .36])
    ax_trace = fig.add_axes([.075, .12, .53, .24])
    ax_status = fig.add_axes([.65, .08, .32, .29])
    fig.text(.035, .95, "XL430と弾性出力で、指の根元へ抵抗を返す", fontsize=22, weight="bold")
    fig.text(.035, .893, "説明用モデル・実測ではありません", color=ORANGE, fontsize=14, weight="bold")
    fig.text(.035, .846, f"構成：{', '.join(names)} ／ 表示：{focus}（物理ID {int(original[0]['physical_id'])}）", fontsize=11)
    fig.text(.65, .846, "根元以外を固定した模式治具", fontsize=11, color=GRAY)
    fig.text(.035, .027, "積分1200 Hz／制御100 Hz（目標値を保持）／映像24 Hz。100 Hzの実機周期・帯域・反力精度は未検証です。", fontsize=10, color=GRAY)
    times = [row["time_s"] for row in original]
    requested = [-row["tau_target_nm"] for row in original]
    actual = [-row["tau_actual_nm"] for row in original]

    def frame(index: int) -> None:
        row = original[index]
        draw_mechanism(ax_left, row, "原側：校正後の座標")
        draw_mechanism(ax_right, mirror[index], "鏡映側：同じ構造・設定")
        ax_trace.clear()
        ax_trace.plot(times, requested, color="#CDD1D5", linestyle="--", linewidth=1.4)
        ax_trace.plot(times[:index+1], requested[:index+1], color=GRAY, linestyle="--", label="要求")
        ax_trace.plot(times[:index+1], actual[:index+1], color=TEAL, linewidth=2.5, label="模擬出力")
        ax_trace.axvspan(13, 14, color=RED, alpha=.10)
        ax_trace.axvline(row["time_s"], color=ORANGE, linewidth=1.2)
        ax_trace.set(xlim=(0, 14), ylim=(-.012, .11), xlabel="時刻 [s]", ylabel="抵抗 [N m]")
        ax_trace.legend(loc="upper left", ncol=2, fontsize=10)
        ax_trace.grid(color="#E0E4E8", linewidth=.6)
        ax_status.clear()
        ax_status.axis("off")
        fault = bool(row["fault_requested"])
        lines = [
            (f"{row['time_s']:05.2f} s   {PHASE[row['phase']]}", NAVY, 15),
            ("停止要求：反力は残ります" if fault else "位置目標を更新中（模擬）", RED if fault else TEAL, 14),
            (f"関節 q   {row['q_rad']:+.3f} rad", NAVY, 12),
            (f"入力 φ   {row['phi_rad']:+.3f} rad", NAVY, 12),
            (f"要求 τ   {row['tau_target_nm']:+.3f} N m", GRAY, 12),
            (f"出力 τ   {row['tau_actual_nm']:+.3f} N m", TEAL, 12),
            ("停止と、機械的な解除は別です。", RED if fault else GRAY, 11),
        ]
        for y, (text, color, size) in zip([1., .79, .60, .45, .30, .15, -.03], lines):
            ax_status.text(0., y, text, color=color, fontsize=size, va="top", transform=ax_status.transAxes)
        if index in (108, 324):
            filename = "keyframe-contact.png" if index == 108 else "keyframe-fault.png"
            fig.savefig(out / "generated" / filename, dpi=100)

    temporary = out / "generated" / "rendering.mp4"
    writer = FFMpegWriter(fps=fps, codec="libx264", bitrate=1800,
                         extra_args=["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
                         metadata={"title": "DOGlove XL430 synthetic mechanism study", "comment": "Not measured hardware motion"})
    with writer.saving(fig, str(temporary), dpi=100):
        for index in range(len(original)):
            frame(index)
            writer.grab_frame()
            if index % 72 == 0:
                print(f"video: {index}/{len(original)} frames", flush=True)
    plt.close(fig)
    temporary.replace(out / "demo.mp4")
    return len(original)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=HERE / "config.json")
    parser.add_argument("--fingers", nargs="+")
    parser.add_argument("--focus")
    parser.add_argument("--out-dir", type=Path, default=HERE)
    parser.add_argument("--no-video", action="store_true")
    args = parser.parse_args()
    design = load_design(args.config)
    names = [f.name for f in design.select(args.fingers)]
    focus = args.focus or ("index" if "index" in names else names[0])
    if focus not in names:
        raise ValueError("Focus must be one of the selected physical fingers")
    configure_fonts()
    out = args.out_dir.resolve()
    generated = out / "generated"
    generated.mkdir(parents=True, exist_ok=True)
    original = simulate(design, names)
    reflected = simulate(design, names, mirrored=True)
    write_csv(original + reflected, out / "demo.csv")
    write_csv(simulate(asymmetric_example(design, focus), [focus], mirrored=True), generated / "asymmetric.csv")
    available_names = [f.name for f in design.fingers]
    pair_names = ["thumb", "ring"] if {"thumb", "ring"}.issubset(available_names) else available_names[:2]
    for case, selected in (("single", [focus]), ("pair", pair_names if len(pair_names) == 2 else []), ("five", available_names)):
        if selected:
            write_csv(simulate(design, selected), generated / f"{case}.csv")
    write_csv(reflected, generated / "mirror.csv")
    (generated / "sizing.json").write_text(json.dumps(summary(design, names), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    if len(pair_names) == 2:
        (generated / "two-finger-summary.json").write_text(json.dumps(summary(design, pair_names), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    # Use the exported CSV itself as the source for every plotted response.
    rows = read_csv(out / "demo.csv")
    asymmetric_rows = read_csv(generated / "asymmetric.csv")
    architecture(generated)
    sizing(design.select([focus])[0], generated)
    response(rows, focus, generated)
    symmetry(rows, asymmetric_rows, focus, generated)
    print("Figures and CSV cases are ready", flush=True)
    frames = 0 if args.no_video else movie(rows, focus, names, out, design.simulation["output_hz"])
    original_focus, mirrored_focus = channel(rows, focus), channel(rows, focus, True)
    manifest = {
        "basis": "synthetic_not_measured", "source_config_sha256": sha256(args.config),
        "study_sha256": sha256(HERE / "study.py"), "generator_sha256": sha256(Path(__file__)),
        "integration_hz": design.simulation["integration_hz"],
        "controller_hz_target_unverified_on_hardware": design.simulation["controller_hz"],
        "video_fps": design.simulation["output_hz"], "video_frames": frames,
        "focus": focus, "selected_names": names,
        "csv_rows": len(rows), "csv_sha256": sha256(out / "demo.csv"),
        "max_mirror_torque_difference_nm": max(abs(a["tau_actual_nm"]-b["tau_actual_nm"]) for a, b in zip(original_focus, mirrored_focus)),
        "max_asymmetric_torque_difference_nm": max(abs(a["tau_actual_nm"]-b["tau_actual_nm"]) for a, b in zip(original_focus, asymmetric_rows)),
        "first_fault_s": next(row["time_s"] for row in original_focus if row["fault_requested"]),
        "final_residual_torque_nm": original_focus[-1]["tau_actual_nm"],
        "video_sha256": None if args.no_video else sha256(out / "demo.mp4"),
        "limits": ["prescribed motion, not human dynamics", "synthetic first-order position lag", "ideal upstream slip limiter", "fault freezes shaft as counterexample", "not a passivity, stability or performance proof"],
    }
    (generated / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
