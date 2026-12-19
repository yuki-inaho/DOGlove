---
name: doglove-solidcraft
description: DOGlove のモーター取付部、軸間距離や指リンクを SolidCraft で再設計し、交換前後の形状を検査するときに使う。
---

# SolidCraftで交換部品を設計する

作業対象はリポジトリ内の新規設計。既存の対話画面を初期化しない。
[公式の設計手順](https://github.com/tangency-labs/solidcraft/tree/dc2f545cac2794954d54abe3f5c57ca59f0559f4/skills) と実行する版の仕様を区別する。

## 入力を確定する

1. [設計判断](../../docs/design/README.md) から指名・物理ID・出力軸の正方向を拾う。CADはmm、反力計算はm。機種ごとに外形、出力軸中心、穴中心、穴径、締結深さ、配線と工具の占有域、出典と公差を表にする。未測定なら検討用と明記し製造図にはしない。
2. 取付面をXY、板厚を+Zとし、原点と座標変換を決める。穴位置の期待値は入力図面から独立に記録。中心間隔、縁までの残り肉、最小肉厚、軸の同心、全姿勢での干渉を受入項目にする。例の板は左下原点、24×36×3、直径2.4の貫通穴、X中心12±pitch/2、Y中心6,30。縁までの最小肉は14で3.8、18で1.8 mm。いずれも仮想の寸法確認板で実機のねじ配置ではない。
3. [公式配布](https://github.com/tangency-labs/solidcraft/releases) の solidcraft-cli を使う。Linux AppImage は展開後の squashfs-root/usr/bin を PATH に追加できる。以下は0.64.0で確認。版が違えば同梱ガイドとコマンド定義を優先し、再検証する。

## 生成と検査

リポジトリ直下で実行する。出力先は未使用の名前にする。

```sh
solidcraft-cli --version
solidcraft-cli skill solidcraft-modeling reference.md
solidcraft-cli commands --id solid.hole
solidcraft-cli eval skills/doglove-solidcraft/plate.json
uv run --no-project python skills/doglove-solidcraft/verify.py /tmp/new-gauge
```

[plate.json](plate.json) は parameters.add → solid.box → solid.hole の順。[verify.py](verify.py) は run の厳格検査で plate.sc と p14.step を生成し、保存設計を再読込して pitch=18 で p18.step を出す。eval は --param-check 非対応。設計変更には JSON を複製し、固定値を名前付き寸法へ移す。軸穴は軸中心を基準に従属させる。出力先を分けて一変数ずつ振り、境界外の値も試す。

**見逃し対策**　穴が移動しても体積と穴数は同じ。必ずSTEPの円筒面から軸線・半径を取り直し、旧品を新版として渡した負例が落ちることを確認する。円筒の基準点は板外にも置けるのでZ値を板厚と解釈しない。付属検査器はこの版の鉛直穴4本の出力専用。別の形状では対象面、貫通、深さ、組立干渉を別途確認する。

## 改善の記録

不一致時は元入力と版、期待・実測、最初に外れた工程を保存する。定義不一致は commands で照合、穴が外れる場合は基準面と式を確認し、許容誤差を拡げず再生成する。成功した基準例と失敗した対照を同じ版で再実行し、検査・本書・作業書へ差分を戻す。指を間引いたら残す指の名と軸心も比較する。STEPだけでなく編集可能なJSONとsc、検査結果、未検証の組立条件を添える。

### XL430で確認した事項（2026年12月19日）

- 本環境の0.64.0 CLIでは半透明の占有域を含むsnapshotが、終了値0でも黒一色になった。
  不透明の色分けへ変更すると解消した。画像の保存成功だけで承認せず、単色出力の
  拒否と目視を行う。幾何検査と描画確認は別に記録する。
- 0.64.0のCLI `document.inspect` は `sketch_counts` を使う。MCP側の
  `inspect_design` の `sketches` をコマンドJSONへ移すと、`--param-check strict` が
  不明なキーとして拒否する。同梱の説明と実コマンドのスキーマを区別し、検査を弱めず修正する。
- 2溝ドラムは二重円のスケッチを押し出して切り取る。生成器の体積だけでは、溝の幅・
  軸方向位置・取付穴の一致を判定しない。STEPを読み戻した穴検査に加え、円エッジの
  半径と軸方向座標を検査する。`docs/design/xl430/cad/build_cad.py` のSTEP読取部は
  この版の解析的な円の出力専用であり、任意のSTEP検査器ではない。
- 包絡体や配線空間に既定材料の密度が自動で付く場合がある。CLIの質量欄を実部品の
  重量として採用しない。未確定の索固定・締結・荷重経路がある形状には製造承認を付けない。
