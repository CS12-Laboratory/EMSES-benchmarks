# EMSES-benchmarks：エージェント向けの手引き

MPIEMSES3D（EMSES）の公開リリースを Camphor（KUDPC System A）で同じ入力・同じ資源の短縮計算として
実行し、メインループの粒子処理速度を比べるリポジトリ。
概要と最新の結果は [README.md](README.md)、計測の手順は [docs/running.md](docs/running.md)、
結果の報告書は [docs/release-history-20261208.md](docs/release-history-20261208.md)。

## 置き場所

| パス | 内容 |
|---|---|
| `scripts/` | 計画・投入・集計のスクリプト（一覧は `docs/running.md` の表） |
| `experiments/exp_<case>/plasma.preinp` | 3ケース（hole、probe、spacecraft）の入力の元 |
| `benchmark-runs/` | ビルド、実行ログ、campaign。Git に入れない。この計算機にだけある |
| `benchmark-runs/20261208-release-history/` | 全リリースの履歴（`releases.json`、`builds/`、`campaigns/`、`trend.csv`） |
| `benchmark-runs/20261208-release-repeats/` | 反復計測の集計（`repeats-summary.csv`、`samples.csv`、エラーバーの図） |
| `results/release-history/20261208/` | 公開する図と集計表（Git に入れる） |
| `../MPIEMSES3D` | MPIEMSES3D のクローン。タグの取得元 |

## 新しいリリースのベンチマークを追加する

「vX.Y.Z のベンチマークを追加して」と頼まれたときの手順。
既存の履歴に、新しいタグを同じ入力・同じ基準版（v4.26.0）で足す。基準版と入力は変えない。
各ケースで基準版と新しいタグを同じ割り当てで実行し、別々の割り当てで3回繰り返す。
コマンドの説明は `docs/running.md` の「新しいリリースの追加」にある。

### 1. カタログに足してビルドと計測を投入する

```bash
module switch SysG SysA          # 下の「環境の注意」を参照
partition=gr10451a
source_repo=../MPIEMSES3D
history=$(realpath benchmark-runs/20261208-release-history)
repeats=$(realpath benchmark-runs/20261208-release-repeats)
tag=vX.Y.Z

git -C "$source_repo" fetch https://github.com/CS12-Laboratory/MPIEMSES3D.git tag "$tag"
gh release list -R CS12-Laboratory/MPIEMSES3D --limit 200 \
  --json tagName,isDraft,isPrerelease,publishedAt > "$history/github-releases-$tag.json"
cp "$history/releases.json" "$history/releases.before-$tag.json"
cp "$repeats/repeats.json" "$repeats/repeats.before-$tag.json"
python3.11 scripts/release-history.py "$history" \
  --published "$history/github-releases-$tag.json" --source-repo "$source_repo" --extend
cat "$history/added.txt"         # 追加されたタグ。未計測の公開タグが他にあればここに並ぶ
# 測らないタグは、--published に渡す JSON から外してから --extend する（v4.29.0〜v4.31.1 は 2026-12-23 に外した）

build_job=$(sbatch --parsable -p "$partition" --rsc p=1:t=16:c=16 -t 0:25:00 \
  -o "$history/logs/build.%j.log" scripts/build-releases.sh \
  "$(realpath "$source_repo")" "$history/builds" "$tag")
echo "$build_job" > "$history/build-$tag-job.txt"

python3.11 scripts/benchmark.py plan "$history/campaigns/$tag" v4.26.0 "$tag" \
  --catalog "$history/releases.json" --build-dir "$history/builds" --repeat 3 --timeout 210
python3.11 scripts/benchmark.py submit "$history/campaigns/$tag" \
  --partition "$partition" --array-parallel 3 --afterany "$build_job" --dry-run
python3.11 scripts/benchmark.py submit "$history/campaigns/$tag" \
  --partition "$partition" --array-parallel 3 --afterany "$build_job"
```

