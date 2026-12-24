# EMSES release benchmarks

MPIEMSES3D（EMSES）のリリースを Camphor（KUDPC System A）で同じ入力・同じ資源の短縮計算として実行し、
ESSES（静電モード）のメインループの粒子処理速度を比べる。
公開リリース116タグ（v0.1.0〜v4.28.0、v4.32.0〜v4.34.0）を計測した（2026-12-08〜24）。
v4.29.0〜v4.31.1 の7タグは計測していない。

![EMSES release history: main-loop particle throughput](results/release-history/20261208/throughput.png)

各版の初回計測の処理速度。下端の四角は状態（ok、異常終了、210秒での打ち切り、物理差異、メインループのみ計測）。
3回の中央値と範囲は [`throughput-error-bars.png`](results/release-history/20261208/throughput-error-bars.png)、
v4.26.0 に対する速度比は [`trend-error-bars.png`](results/release-history/20261208/trend-error-bars.png)。
v4.34.0 以降の hole は、それより前の版と計算の内容が一部違う（下の表の ※）。
v4.33.0 の点は、v4.34.0 と一緒に測り直した分を含む6回の中央値で、下の表の値（最初の3回）と少し違う。

## 2026-12 の結果

- v4.34.0 は v4.33.0 と同程度。処理速度は hole 1006、probe 2698、spacecraft 2552 Mpart/s。
  同じ割り当てで測った v4.33.0 とのメインループの時間の差は、3回の中央値で3ケースとも 1％ 以内。
  hole は3回が 18％ 長い、1％ 長い、20％ 短いと分かれ、判別できない。
- **v4.34.0 の hole の注記**: この計測の hole の入力は、計算する1000ステップの間に電流を1回も出力しない。
  基準版の v4.26.0 から v4.33.0 までは平均のために毎ステップ電流を配分していたが、v4.34.0 は出力に使わない配分を省く。
  そのため hole では、v4.34.0 の方が計算の量が少ない。もし速く出ても、粒子の push が速くなったことや、
  電流を出力する計算が速くなることは意味しない。
- v4.33.0 は v4.26.0 より、同じ割り当てでの速度比の中央値で hole 1.94 倍、probe 2.95 倍、spacecraft 4.54 倍速い。
  処理速度は hole 1004、probe 2675、spacecraft 2557 Mpart/s。同じ割り当てで測った v4.32.0 に比べ、
  メインループの時間は probe で 24％、spacecraft で 31％ 短い（3回の中央値。3回とも同じ向き）。
  hole は3回が 9％ 短い、14％ 長い、25％ 短いと分かれ、判別できない。
- v4.32.0 は v4.28.0 と同程度。処理速度は hole 917、probe 2026、spacecraft 1769 Mpart/s。
- v4.28.0 は v4.26.0 より、同じ割り当てでの速度比の中央値で hole 1.91 倍、probe 2.26 倍、spacecraft 3.15 倍速い。
  処理速度は hole 917、probe 2027、spacecraft 1751 Mpart/s。probe と spacecraft は v4.27.0〜v4.27.2 より
  21〜30％、17〜20％ 高く、同じ版を別の割り当てで測った幅より大きい。hole の差（2〜6％）は判別できない。
- v4.27.2 は v4.27.1 と同程度。処理速度は hole 865、probe 1563、spacecraft 1454 Mpart/s。
  v4.27.1 との処理速度の差（2.6〜3.7％）はこの計測では判別できない。
- v4.27.1 は v4.27.0 と同程度。処理速度は hole 898、probe 1619、spacecraft 1492 Mpart/s、
  v4.26.0 に対する速度比の中央値は hole 1.69、probe 1.80、spacecraft 2.66。
  v4.27.0 との処理速度の差（0.4〜3.1％）はこの計測では判別できない。
- v4.27.0 は v4.26.0 より、同じ割り当てでの速度比の中央値で hole 1.71 倍、probe 1.87 倍、spacecraft 2.77 倍速い。
  処理速度は hole 904、probe 1671、spacecraft 1498 Mpart/s で、v4.25.0 の3.6〜5.5倍（処理速度の中央値の比）。
- v4.26.0 は v4.25.0 より、同じ割り当てでの速度比の中央値で hole 1.64 倍、probe 2.63 倍、spacecraft 1.92 倍速い。
- v0.1.7（2022-10）で3ケースとも約4割遅くなり、v4.25.0 まで大きくは回復しなかった。
  v4.26.0 で hole と spacecraft は v0.1.x と同程度に戻り、probe は v0.1.x の1.6倍以上になった。
  v4.27.0 は3ケースとも v0.1.x を上回る（hole 1.7倍以上、probe 3.0倍以上、spacecraft 2.8倍以上）。
- v0.8.0〜v1.1.1 には大きく遅い版がある（probe の v0.9.x は v4.26.0 の0.02倍）。
- probe の v4.8.0〜v4.13.10 と spacecraft の v4.7.0〜v4.16.2 は異常終了または打ち切りで計測値がない。
- 同じ版の3回の幅は処理速度の中央値の14〜23％。十数％以内の版間差はこの計測では判別できない。

主な版の処理速度（3回の中央値、Mpart/s）。括弧内は同じ割り当てでの v4.26.0 に対する速度比の中央値。
基準版 v4.26.0 は全計測（各ケース66〜79回）の中央値。

