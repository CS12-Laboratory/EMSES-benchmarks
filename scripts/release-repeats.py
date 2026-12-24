#!/usr/bin/env python3
"""Repeat successful EMSES release benchmarks and report their observed spread."""
import argparse
import csv
import importlib.util
import math
import shutil
from collections import defaultdict
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import benchmark


def load_history():
    spec = importlib.util.spec_from_file_location(
        "release_history", Path(__file__).with_name("release-history.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HISTORY = load_history()
SUPPLEMENTS = ("alternate-hole", "grounded-spacecraft")
JOB_SETTINGS = ("case", "ranks", "grid", "initial_particles", "steps", "decomposition")
REPEATS = 3


def cohorts(history):
    for plan in sorted((history / "campaigns").glob("*/plan.json")):
        yield "history", plan.parent
    for scenario in SUPPLEMENTS:
        if (history / scenario / "plan.json").is_file():
            yield scenario, history / scenario


def read_trials(scenario, cohort, reference_tag, variants=False):
    plan = benchmark.read_json(cohort / "plan.json")
    if plan["reference"] != reference_tag:
        raise ValueError(f"{cohort}: expected reference {reference_tag}")
    for job in plan["jobs"]:
        results = {}
        for tag in job["versions"]:
            if tag in plan.get("environment", {}) and not variants:
                continue
            result = cohort / job["key"] / tag / "result.json"
            if not result.is_file():
                continue
            row = benchmark.read_json(result)
            launch_time = row.get("wall_s")
            if row["status"] in ("failed", "timeout"):
                HISTORY.note_fatal_error(cohort, row)
                if not row["reason"].startswith("ERROR@lu_"):
                    HISTORY.recover_completed_loop(cohort, row)
            if row["status"] in HISTORY.VALID_TIMINGS:
                row["launch_s"] = launch_time or row["loop_s"] + 55
                row["input_file"] = str(result.with_name("plasma.inp"))
                row["cohort"] = str(cohort)
                row["job_key"] = job["key"]
                row["scenario"] = scenario
                results[tag] = row
        reference = results.get(reference_tag)
        for row in results.values():
            if reference and reference["input_sha256"] == row["input_sha256"]:
                row["paired_speed"] = reference["loop_s"] / row["loop_s"]
                row["reference_loop_s"] = reference["loop_s"]
            yield row, job


def read_summary(history):
    with (history / "trend.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    references = {row["reference"] for row in rows if row["reference"]}
    if len(references) != 1:
        raise ValueError(f"{history}: expected one reference release")
    return rows, references.pop()


def prepare(history, output):
    old, reference_tag = read_summary(history)
    release_order = {row["version"]: i for i, row in enumerate(old)}
    history_rows = {(row["case"], row["version"]): row for row in old}
    trials = defaultdict(list)
    for scenario, cohort in cohorts(history):
        for row, job in read_trials(scenario, cohort, reference_tag):
            tag, case = row["version"], row["case"]
            if scenario == "history" and history_rows[case, tag]["status"] not in HISTORY.VALID_TIMINGS:
                continue
            trials[scenario, case, tag].append((row, job))

    output.mkdir(parents=True)
    groups = defaultdict(list)
    targets = []
    builds = {}
    for (scenario, case, tag), options in trials.items():
        if tag == reference_tag:
            continue
        if scenario == "history":
            variant = history_rows[case, tag]["input_variant"]
            expected = benchmark.digest(Path(variant)) if variant else None
            options = [(row, job) for row, job in options
                       if (row["input_sha256"] == expected if expected else not row.get("input_variant"))]
        if not options:
            raise ValueError(f"No archived input for {scenario}/{case}/{tag}")
        chosen, job = max(options, key=lambda item: int(item[0]["job_id"]))
        fingerprint = chosen["input_sha256"]
        settings = {key: job.get(key) for key in JOB_SETTINGS}
        if not settings["decomposition"]:
            settings["decomposition"] = benchmark.setting(Path(chosen["input_file"]).read_text(), "nodes", 3)
        binary = history / "builds" / tag / "mpiemses3D"
        if not binary.is_file():
            raise FileNotFoundError(binary)
        if tag not in builds:
            builds[tag] = dict(binary=str(binary), sha256=benchmark.digest(binary), commit=chosen["commit"])
        keep = [row for row, _ in options if row["input_sha256"] == fingerprint
                and row.get("binary_sha256") == builds[tag]["sha256"] and "paired_speed" in row]
        keep = sorted({r["job_id"]: r for r in keep}.values(), key=lambda r: int(r["job_id"]))[:REPEATS]
        cost = max(row["launch_s"] for row, _ in options)
        target = dict(scenario=scenario, case=case, version=tag, input_sha256=fingerprint,
                      binary_sha256=builds[tag]["sha256"], seed=keep)
        targets.append(target)
        remaining = REPEATS - len(keep)
        if remaining:
            tier = "long" if cost > 900 else "medium" if cost > 275 else "standard"
            variant_name = "adjusted" if chosen.get("input_variant") else "default"
            group = (scenario, case, variant_name, fingerprint, tier)
            groups[group].append((tag, remaining, cost, chosen["input_file"], settings))

    reference = history / "builds" / reference_tag / "mpiemses3D"
    builds[reference_tag] = dict(binary=str(reference), sha256=benchmark.digest(reference),
                                 commit=(reference.parent / "commit.txt").read_text().strip())
    campaigns = []
    for index, ((scenario, case, variant_name, fingerprint, tier), members) in enumerate(
            sorted(groups.items()), 1):
        campaign = output / "campaigns" / f"{case}-{variant_name}-{tier}-{index:02}"
        (campaign / "inputs").mkdir(parents=True)
        shutil.copyfile(benchmark.__file__, campaign / "benchmark.py")
        _, _, _, source, settings = members[0]
        shutil.copyfile(source, campaign / "inputs" / f"{case}.inp")
        size = 6 if tier == "standard" else 1
        peak = max(item[2] for item in members)
        timeout = max(365, math.ceil(peak * 1.3 + 45))
        jobs = []
        estimated_seconds = []
        for repeat in range(1, max(item[1] for item in members) + 1):
            pending = sorted((item for item in members if item[1] >= repeat),
                             key=lambda item: (-item[2], release_order[item[0]]))
            count = math.ceil(len(pending) / size)
            for block in range(1, count + 1):
                batch = pending[block - 1::count]
                ordered = [reference_tag, *(item[0] for item in batch)]
                if repeat % 2:
                    ordered.reverse()
                jobs.append(dict(settings, block=block, repeat=repeat,
                                 key=f"{case}-b{block}-r{repeat}", versions=ordered,
                                 input_sha256=fingerprint, input_overrides={}))
                estimated_seconds.append(120 + sum(item[2] for item in batch))
        selected = {tag for job in jobs for tag in job["versions"]}
        plan = dict(reference=reference_tag, builds={tag: builds[tag] for tag in sorted(selected)},
                    jobs=jobs, timeout=timeout, excluded=[])
        benchmark.write_json(campaign / "plan.json", plan)
        minutes = math.ceil(max(timeout + 210, max(estimated_seconds) * 1.5 + 90) / 60)
        parallel = 4 if tier in ("standard", "long") else 2
        campaigns.append(dict(scenario=scenario, campaign=str(campaign), minutes=minutes,
                              parallel=parallel, jobs=len(jobs), estimated_seconds=sum(estimated_seconds)))
    benchmark.write_json(output / "repeats.json", dict(history=str(history), targets=targets, campaigns=campaigns))
    print(f"{len(targets)} release/case targets, {sum(REPEATS - len(t['seed']) for t in targets)} new candidate runs")
    for item in campaigns:
        print(f"{Path(item['campaign']).name}: {item['jobs']} jobs, up to {item['minutes']} min each, "
              f"about {item['estimated_seconds'] / 60:.0f} allocation-min in total")


def submit(output, partition, dry_run):
    for item in benchmark.read_json(output / "repeats.json")["campaigns"]:
        benchmark.submit(SimpleNamespace(
            campaign=Path(item["campaign"]), partition=partition, minutes=item["minutes"],
            dry_run=dry_run, array_parallel=item["parallel"], afterany=[]))


def extend(output):
    """Adopt history results for releases added after the repeat plan was made."""
    plan = benchmark.read_json(output / "repeats.json")
    history = Path(plan["history"])
    summary, reference_tag = read_summary(history)
    valid = {(row["case"], row["version"]) for row in summary
             if row["status"] in HISTORY.VALID_TIMINGS and not row["input_variant"]}
    known = {(t["scenario"], t["case"], t["version"]) for t in plan["targets"]}
    trials = defaultdict(dict)
    for scenario, cohort in cohorts(history):
        if scenario != "history":
            continue
        for row, _ in read_trials(scenario, cohort, reference_tag):
            key = scenario, row["case"], row["version"]
            if (row["version"] != reference_tag and key not in known
                    and (row["case"], row["version"]) in valid and "paired_speed" in row
                    and not row.get("input_variant")):
                trials[key][row["job_id"]] = row
    if not trials:
        print("No new release/case results to adopt")
        return
    for (scenario, case, tag), rows in sorted(trials.items()):
        binary = benchmark.digest(history / "builds" / tag / "mpiemses3D")
        runs = sorted((r for r in rows.values() if r.get("binary_sha256") == binary),
                      key=lambda r: int(r["job_id"]))[:REPEATS]
        if not runs:
            raise ValueError(f"{case}/{tag}: no run matches the archived executable")
        if len({r["input_sha256"] for r in runs}) != 1:
            raise ValueError(f"{case}/{tag}: runs use different inputs")
        plan["targets"].append(dict(scenario=scenario, case=case, version=tag,
                                    input_sha256=runs[0]["input_sha256"], binary_sha256=binary,
                                    seed=runs))
        print(f"{case} {tag}: {len(runs)} of {REPEATS} runs")
    benchmark.write_json(output / "repeats.json", plan)


def variant_rows(history, reference_tag):
    """Runs of a release with environment variables, against its default run in the same allocation."""
    groups = defaultdict(list)
    for scenario, cohort in cohorts(history):
        if scenario != "history":
            continue
        environment = benchmark.read_json(cohort / "plan.json").get("environment", {})
        trials = [row for row, _ in read_trials(scenario, cohort, reference_tag, variants=True)]
        default = {(row["job_id"], row["version"]): row for row in trials}
        for row in trials:
            base = default.get((row["job_id"], row["version"].partition("+")[0]))
            if row["version"] in environment and base:
                row["speed_vs_default"] = base["loop_s"] / row["loop_s"]
                row["default_loop_s"] = base["loop_s"]
                groups[row["case"], row["version"]].append(row)
    order = list(benchmark.CASES)
    for (case, label), runs in sorted(groups.items(), key=lambda item: (item[0][1], order.index(item[0][0]))):
        runs.sort(key=lambda row: int(row["job_id"]))
        out = dict(case=case, version=label, samples=len(runs),
                   environment=" ".join(f"{k}={v}" for k, v in runs[0]["environment"].items()),
                   job_ids=" ".join(row["job_id"] for row in runs))
        for metric in ("speed_vs_default", "paired_speed", "mpart_per_s", "loop_s", "default_loop_s"):
            values = [row[metric] for row in runs if metric in row]
            if values:
                out.update({metric + "_median": median(values), metric + "_min": min(values),
                            metric + "_max": max(values)})
        yield out


def write_csv(path, rows, fields):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def plot_report(path, rows, metric, reference_tag):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(len(benchmark.CASES), figsize=(16, 9), sharex=True)
    for case, ax in zip(benchmark.CASES, axes):
        case_rows = [r for r in rows if r["scenario"] == "history" and r["case"] == case]
        center = metric + "_median"
        ax.set_title(case, loc="left")
        ax.grid(axis="y", alpha=0.22)
        if metric == "paired_speed":
            ax.axhline(1, color="#8694a3", linestyle="--", linewidth=1)
        full = []
        for x, row in enumerate(case_rows):
            if row["samples"] >= REPEATS and center in row:
                full.append((x, row))
            elif center in row:
                ax.plot(x, row[center], marker="o", markerfacecolor="none",
                        color="#b36136", markersize=4)
        if full:
            positions, records = zip(*full)
            values = [row[center] for row in records]
            low = [val - r[metric + "_min"] for val, r in zip(values, records)]
            high = [r[metric + "_max"] - val for val, r in zip(values, records)]
            ax.errorbar(positions, values, yerr=[low, high], fmt="o",
                        markersize=3.4, capsize=2, color="#08776c", ecolor="#759795",
                        elinewidth=1, label="At least 3 runs")
        ax.set_ylim(bottom=0)
        ax.set_ylabel("Speed / " + reference_tag if metric == "paired_speed" else "Mpart/s")
    tags = [r["version"] for r in case_rows]
    landmarks = {"v0.9.0", "v1.0.0", "v2.0.0", "v3.0.0", "v4.0.0", "v4.7.0", "v4.16.3"}
    fixed = {0, len(tags) - 1, *(i for i, tag in enumerate(tags) if tag in landmarks)}
    ticks = sorted(fixed | {i for i in range(8, len(tags), 8)
                            if all(abs(i - j) >= 4 for j in fixed)})
    axes[-1].set_xticks(ticks, [tags[i] for i in ticks], rotation=40, ha="right")
    title = "Same-allocation speed ratio" if metric == "paired_speed" else "Main-loop particle throughput"
    fig.suptitle(f"EMSES releases · {title}")
    fig.text(0.5, 0.935, "Points are medians. Bars span the observed minimum to maximum. "
             "Open points have fewer than 3 runs.", ha="center", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.91))
    temporary = path.with_suffix(".tmp.png")
    fig.savefig(temporary, dpi=160)
    plt.close(fig)
    temporary.replace(path)


def report(output, plot):
    plan = benchmark.read_json(output / "repeats.json")
    history = Path(plan["history"])
    history_rows, reference_tag = read_summary(history)
    targets = {(t["scenario"], t["case"], t["version"]): t for t in plan["targets"]}
    samples = {key: {row["job_id"]: row for row in target["seed"]} for key, target in targets.items()}
    reference_samples = defaultdict(list)
    for scenario, cohort in cohorts(history):
        for row, _ in read_trials(scenario, cohort, reference_tag):
            if row["version"] == reference_tag and not row.get("input_variant"):
                reference_samples[scenario, row["case"], reference_tag].append(row)
    reference_hashes = {key: rows[0]["input_sha256"] for key, rows in reference_samples.items()}
    reference_sha = benchmark.digest(history / "builds" / reference_tag / "mpiemses3D")
    for item in plan["campaigns"]:
        scenario = item["scenario"]
        for row, _ in read_trials(scenario, Path(item["campaign"]), reference_tag):
            key = scenario, row["case"], row["version"]
            if "paired_speed" not in row:
                continue
            if row["version"] == reference_tag:
                if row["input_sha256"] == reference_hashes.get(key):
                    reference_samples[key].append(row)
            else:
                target = targets[key]
                if (row["input_sha256"] != target["input_sha256"]
                        or row["binary_sha256"] != target["binary_sha256"]):
                    raise ValueError(f"{key}: input or executable does not match the archived run")
                samples[key][row["job_id"]] = row

    for key, rows in reference_samples.items():
        samples[key] = {r["job_id"]: r for r in rows
                        if r["input_sha256"] == reference_hashes[key]
                        and r.get("binary_sha256") == reference_sha}
    rows = [dict(scenario="history", **{key: r[key] for key in ("case", "version", "status")})
            for r in history_rows]
    rows.extend(dict(scenario=scenario, case=case, version=tag, status="ok")
                for scenario, case, tag in samples if scenario != "history")
    metrics = ("paired_speed", "mpart_per_s", "loop_s")
    raw = []
    for row in rows:
        key = row["scenario"], row["case"], row["version"]
        runs = sorted(samples.get(key, {}).values(), key=lambda r: int(r["job_id"]))
        if row["version"] != reference_tag:
            runs = runs[:REPEATS]
        row["samples"] = len(runs)
        row["job_ids"] = " ".join(r["job_id"] for r in runs)
        raw.extend(runs)
        for metric in metrics:
            values = [r[metric] for r in runs if metric in r]
            if values:
                row.update({metric + "_median": median(values), metric + "_min": min(values),
                            metric + "_max": max(values)})
    write_csv(output / "samples.csv", raw,
              ("scenario", "case", "version", "commit", "status", "job_id", "nodes", "cohort",
               "job_key", "input_sha256", "binary_sha256", "steps", "ranks", "grid",
               "initial_particles", "processed_particles", "reference_loop_s", *metrics))
    write_csv(output / "repeats-summary.csv", rows,
              ("scenario", "case", "version", "status", "samples", "job_ids",
               *(f"{metric}_{stat}" for metric in metrics for stat in ("median", "min", "max"))))
    extra = list(variant_rows(history, reference_tag))
    if extra:
        write_csv(output / "variants.csv", extra,
                  ("case", "version", "environment", "samples", "job_ids",
                   *(f"{metric}_{stat}" for metric in ("speed_vs_default", "paired_speed", "mpart_per_s",
                                                       "loop_s", "default_loop_s")
                     for stat in ("median", "min", "max"))))
    if plot:
        for filename, metric in (("trend-error-bars.png", "paired_speed"),
                                 ("throughput-error-bars.png", "mpart_per_s")):
            plot_report(output / filename, rows, metric, reference_tag)
    for case in benchmark.CASES:
        keys = [key for key in targets if key[1] == case]
        complete = sum(len(samples[key]) >= REPEATS for key in keys)
        print(f"{case}: {complete}/{len(keys)} candidate workloads have {REPEATS} runs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("history", type=Path)
    plan.add_argument("output", type=Path)
    launch = commands.add_parser("submit")
    launch.add_argument("output", type=Path)
    launch.add_argument("--partition", required=True)
    launch.add_argument("--dry-run", action="store_true")
    adopt = commands.add_parser("extend", help="Add releases measured after the repeat plan")
    adopt.add_argument("output", type=Path)
    results = commands.add_parser("report")
    results.add_argument("output", type=Path)
    results.add_argument("--plot", action="store_true")
    args = parser.parse_args()
    if args.command == "plan":
        prepare(args.history.resolve(), args.output.resolve())
    elif args.command == "submit":
        submit(args.output.resolve(), args.partition, args.dry_run)
    elif args.command == "extend":
        extend(args.output.resolve())
    else:
        report(args.output.resolve(), args.plot)


if __name__ == "__main__":
    main()