直前のタグとの数％の差を見るには、直前のタグも `plan` に並べて同じ割り当てで測る（v4.33.0 からそうしている）。
環境変数で切り替える機能は `--variant` で測り、版の履歴には入れない（`docs/running.md`）。
開始の時刻は選ばずに投入し、採るかどうかは下の「採用する前に確かめる」で決める。遅いランは時間帯だけでは決まらない
（15:51〜16:01 の計測は、2026-12-23 の v4.34.0 では遅いランが混じって採らず、2026-12-25 の v4.36.0 ではそのまま採れた）。

`plan` は `--catalog` があればビルド前でも作れる。`--afterany` でビルドの後に計測が走る。
計測はケースごとに3要素のアレイ（hole 128ランク・2ノード、probe と spacecraft 112ランク、上限11分）。
2回目の割り当ては実行順を逆にする。
v4.27.0 と v4.27.1 ではビルドが8〜9分、計測が1アレイ要素2〜3分だった。待ち時間はキュー次第。
アレイ要素のジョブ ID は連番にならない。文書にはアレイジョブの ID を書き、要素の ID は `samples.csv` に任せる。

### 2. 採用する前に確かめる

全ジョブの終了後、集計の前に確かめる。

- ビルド: `$history/builds/$tag/` に `mpiemses3D` と `commit.txt` があり、`build.log` にエラーがない。
- 各ラン: `$history/campaigns/$tag/<case>-b1-r<n>/<version>/result.json` の状態が `ok`。
  9ラン×2版が揃っている。`*.slurm.*.log` にも異常がない。
- 物理量: 各ランの `energy` と `pbody` を、同じ割り当ての基準版と `cmp` で比べる。
  直前のタグの campaign（`$history/campaigns/<直前のタグ>/`）の出力とも比べると、差がどの版で入ったか分かる。
  差があれば、出力桁での差か、丸め誤差の水準か、物理的に違うのかを報告書に書く。
  物理結果が違うと判断した組は `$history/physics-review.csv` に記録する。
  `energy` の第2列（電場のエネルギー）は、v4.35.0 から表面にたまった電荷の電場を含むので、v4.34.0 までと値が違う。
  hole の `pbody` は v4.27.0 から v4.26.0 と値が異なる（v4.26.0 は全ステップで 0）。報告書に記載済みで、原因は未調査。
  hole の `pbody` は参照電位の列だけで、v4.36.1 から表面にたまった電荷の電位を含むので、v4.36.0 までと値が違う。
- 失敗や打ち切りは結果から落とさない。再現する不具合は `release-skips.csv` に理由つきで記録する。

### 3. 集計して図を作り直す

```bash
python3.11 scripts/release-history.py "$history" --plot
python3.11 scripts/release-repeats.py extend "$repeats"
python3.11 scripts/release-repeats.py report "$repeats" --plot
```

`extend` は新しいタグを反復計測の対象に加える。`report` は基準版の計測も含めて集計し直すので、
v4.26.0 の中央値・計測回数・ばらつきの値も少し動く。

### 4. 公開する図と表を複製する

```bash
dest=results/release-history/20261208
cp "$history"/{throughput,trend}.png "$repeats"/{throughput,trend}-error-bars.png "$dest/"
for f in "$history"/trend.csv "$history"/physics-review.csv \
         "$repeats"/repeats-summary.csv "$repeats"/samples.csv "$repeats"/variants.csv; do
  sed "s#$PWD/##g" "$f" > "$dest/$(basename "$f")"
done
git diff --stat "$dest"          # 新しいタグと v4.26.0 の行だけが変わっていること
```

### 5. README と報告書を更新する

数値は手で写さず、`$dest` の CSV から計算する。

