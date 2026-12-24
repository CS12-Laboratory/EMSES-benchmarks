# 計測の手順

Camphor（KUDPC System A）で MPIEMSES3D のリリースをビルドし、短縮計算で比べる手順。
ケースの格子・粒子数・MPI 分割は [README](../README.md#計測ケース) の表を参照。
2026-12 の結果は [release-history-20261208.md](release-history-20261208.md) にまとめた。

## 構成

各ケースは新規計算から決まったステップ数だけ進め、最終粒子スナップショットの保存を無効にする。
場・電流・粒子の診断設定は `experiments/exp_<case>/plasma.preinp` に従う。
短縮版は初期の粒子移動・堆積、場の計算、MPI 通信を含む。
probe と spacecraft は500ステップ間隔の処理を通過しない。
長時間に進むにつれ粒子数や通信負荷が変わるケースや、周期的なソート・診断 I/O を含む比較には
`--steps` で長い計測を用意し、`--timeout` と `submit --minutes` も合わせて設定する。

ケースごとに一つの割り当てで最大3版（基準版＋比較2版）を順に実行する。
3ケースを同時投入し、計算ノードを確保してから全ジョブが完了するまで約10分を目標とする。
1ランの上限は既定200秒、ジョブの上限は11分。
比較版が3つ以上なら同じ基準版を含む割り当てを追加する。
キュー待ち、初回ビルド、繰り返し計測、追加割り当ての実行待ちは計算時間と別に扱う。

| スクリプト | 役割 |
|---|---|
| `scripts/build-releases.sh` | タグごとのクローンとビルド（Slurm ジョブとして実行） |
| `scripts/build-release-array.sh` | タグ一覧を Slurm アレイでビルド |
| `scripts/benchmark.py` | campaign の計画（`plan`）、投入（`submit`）、実行（`run`）、集計（`report`） |
| `scripts/run-benchmark.sh` | 計算ノードで実行環境を読み込んで `benchmark.py run` を起動 |
| `scripts/release-history.py` | 公開リリース一覧からの計画と、全リリースの推移の集計・作図 |
| `scripts/release-repeats.py` | 有効に計測できた組の反復計測と、中央値・範囲の集計・作図 |

## リリースの用意

`preinp`（camptools）、Python 3.11 以上、Camphor の Intel Classic、Intel MPI、HDF5、FFTW と
MPIEMSES3D が各タグで要求するビルドツールを使う。図の作成には matplotlib が必要。
System A を選択して、`spartition` で実行可能なパーティションを確認する。
以下のパーティションと MPIEMSES3D のパスは実行環境に合わせる。

```bash
module switch SysG SysA
partition=gr10451a
source_repo=../MPIEMSES3D
build_dir=benchmark-runs/releases

mkdir -p "$build_dir"
for tag in v4.26.0 v4.25.0 v3.7.2 v4.24.0 v4.20.0; do
  sbatch -p "$partition" --rsc p=1:t=16:c=16 -t 0:25:00 \
    -o "$build_dir/build.%j.log" scripts/build-releases.sh \
    "$source_repo" "$build_dir" "$tag"
done
```

ビルドはタグのコミットを別ディレクトリにチェックアウトし、各タグの通常の `make build` を使う。
古いタグがログインノード名でビルド環境を選ぶ場合は、作業コピーの選択条件に
Camphor の計算ノード名を追加して差分を `host-routing.patch` に残す。
各版のソース・コミット・ビルドログ・依存の Git リビジョン・実行ファイルを `$build_dir/<tag>/` に残す。
失敗を再試行するときは新しいビルド先を使う。古いタグが未固定の依存に頼る場合は
`build.log` を確認し、依存のリビジョンを記録できるビルドを用意する。
同等の環境でビルド済みなら `<tag>/mpiemses3D` と `<tag>/commit.txt` を用意して利用できる。
この比較には `make build` の最適化バイナリを使う。旧 `make bench` の `-pg` ビルドは gprof 用。

## 計測と集計

```bash
campaign=benchmark-runs/release-comparison
python3.11 scripts/benchmark.py plan "$campaign" v4.26.0 v4.25.0 v3.7.2 v4.24.0 v4.20.0 \
  --build-dir "$build_dir"
python3.11 scripts/benchmark.py submit "$campaign" --partition "$partition" --dry-run
python3.11 scripts/benchmark.py submit "$campaign" --partition "$partition"

# 全ジョブの完了後
python3.11 scripts/benchmark.py report "$campaign" --plot
```

同じ版を環境変数つきでもう一度測るには、`plan` に `--variant タグ+名前:変数=値` を付ける
（例: `--variant v4.35.0+weights:MPIEMSES3D_REGION_COST_WEIGHTS=on`）。その版の既定の計測の隣で、同じ割り当ての中で走る。
版の履歴（`trend.csv`、`repeats-summary.csv`、`samples.csv`、図）には入れず、
`release-repeats.py report` が `variants.csv` に、同じ割り当ての既定の計測との比と一緒に出す。

`plan` の先頭タグが既定の基準版。`--case probe` はケースの絞り込み、`--repeat 2` は独立した
割り当てでの繰り返し（偶数回は実行順を反転）。再計測は別の campaign ディレクトリに保存する。
既知の不具合や入力非互換は `release-skips.csv` に記録する。別の除外表は
`plan --skip FILE.csv` で指定できる。CSV の列は `version,case,reason` で、
`case` が `*` の行は全ケースに適用する。理由には再現条件や障害の記録を添える。
ビルドがない組は `unavailable`、起動失敗・最終ステップや計測値の欠落は `failed`、
打ち切りは `timeout`、ジョブの結果がまだない組は `not_recorded` として集計に残る。

`summary.csv` にメインループ秒、1ステップ当たりのミリ秒、処理した実粒子の延べ数と
毎秒百万粒子数、起動から終了までの秒数を出す。`speedup.png` は同じ割り当て内の基準版に対する
メインループの速度比を示す。同じ入力と基準版で別に投入した campaign は
`report --include OTHER_CAMPAIGN` で合わせて集計できる。
基準版が失敗した割り当てでも、成功した版の実測値は CSV に残す。
実行ログの格子・初期粒子数・最終ステップが計画と一致することを確認してから計測値を採用する。
入力と実行ファイルの SHA-256、ジョブ ID、ノード、標準出力・標準エラーは campaign 内に残す。
シミュレーション出力は各ラン専用の一時ディレクトリに出し、ランの終了時に片付ける。

## 計測区間の確認

短縮版で得られた速度比を、既定の500ステップ間隔の粒子ソートを含む区間と照合できる。
次の例では probe と spacecraft の550ステップを使い、各ケースで2版を同じ割り当てで実行する。

```bash
long_campaign=benchmark-runs/release-length-check
python3.11 scripts/benchmark.py plan "$long_campaign" v4.26.0 v4.25.0 \
  --build-dir "$build_dir" --case probe --case spacecraft \
  --steps probe=550 --steps spacecraft=550 --timeout 650
python3.11 scripts/benchmark.py submit "$long_campaign" --partition "$partition" --minutes 18
python3.11 scripts/benchmark.py report "$long_campaign" --plot
```

1ランの上限は650秒とする。550ステップでは旧版の終了処理が長くなることがあり、
2026-12-08 の試走では550秒の上限に達した（[結果](release-history-20261208.md#短縮計測の妥当性)）。

## 全リリースの性能推移

公開リリースの一覧と各タグのコミットから計画する。ビルド済みのタグはコミットを照合して再利用できる。

```bash
gh release list -R CS12-Laboratory/MPIEMSES3D --limit 200 \
  --json tagName,isDraft,isPrerelease,publishedAt > /tmp/emses-published-releases.json
history=benchmark-runs/release-history
python3.11 scripts/release-history.py "$history" \
  --published /tmp/emses-published-releases.json --source-repo "$source_repo" \
  --reuse-builds "$build_dir"
```

生成される `pinned.txt`、`unpinned.txt`、`legacy.txt` はビルドアレイの入力。
以下は依存が固定されている版の投入例。他の一覧も同じ手順で投入できる。
`EMSES_BUILD_PATCH_DIR` を指定すると、該当する `<tag>.patch` をビルド用クローンだけに
適用し、差分をログと一緒に保存する。2026-12-08 に使った差分は
`results/release-history/20261208/patches/` にある。

```bash
partition=hpa,gr10451a
history=$(realpath "$history")
count=$(wc -l < "$history/pinned.txt")
build_job=$(sbatch --parsable -p "$partition" --rsc p=1:t=16:c=16 -t 0:16:00 \
  --array="0-$((count-1))%10" -o "$history/logs/build.%A_%a.log" \
  scripts/build-release-array.sh "$history/pinned.txt" \
  "$PWD/scripts/build-releases.sh" "$(realpath "$source_repo")" "$history/builds")

mapfile -t tags < "$history/pinned.txt"
python3.11 scripts/benchmark.py plan "$history/campaigns/pinned" v4.26.0 "${tags[@]}" \
  --catalog "$history/releases.json" --build-dir "$history/builds" --comparisons 6 --timeout 210
python3.11 scripts/benchmark.py submit "$history/campaigns/pinned" \
  --partition "$partition" --array-parallel 2 --afterany "${build_job%%;*}" --minutes 28

python3.11 scripts/release-history.py "$history" --plot
```

各割り当てで基準版と最大6つの比較版を順に実行する。ビルドの成否を問わず測定へ進み、
実行可能な版を計測する。既存の比較を取り込む場合は同じ入力と基準版の campaign へのリンクを
`campaigns/` に置く。推移は `trend.csv`、速度比の `trend.png`、粒子処理速度の
`throughput.png` に出力する。
版間の速度比は同じ割り当ての値を使い、失敗・未計測も全リリースの表に残す。
全ステップのタイマーが出力された後に異常終了した場合は `loop_only` とし、メインループ時間を採用する。

入力の版別指定には `plan --input-overrides DIR` を使う。ファイルは
`DIR/<tag>/<case>.inp` に置く。格子・初期粒子数・MPI 領域分割を照合し、
使用した入力を各ランに保存する。全版の MPI 領域分割を変える場合は
`--nodes hole=4,8,4` のように指定できる。MPI ランク数は共通とする。

物理条件、格子、粒子数、MPI 分割を共通にし、`isort` などの効率化設定は各リリースの
既定値を使う。ランごとに `energy`、`pbody` と粒子数を保存し、同じ計測ステップで
基準版からの差を集計する。旧版では終了時スナップショットが保存されることがあるため、
版間の推移にはメインループ時間を使う。起動・終了処理を含む時間も CSV に保存する。
物理結果が異なることを確認した組は `physics-review.csv` の `version,case,reason` で記録する。
図では別の記号で表示し、速度の線はその組を通さない。

## 反復計測とエラーバー

履歴で有効に計測できた組を対象に、同じ入力と実行ファイルで、基準版との同一割り当てでの
比較を3回集める。条件が一致する既存の計測を使い、足りない回数を別の割り当てで実行する。
初期版の hole の代替分割と spacecraft の接地条件も、それぞれの入力で反復する。

```bash
history=benchmark-runs/20261208-release-history
repeats=benchmark-runs/20261208-release-repeats
python3.11 scripts/release-repeats.py plan "$history" "$repeats"
python3.11 scripts/release-repeats.py submit "$repeats" --partition gr10451a
python3.11 scripts/release-repeats.py report "$repeats" --plot
```

`trend-error-bars.png` は同一割り当てでの速度比、`throughput-error-bars.png` は
粒子処理速度の中央値を示す。エラーバーは実測した最小値と最大値を結ぶ。
3回揃っていない点は白抜きで示す。`repeats-summary.csv` に測定回数と集計値、
`samples.csv` に各測定のジョブID、入力のハッシュ、メインループ時間を記録する。

## 新しいリリースの追加

既存の履歴と同じ入力・基準版で、新しく公開されたタグだけを計測して推移に加える。
各ケースで基準版と新しいタグを同じ割り当てで実行し、別々の割り当てで3回繰り返す。

```bash
module switch SysG SysA
partition=gr10451a
source_repo=../MPIEMSES3D
history=$(realpath benchmark-runs/20261208-release-history)
repeats=$(realpath benchmark-runs/20261208-release-repeats)
tag=v4.27.0

# 公開済みリリースのうち、カタログにないタグを追加する（added.txt に一覧を書く）
git -C "$source_repo" fetch https://github.com/CS12-Laboratory/MPIEMSES3D.git tag "$tag"
gh release list -R CS12-Laboratory/MPIEMSES3D --limit 200 \
  --json tagName,isDraft,isPrerelease,publishedAt > "$history/github-releases-$tag.json"
python3.11 scripts/release-history.py "$history" \
  --published "$history/github-releases-$tag.json" --source-repo "$source_repo" --extend

sbatch -p "$partition" --rsc p=1:t=16:c=16 -t 0:25:00 -o "$history/logs/build.%j.log" \
  scripts/build-releases.sh "$(realpath "$source_repo")" "$history/builds" "$tag"

# ビルドの完了後
python3.11 scripts/benchmark.py plan "$history/campaigns/$tag" v4.26.0 "$tag" \
  --catalog "$history/releases.json" --build-dir "$history/builds" --repeat 3 --timeout 210
python3.11 scripts/benchmark.py submit "$history/campaigns/$tag" \
  --partition "$partition" --array-parallel 3

# 全ジョブの完了後
python3.11 scripts/release-history.py "$history" --plot
python3.11 scripts/release-repeats.py extend "$repeats"
python3.11 scripts/release-repeats.py report "$repeats" --plot
```

`release-history.py --extend` は既存のカタログに新しいタグを足す。基準版や入力は変えない。
`release-repeats.py extend` は、反復計測の計画を作った後に履歴へ加わったタグと
ケースの組を、同じ割り当てで基準版と比べた計測（最大3回）とともに対象へ加える。
`report` はそれらを含めて中央値と範囲を集計し直す。基準版の計測回数も増える。

## 結果の保存

`benchmark-runs/` はビルド・実行ログを含むため Git に入れない。
公開する図と集計表は `results/release-history/<日付>/` に複製する。
CSV の campaign パスはリポジトリからの相対パスに直す。

```bash
dest=results/release-history/20261208
mkdir -p "$dest/patches"
cp "$history"/{throughput,trend}.png "$repeats"/{throughput,trend}-error-bars.png "$dest/"
for f in "$history"/trend.csv "$history"/physics-review.csv \
         "$repeats"/repeats-summary.csv "$repeats"/samples.csv; do
  sed "s#$PWD/##g" "$f" > "$dest/$(basename "$f")"
done
cp "$history"/patches/*.patch "$dest/patches/"
```
