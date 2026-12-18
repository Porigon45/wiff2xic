# WIFF2からXICを抽出してSVGを作成

## 基本の使い方

以下は、実験フォルダが `D:\LCMS\261023` の例です。このリポジトリのフォルダでコマンドを実行します。プロジェクトの指定は Windows 版 Python 3.12 以降です。

### 1. WIFF2からTXTを作る

WIFF2の読み込みには、`msconvert.exe` を含む64ビット版の [ProteoWizard](https://proteowizard.sourceforge.io/download.html) が必要です。

```powershell
py wiff2_xic.py "D:\LCMS\261023"
```

既定で m/z **330.060** と **348.0704** の MS1 XIC をそれぞれ **±0.005 Da** で抽出し、`実験フォルダ\data` に `試料名-330060.txt` と `試料名-3480704.txt` を出力します。実験フォルダを `run_wiff2_xic.bat` にドラッグ＆ドロップしても抽出できます。

ピーク一覧も必要な場合は `-threshold` を指定します。数値はピーク頂点の強度の下限です。`auto` は試料ごとに、指定した全m/zのXICで最も高い強度の **5%** を共通の閾値にします。ピーク一覧は既定で `実験フォルダ\peak` に保存します。

```powershell
py wiff2_xic.py "D:\LCMS\261023" -threshold 500
py wiff2_xic.py "D:\LCMS\261023" -threshold auto
```

すでにピーク一覧がある場合は、`--peak-dir` で別の保存先を指定すると既存のXICから別の閾値で一覧を作れます。既存の一覧とXICを再生成する場合は `--overwrite` を指定します。

### 2. TXTからSVGを作る

作図CLIとラッパーを使うPython環境に、NumPy、pandas、Matplotlibを入れます。面積正規化 (`--normalize area`) で使う `numpy.trapz` は NumPy 2.4 で削除されているため、下の例では 2.4 未満を指定します。 [NumPy 2.4 リリースノート](https://numpy.org/doc/2.4/release/2.4.0-notes.html#removal-of-deprecated-functions-and-arguments)

```powershell
py -m pip install "numpy<2.4" pandas matplotlib
py plot_chrom.py "D:\LCMS\261023"
py plot_chrom-sum.py "D:\LCMS\261023"
```

両方とも既定で `実験フォルダ\svg\<保存名>.svg` に図を保存し、対応するリストを `実験フォルダ\config\<保存名>-list.txt` に出力します。`--list` を省略した場合は `config\<保存名>-list.txt`（なければ `data` フォルダ内の全 `.txt`）を読み込みます。`plot_chrom.py` は1ファイルずつ別の段に描き、`plot_chrom-sum.py` は同じラベルの線を個別のまま同じ段に重ねます。実験フォルダの代わりに `data` フォルダや `config\<保存名>-list.txt` も直接指定できます。

### 3. ローカルWebで選択・プレビューする

```powershell
py plot_chrom_ui.py "D:\LCMS\261023"
```

ブラウザで、描画するTXTを選び、順序、ラベル、色、X軸範囲を調整します。ファイル一覧では `Shift+クリック` で範囲を一括 ON/OFF でき、プレビュー画面にマウスをホバーするとその位置の X 値と各トレースの `Intensity` を確認できます。「重ねない」「ラベルで重ねる」「すべて重ねる」を切り替え、「SVG を保存」を押すと `実験フォルダ\svg\<ファイル名>.svg` と `実験フォルダ\config\<ファイル名>-list.txt` を同時に保存します（同名ファイルが既に存在する場合は上書き確認ダイアログを表示）。フォルダ引数を省略した場合は画面から選べます。終了は起動したターミナルで `Ctrl+C` です。Web UI は Python 標準ライブラリで動作します。

#### Cloudflare Pages で静的公開する（`web/`）

`web/` フォルダに、Python サーバー不要でブラウザ内だけで完結する静的版（`index.html` / `styles.css` / `js/*.js`）を用意しています。実験データは外部サーバーに送信されません。

- **Cloudflare Pages 設定**: Build command は空欄、Build output directory に `web` を指定してデプロイします。
- **ローカルでの動作確認**: `py -m http.server -d web 8080` を実行し、`http://127.0.0.1:8080/` を開きます。
- Chrome / Edge では「フォルダを開く」から実験フォルダを選ぶと、`svg\` と `config\` への直接保存（上書き確認付き）に対応します。他ブラウザではダウンロード保存に自動切替します。

### 4. ラッパーで抽出と作図をまとめて実行する

```powershell
py wiff2_plot.py "D:\LCMS\261023"
py wiff2_plot.py "D:\LCMS\261023" -threshold auto
py wiff2_plot.py "D:\LCMS\261023" --skip-xic --xmin 3 --xmax 5 --outname overlay
```

`wiff2_plot.py` は `wiff2_xic.py`、`plot_chrom-sum.py` の順に実行します。既存のTXTを使い、`config\<保存名>-list.txt` を編集した後などに再作図する場合は `--skip-xic` を指定します。

## コマンドのオプション

`obsolute: ` は、通常の手順では使う機会が少なく、主に既存のコマンドや過去の出力との互換性のために使う指定です。表に記載した指定は現在も利用できます。

### `wiff2_xic.py`

| オプション | 既定値 | 用途 |
| --- | --- | --- |
| `FOLDER` | 必須 | `.wiff2` のある実験フォルダ。 |
| `--targets MZ [MZ ...]` | `330.060 348.0704` | 抽出する中心 m/z を空白区切りで指定。 |
| `--tolerance-da DA` | `0.005` | 質量窓の半幅（Da）。`--tolerance-ppm` と併用不可。 |
| `--tolerance-ppm PPM` | 未指定 | 質量窓の半幅を各中心 m/z に対する ppm で指定。 |
| `--output-dir DIR` | `FOLDER\data` | XIC（`.txt`）の出力先。 |
| `--peak-dir DIR` | `FOLDER\peak` | `-threshold` 指定時のピーク一覧の出力先。XIC出力先を変更した場合、名前が `data` のフォルダなら同階層の `peak`、それ以外ならその中の `peak`。 |
| `--msconvert PATH` | 自動検出 | `msconvert.exe` のパスを指定。自動検出では環境変数 `MSCONVERT_EXE`、`PATH`、インストール先を確認。 |
| `--centroid` | オフ | MS1にベンダーのセントロイド化を適用。プロファイルXICを比較するときは既定のまま使う。 |
| `--recursive` | オフ | サブフォルダのWIFF2も対象にする。出力先は共通のため、入力ファイルのベース名は重複させない。 |
| `--overwrite` | オフ | 既存のXICを置き換える。ピーク一覧は `-threshold` 指定時に置き換える。 |
| `--workers N` | CPU数と4の小さい方 | 変換の並列数の上限。逐次実行する場合は `1`。 |
| `-threshold N` または `-threshold auto` | 未指定（XICのみ出力） | ピーク一覧を出力。`N` は0以上の強度、`auto` は試料ごとの最大XIC強度の5%。別名は `--threshold`。`obsolute: ` `--peak-min-height` は既存コマンド用の別名。 |
| `--peak-baseline {none,linear}` | `none` | `none` は検出区間の強度をそのまま台形積分。`obsolute: ` `linear` は、区間の両端を結ぶ直線を差し引く従来の面積を再計算する場合に使用。 |
| `--peak-min-area N` | `100` | ピーク採用に必要なベースライン差し引き後の最小面積（`counts·s`）。面積の出力方式にかかわらず適用。 |
| `--peak-min-points N` | `3` | ピーク区間内に必要な強度が正のスキャン数。 |
| `-h`, `--help` | — | ヘルプを表示。 |

XICの列は `Time`（分）と `Intensity` です。プロファイル抽出では、窓内の強度に、質量窓の両端に隣接する窓外の点をTOF軸（√m/z）上で按分して加えます。セントロイドデータでは窓内の強度を合計します。

ピーク一覧の列は `Time`（頂点時刻、分）、`Area`（`counts·s`）、`Height`、`StartTime`、`EndTime` です。`-threshold` と合わせて、最小面積と最小点数の条件も適用します。積分区間・頂点時刻・検出条件はスクリプト独自のため、SCIEXのピーク一覧とは差が出ることがあります。

### `plot_chrom.py` / `plot_chrom-sum.py`

| オプション | 既定値 | 用途 |
| --- | --- | --- |
| `TARGET` | — | 実験フォルダ、TXTのあるフォルダ、またはリストファイル。通常は実験フォルダを指定。 |
| `--output-dir DIR`, `-o DIR` | 通常は `FOLDER\svg` | SVG・PNGの出力先。入力が名前 `data` のフォルダなら同階層の `svg`、それ以外のデータフォルダならその中の `svg`。 |
| `--list FILE` | `config\<保存名>-list.txt`（なければ `data` の全 `.txt`） | 別のリストを指定。`TARGET` がリストファイルの場合は併用不可。`--list` 単独でも指定できる。 |
| `--xmin X` | 保持時間なら `0`、それ以外はデータの最小値 | X軸の下限。`obsolute: ` `--tmin` はクロマトグラム用の既存コマンドで使える別名。 |
| `--xmax X` | 保持時間なら `10`、それ以外はデータの最大値 | X軸の上限。`obsolute: ` `--tmax` はクロマトグラム用の既存コマンドで使える別名。 |
| `--normalize {none,max,area}` | `none` | 線ごとの正規化。`none` は生強度、`max` は最大値、`area` は面積で割る。 |
| `--linewidth N` | `2.0` | 線幅。 |
| `--decimate N` | `1` | N点ごとに描画。`1` は全点。 |
| `--figwidth N` | `9.0` | 図の幅（インチ）。 |
| `--rowheight N` | `1.2` | 1段あたりの高さ（インチ）。 |
| `--xlabel TEXT` | 自動判定 | X軸ラベル。 |
| `--outname NAME` | `chromatogram` / `chromatogram-sum` | 拡張子を除いた保存名。 |
| `--png` | オフ | SVGとともにPNGも保存。 |
| `--root DIR` | スクリプトのあるディレクトリの親 | `obsolute: ` 旧フォルダ構成で `--run` を使う場合の起点。現在は `TARGET` で入力先を直接指定できる。 |
| `--user NAME` | `plot_chrom.py` では旧方式の `--run` と組み合わせて必須。`plot_chrom-sum.py` では `hori` | `obsolute: ` 旧フォルダ構成の `data\USER\RUN` と `result\USER\RUN` で使う利用者名。 |
| `--run NAME` | 未指定 | `obsolute: ` 旧フォルダ構成の `data\USER\RUN` から読み、`result\USER\RUN` に保存するための実験名。位置引数 `TARGET` を使わない場合に有効。 |
| `-h`, `--help` | — | ヘルプを表示。 |

#### `list.txt` の書き方

1行に1ファイルを記載します。`plot_chrom.py` はファイル名と任意のラベル、`plot_chrom-sum.py` とローカルWeb UIはさらに任意の色を読みます。列はタブで区切り、ラベルが空欄の場合は拡張子を除いたファイル名が使われます。空行と `#` で始まる行は読み飛ばします。以下は `plot_chrom-sum.py` とローカルWeb UI向けの例です。

```text
sample1-330060.txt	m/z 330.060	#2474b5
sample2-330060.txt	m/z 330.060	#e0722e
```

SVG 保存時に `config\<保存名>-list.txt` として同じ内容が自動出力されます。

### `plot_chrom_ui.py`

| オプション | 既定値 | 用途 |
| --- | --- | --- |
| `[FOLDER]` | 未指定 | 起動時に読み込む実験フォルダまたは `data` フォルダ。 |
| `--host HOST` | `127.0.0.1` | Webサーバーの待受アドレス。 |
| `--port PORT` | `0`（空きポートを自動選択） | Webサーバーの待受ポート。 |
| `--no-browser` | オフ | ブラウザの自動起動を省略。ターミナルに表示されるURLを開く。 |
| `-h`, `--help` | — | ヘルプを表示。 |

### `wiff2_plot.py`

| オプション | 既定値 | 用途 |
| --- | --- | --- |
| `FOLDER` | 必須 | 実験フォルダ。`--skip-xic` でもこのフォルダを指定する。 |
| `--data-dir DIR` | `FOLDER\data` | 抽出先兼作図時の入力データフォルダ。 |
| `--peak-dir DIR` | 通常は `FOLDER\peak` | `-threshold` 指定時のピーク一覧の出力先。既定値は抽出コマンドと同じ。 |
| `--svg-dir DIR` | `FOLDER\svg` | SVG・PNGの出力先。 |
| `--skip-xic` | オフ | 既存のTXTとリストを使って作図のみ実行。 |
| `--continue-on-xic-error` | オフ | 抽出に失敗してもリストが存在すれば作図する。作図が成功した場合も抽出の終了コードを返す。 |
| `--targets`, `--tolerance-da`, `--tolerance-ppm` | 抽出コマンドと同じ | 中心 m/z と質量窓を `wiff2_xic.py` に渡す。 |
| `--msconvert`, `--centroid`, `--recursive`, `--overwrite`, `--workers` | 抽出コマンドと同じ | 変換と出力の各設定を `wiff2_xic.py` に渡す。 |
| `-threshold N` または `-threshold auto` | 未指定（ピーク一覧の出力なし） | ピーク出力を指定して強度閾値を `wiff2_xic.py` に渡す。別名は `--threshold`。`obsolute: ` `--peak-min-height` は既存コマンド用の別名。 |
| `--peak-baseline`, `--peak-min-area`, `--peak-min-points` | 抽出コマンドと同じ | ピーク検出と面積の設定を `wiff2_xic.py` に渡す。`obsolute: ` `--peak-baseline linear` は従来の出力面積で比較するときに使用。 |
| `--list FILE` | データフォルダの `list.txt` | 作図に使うリストを `plot_chrom-sum.py` に渡す。 |
| `--xmin X`, `--xmax X` | 作図コマンドと同じ | X軸範囲を渡す。`obsolute: ` `--tmin` と `--tmax` はクロマトグラム用の既存コマンドで使える別名。 |
| `--normalize`, `--linewidth`, `--decimate`, `--figwidth`, `--rowheight`, `--xlabel` | 作図コマンドと同じ | 描画設定を `plot_chrom-sum.py` に渡す。 |
| `--outname NAME`, `--png` | `chromatogram-sum`、PNGはオフ | 保存名と追加PNG出力を `plot_chrom-sum.py` に渡す。 |
| `-h`, `--help` | — | ヘルプを表示。 |

### `run_wiff2_xic.bat`

| 引数 | 既定値 | 用途 |
| --- | --- | --- |
| `FOLDER` | 必須 | 実験フォルダ。ドラッグ＆ドロップでも指定できる。 |
| `[OPTIONS...]` | `wiff2_xic.py` と同じ | 追加オプションはそのまま `wiff2_xic.py` に渡す。 |