| 文書の値 | 出どころ |
|---|---|
| 処理速度、速度比、3回の範囲 | `repeats-summary.csv` の `scenario=history` の行（`mpart_per_s_*`、`paired_speed_*`） |
| 状態の内訳、タグ数、組数 | `trend.csv`（`physics-review.csv` にある組は physics mismatch に数える） |
| 3回揃った組の数 | `repeats-summary.csv` で基準版を除く `scenario=history`、`samples=3` の行数 |
| ラン数 | `samples.csv` の行数 |
| ばらつきの表 | 基準版を除く3回揃った組ごとの（最大値−最小値）÷中央値を、ケースごとに中央値にしたもの |
| 基準版の計測回数と範囲 | `repeats-summary.csv` の v4.26.0 の行 |

基準版 v4.26.0 の処理速度の中央値は、README の表、報告書の「要点」、期間ごとの表、「ばらつき」の例、
末尾の表に出る。更新後に古い値を `grep` して、残っていないことを確かめる。

`README.md`:

README は初めて読む人のための概要で、版ごとの経過は書かない（経過は報告書に書く）。

- 冒頭のタグ数と範囲（「N タグ（v0.1.0〜vX.Y.Z）」）
- 「結果」の箇条書き。項目は足さず、「最新の〜は」の行と、速度比の行を書き換える
- 節目の版の表。並べるのは、速さが判別できるほど変わった版と最新の版だけ。
  新しいタグの行を足し、直前の行が節目でなければ消す
- 注意書きのばらつきの値

`docs/release-history-20261208.md`:

- 冒頭のタグ数・範囲・追加計測の説明、「要点」の箇条書き
- 「計測条件」の比較の行
- 状態の表（ok と合計）、有効な組の数、3回揃った組の数、`samples.csv` のラン数
- 期間ごとの表の行
- 「主な変化」に新しいタグの節（速度比の中央値と3回の範囲、ジョブ ID、処理速度の範囲、
  物理量の一致、リリースノートの要点と、ノートが報告する性能との照合）
- 「ばらつき」の表、基準版の計測回数と範囲
- 「ファイル」の `trend.csv` の組数
- 末尾の全タグの表の行

リリースノートは `gh release view "$tag" -R CS12-Laboratory/MPIEMSES3D` で読む。
ノートにない原因は書かない。直前のタグとは別の割り当てで測っているので、
同じ版を別の割り当てで測ったときの幅（処理速度で中央値の14〜23％）より小さい差は「判別できない」と書く。
数％の差を確かめたいときは、2つのタグを同じ割り当てで比べる campaign を別に作る。

### 6. コミット

コミットとプッシュは頼まれたときに行う。1リリースを1コミットにまとめ、メッセージには
ジョブ ID の範囲、ケースごとの速度比の中央値、物理量の照合結果を書く（例: `git show 7ccc46e`）。
スクリプトや手順を変えた場合は別のコミットにする。

## 環境の注意

- ログインノード gardenia の既定は SysG。Camphor に投入する前に `module switch SysG SysA` を実行する。
  シェルの状態が呼び出しごとに消える環境では、`sbatch`・`squeue`・`sacct` を呼ぶたびに同じ行で実行する。
  `module switch ... | tail` のようにパイプへ繋ぐとサブシェルで実行され、切り替わらない。
  切り替えないと `invalid partition specified` や `Invalid job id specified` になる。
- 使えるパーティションは `spartition` で確かめる。追加計測は `gr10451a` を使ってきた。
- `benchmark.py plan` は既存の campaign ディレクトリに上書きしない。やり直すときは別の名前にする。
- 計画・投入・集計・作図はログインノードで動かせる（`release-history.py --plot` で約1分）。
  作図の前に `export MPLBACKEND=Agg` を設定する。MPI の計測は必ず Slurm で投入する。
- 図の作成には matplotlib、入力の生成には `preinp`（camptools）が要る。Python は `python3.11`。
- `.github/workflows/compare_all.yml` は旧い gprof 比較（`results/exp_*`）用で、この手順とは別。