| タグ | 公開日 | hole | probe | spacecraft |
|---|---|---:|---:|---:|
| v0.1.6 | 2022-08-10 | 396 (1.11) | 510 (0.59) | 529 (1.12) |
| v0.1.7 | 2022-10-20 | 305 (0.68) | 289 (0.34) | 347 (0.65) |
| v2.0.0 | 2025-05-26 | 361 (0.82) | 346 (0.38) | 322 (0.72) |
| v3.7.2 | 2026-03-09 | 306 (0.60) | 317 (0.37) | 306 (0.58) |
| v4.20.0 | 2026-10-15 | 277 (0.56) | 340 (0.38) | 274 (0.50) |
| v4.25.0 | 2026-11-30 | 253 (0.61) | 338 (0.38) | 270 (0.52) |
| v4.26.0 | 2026-12-07 | 475 (1.00) | 884 (1.00) | 516 (1.00) |
| v4.27.0 | 2026-12-09 | 904 (1.71) | 1671 (1.87) | 1498 (2.77) |
| v4.27.1 | 2026-12-09 | 898 (1.69) | 1619 (1.80) | 1492 (2.66) |
| v4.27.2 | 2026-12-09 | 865 (1.88) | 1563 (1.91) | 1454 (3.07) |
| v4.28.0 | 2026-12-09 | 917 (1.91) | 2027 (2.26) | 1751 (3.15) |
| v4.32.0 | 2026-12-19 | 917 (1.78) | 2026 (2.23) | 1769 (3.15) |
| v4.33.0 | 2026-12-22 | 1004 (1.94) | 2675 (2.95) | 2557 (4.54) |
| v4.34.0 | 2026-12-23 | 1006 (2.25)※ | 2698 (3.07) | 2552 (4.55) |

※ 電流の配分を省いて計算している（上の注記）。v4.34.0 の速度比が v4.33.0 より高いのは、
割り当てごとの速さの揺れによる。同じ割り当ての v4.33.0 の速度比は hole 2.20、probe 3.06、spacecraft 4.57。

全タグの値、失敗・打ち切りの内訳、ばらつき、短縮計測の妥当性は
[docs/release-history-20261208.md](docs/release-history-20261208.md) にまとめた。

## 計測ケース

各ケースの格子、初期粒子数、MPI 領域分割は `experiments/exp_<case>/plasma.preinp` に揃えた。
短縮版は新規計算から下表のステップ数だけ進め、最終粒子スナップショットの保存を無効にする。

| ケース | 格子 | 初期粒子数（入力、2種合計） | MPI × OpenMP | ノード | 短縮ステップ | 元のステップ |
|---|---:|---:|---:|---:|---:|---:|
| hole | 32 × 32 × 256 | 26,214,400 | 128 × 1 | 2 | 1,000 | 100,000 |
| probe | 128 × 128 × 126 | 206,438,400 | 112 × 1 | 1 | 150 | 20,000 |
| spacecraft | 128 × 128 × 126 | 264,241,152 | 112 × 1 | 1 | 120 | 10,000 |

処理速度は、処理した実粒子の延べ数をメインループの秒数で割った値（Mpart/s）。
速度比は、同じ割り当てで測った基準版のメインループ秒を比較版のメインループ秒で割った値。

## 使い方

```bash
module switch SysG SysA
partition=gr10451a
build_dir=benchmark-runs/releases

# タグごとにビルド（計算ノードで実行）
mkdir -p "$build_dir"
for tag in v4.26.0 v4.25.0; do
  sbatch -p "$partition" --rsc p=1:t=16:c=16 -t 0:25:00 \
    -o "$build_dir/build.%j.log" scripts/build-releases.sh ../MPIEMSES3D "$build_dir" "$tag"
done

# ビルドの完了後、先頭タグを基準版として計画・投入し、全ジョブの完了後に集計
campaign=benchmark-runs/release-comparison
python3.11 scripts/benchmark.py plan "$campaign" v4.26.0 v4.25.0 --build-dir "$build_dir"
python3.11 scripts/benchmark.py submit "$campaign" --partition "$partition"
python3.11 scripts/benchmark.py report "$campaign" --plot
```

全リリースの推移（`release-history.py`）、反復計測とエラーバー（`release-repeats.py`）、
新しいリリースの追加、計測区間の確認、結果の保存までの手順は [docs/running.md](docs/running.md)。

## 構成

```
experiments/exp_<case>/       ケースの入力テンプレート（plasma.preinp）
scripts/                      ビルド、計測、集計、作図
release-skips.csv             計測から外す既知の不具合（version,case,reason）
results/release-history/      全リリース計測の図と集計表（日付ごと）
results/exp_<case>/           旧 gprof 計測
docs/                         計測手順と結果の説明
benchmark-runs/               ビルドと実行ログ（Git 管理外）
```

## 旧 gprof 計測

`results/exp_*/` にある gprof ログは過去のプロファイリング結果（`-pg` ビルド）。
図は `make compare_all` で再生成でき、`main` への push 時に GitHub Actions でも更新される。

| hole | probe | spacecraft |
|---|---|---|
| [図](results/exp_hole/gprof_compare_hole.png) | [図](results/exp_probe/gprof_compare_probe.png) | [図](results/exp_spacecraft/gprof_compare_spacecraft.png) |
