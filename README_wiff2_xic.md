# WIFF2からXICのTXTを一括作成

`wiff2_xic.py`は、指定フォルダー内の全`.wiff2`を読み、次のXICを既定で抽出します。

- m/z 330.060 → `試料名-330060.txt` / ピーク一覧 `試料名-330060-peak.txt`
- m/z 348.0704 → `試料名-3480704.txt` / ピーク一覧 `試料名-3480704-peak.txt`

TXTはSCIEXから出力した見本と同じ、タブ区切りの2列です。

```text
Time	Intensity
0.00335	0
...
```

`-peak.txt` には検出されたピークの保持時間（分）・面積（`counts·s`）・高さ・積分開始/終了時間がタブ区切りで出力されます（`list.txt` には含めません）。

```text
Time	Area	Height	StartTime	EndTime
3.3604	14080.36	3977	3.295	3.63
```

## 必要なもの

1. Windows版Python 3.10以降
2. 64-bit版ProteoWizard（`msconvert.exe`を含むもの）

ProteoWizard公式ダウンロード：<https://proteowizard.sourceforge.io/download.html>

WIFF2は暗号化コンテナなので、Pythonだけで直接復号せず、ProteoWizardに同梱されたSCIEXリーダーを使用します。Python側に追加パッケージは不要です。

## 実行方法

PowerShellまたはコマンドプロンプトで次を実行します。

```powershell
py wiff2_xic.py "C:\Users\porig\Documents\laboratory\LCMS\261111_rny1d-23cAMP-0-check"
```

または、WIFF2が入ったフォルダーを`run_wiff2_xic.bat`へドラッグ＆ドロップします。

結果は既定で次のフォルダーへ保存されます。

```text
C:\Users\porig\Documents\laboratory\LCMS\261111_rny1d-23cAMP-0-check\data
```

同じ出力フォルダー内に、`plot_chrom-sum.py`用の`list.txt`（出力フォルダー内の`.txt`ファイル名を1行ごとに並べた一覧）も作成されます。

既存TXTおよび`list.txt`は上書きしません。置き換える場合は`--overwrite`を付けます。

```powershell
py wiff2_xic.py "C:\path\to\folder" --overwrite
```

`msconvert.exe`が自動検出されない場合は場所を指定します。

```powershell
py wiff2_xic.py "C:\path\to\folder" `
  --msconvert "C:\Program Files\ProteoWizard\ProteoWizard 3.0\msconvert.exe"
```

## 質量許容幅

既定は各ターゲットの±0.01 Daです。

```powershell
py wiff2_xic.py "C:\path\to\folder" --tolerance-da 0.01
```

ppmで指定することもできます。

```powershell
py wiff2_xic.py "C:\path\to\folder" --tolerance-ppm 10
```

SCIEX OSで作成したXICと完全一致させるには、SCIEX OS側で使用した抽出幅と同じ値にしてください。抽出幅が不明な場合は、既存の`by4742t30h5-330060.txt`と比較して調整します。

## その他の指定

ターゲットを変更：

```powershell
py wiff2_xic.py "C:\path\to\folder" --targets 330.060 348.0704
```

SCIEXのベンダー・ピークピッキングを適用：

```powershell
py wiff2_xic.py "C:\path\to\folder" --centroid
```

通常はまず`--centroid`なしで既存TXTと比較してください。プロファイル／セントロイドの違いによって強度が変わる可能性があります。

並列ワーカー数を変更（既定は最大 4 並列。負荷を抑えたい場合は `1`、さらに速めたい場合は `6` など）：

```powershell
py wiff2_xic.py "C:\path\to\folder" --workers 6
```

ヘルプ：

```powershell
py wiff2_xic.py --help
```

## クロマトグラムの作図（`plot_chrom.py` / `plot_chrom-sum.py`）

同じ実験フォルダーを指定すると、`FOLDER\data\list.txt` と同フォルダー内の `.txt` を読み込み、`FOLDER\svg\` に SVG を出力します（`data` フォルダーや `list.txt` のパスを直接渡すこともできます）。

```powershell
py plot_chrom.py "D:\LCMS\261023" --tmin 0 --tmax 10
py plot_chrom-sum.py "D:\LCMS\261023" --tmin 0 --tmax 10
```

出力先を変える場合は `--output-dir`、別のリストファイルを使う場合は `--list` を指定します。

## 抽出から作図までの一括実行（`wiff2_plot.py`）

`wiff2_xic.py`（`FOLDER\data\` への抽出＋`list.txt` 作成）と `plot_chrom-sum.py`（`FOLDER\svg\` への SVG 出力）を 1 コマンドで実行できます。

```powershell
python wiff2_plot.py "D:\LCMS\261023" --tmin 0 --tmax 10
```

`list.txt` を編集したあとに作図だけやり直す場合は `--skip-xic` を付けます。

```powershell
python wiff2_plot.py "D:\LCMS\261023" --skip-xic --tmin 0 --tmax 10 --outname overlaid
```

## ローカル Web UI での選択・プレビュー・SVG 保存（`plot_chrom_ui.py`）

ブラウザー上で `data` フォルダを読み込み、チェックボックスでファイル選択・重ね合わせ設定・色指定（未指定時はランダムで異なる色を自動割り当て）・リアルタイム SVG プレビュー・`svg\` フォルダへの保存ができます（Python 標準ライブラリのみで動作）。

```powershell
py plot_chrom_ui.py
```

初期フォルダを指定して起動することもできます。

```powershell
py plot_chrom_ui.py "D:\LCMS\261023"
```
