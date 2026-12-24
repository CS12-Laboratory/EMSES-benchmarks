#!/usr/bin/env python3
"""Summarize version coverage, performance and physics checks for a release sweep."""
import argparse
import csv
import math
import os
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

import benchmark

METRICS = ("loop_s", "ms_per_step", "mpart_per_s", "speedup", "wall_s",
           "final_electrons", "final_ions", "field_energy", "electron_energy", "ion_energy", "body_potential")
PHYSICS = ("final_electrons", "final_ions", "field_energy", "electron_energy", "ion_energy", "body_potential")
FIELDS = ("version", "published_at", "commit", "case", "status", "reason", "build_group",
          "samples", "reference", "snapshot_samples", "input_variant", *METRICS,
          *(f"{name}_delta_percent" for name in PHYSICS), "job_ids", "campaign")
STATUS_COLORS = {
    "ok": "#007b73",
    "not_recorded": "#d5dbe2",
    "unavailable": "#91643f",
    "failed": "#b43d41",
    "timeout": "#ce851b",
    "skipped": "#756aa8",
    "physics_mismatch": "#a9438c",
    "loop_only": "#427c9e",
}

VALID_TIMINGS = {"ok", "loop_only"}


def published_releases(published):
    releases = [item for item in benchmark.read_json(published)
                if not item["isDraft"] and not item["isPrerelease"]
                and benchmark.TAG.fullmatch(item["tagName"])]
    releases.sort(key=lambda item: tuple(map(int, item["tagName"][1:].lstrip(".").split("."))))
    if not releases:
        raise ValueError("No published simulation release tags")
    return releases


def make_catalog(root, source, published, reuse, extend=False):
    def git(*args):
        return subprocess.check_output(["git", "-C", source, *args], text=True).strip()

    releases = published_releases(published)
    if extend:
        # Append newly published tags to an existing sweep with the same reference.
        catalog = benchmark.read_json(root / "releases.json")
        known = {entry["tag"] for entry in catalog}
        releases = [item for item in releases if item["tagName"] not in known]
        if not releases:
            print("No new release tags")
            return
    else:
        root.mkdir(parents=True)
        (root / "builds").mkdir()
        (root / "logs").mkdir()
        catalog = []
    groups = {"pinned": [], "unpinned": [], "legacy": []}
    for item in releases:
        tag = item["tagName"]
        commit = git("rev-parse", f"refs/tags/{tag}^{{commit}}")
        previous = reuse.resolve() / tag if reuse else None
        if previous and (previous / "mpiemses3D").is_file():
            if (previous / "commit.txt").read_text().strip() != commit:
                raise ValueError(f"{previous}: commit differs from the published tag")
            (root / "builds" / tag).symlink_to(previous, target_is_directory=True)
            group = "reused"
        elif subprocess.run(["git", "-C", source, "cat-file", "-e", f"{commit}:env/camphor.env"],
                            capture_output=True).returncode:
            group = "legacy"
        else:
            manifest = git("show", f"{commit}:fpm.toml")
            deps = [line for line in manifest.splitlines() if re.search(r"\bgit\s*=", line)]
            group = "pinned" if deps and all(re.search(r"\b(rev|tag)\s*=", line)
                                            for line in deps) else "unpinned"
        if group != "reused":
            groups[group].append(tag)
        catalog.append({"tag": tag, "published_at": item["publishedAt"],
                        "commit": commit, "build_group": group})
    if extend:
        catalog.sort(key=lambda entry: tuple(map(int, entry["tag"][1:].lstrip(".").split("."))))
    benchmark.write_json(root / "releases.json", catalog)
    if extend:
        added = [item["tagName"] for item in releases]
        (root / "added.txt").write_text("".join(f"{tag}\n" for tag in added))
        print(f"Added {', '.join(added)} · {len(catalog)} release tags")
        return
    for group, tags in groups.items():
        (root / f"{group}.txt").write_text("".join(f"{tag}\n" for tag in tags))
    print(f"{len(catalog)} release tags · " + ", ".join(f"{k} {len(v)}" for k, v in groups.items()))


def conductor_potential(cohort, row):
    if row["case"] == "hole":
        return {}
    key = f"{row['case']}-b{row['block']}-r{row['repeat']}"
    path = cohort / key / row["version"] / "pbody"
    if path.is_file():
        for line in reversed(path.read_text().splitlines()):
            fields = line.split()
            if len(fields) >= 2 and fields[0].isdigit():
                try:
                    potential = float(fields[1].upper().replace("D", "E"))
                except ValueError:
                    return {}
                if math.isfinite(potential):
                    return {"potential_step": int(fields[0]), "body_potential": potential}
                return {}
    return {}



def note_fatal_error(cohort, row):
    key = f"{row['case']}-b{row['block']}-r{row['repeat']}"
    directory = cohort / key / row["version"]
    stderr = directory / "stderr.log"
    if stderr.is_file():
        with stderr.open("rb") as stream:
            head = stream.read(65536).decode(errors="replace")
        match = re.search(r"^.*(?:SIGSEGV|SIGFPE|oom[_ -]kill).*$", head, flags=re.M | re.I)
        if match:
            row.update(status="failed", reason=match[0].strip())
            return
    stdout = directory / "stdout.log"
    if stdout.is_file():
        with stdout.open("rb") as stream:
            stream.seek(max(0, stdout.stat().st_size - 65536))
            tail = stream.read(65536).decode(errors="replace")
        match = re.search(r"ERROR@lu_(?:decompose|invert): icon\s*=\s*\d+", tail, flags=re.I)
        if match:
            row.update(status="failed", reason=match[0].strip())



def recover_completed_loop(cohort, row):
    key = f"{row['case']}-b{row['block']}-r{row['repeat']}"
    path = cohort / key / row["version"] / "stdout.log"
    if not path.is_file():
        return
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 65536))
        tail = stream.read(65536).decode(errors="replace")
        if not benchmark.LOOP_TIME.search(tail):
            return
        stream.seek(0)
        head = stream.read(min(65536, max(0, path.stat().st_size - 65536))).decode(errors="replace")
    try:
        row.update(benchmark.parse_run(head + "\n" + tail, row))
    except ValueError:
        return
    row.pop("wall_s", None)
    row.update(status="loop_only", reason=f"Main loop completed. Launcher: {row['reason']}")



def history_rows(root):
    catalog = benchmark.read_json(root / "releases.json")
    cohorts = [p.parent for p in sorted((root / "campaigns").glob("*/plan.json"))]
    review = root / "physics-review.csv"
    exceptions = {}
    if review.is_file():
        with review.open(newline="") as stream:
            exceptions = {(row["case"], row["version"]): row["reason"]
                          for row in csv.DictReader(stream)}
    samples = defaultdict(list)
    versions = {entry["tag"]: entry["commit"] for entry in catalog}
    input_hashes = {}
    reference = None
    for cohort in cohorts:
        plan = benchmark.read_json(cohort / "plan.json")
        if reference is None:
            reference = plan["reference"]
        if plan["reference"] != reference:
            raise ValueError(f"{cohort}: expected reference {reference}")
        for job in plan["jobs"]:
            case = job["case"]
            if input_hashes.setdefault(case, job["input_sha256"]) != job["input_sha256"]:
                raise ValueError(f"{cohort}: different workload for case {case}")
        # Runs with extra environment variables are not a release of their own.
        rows = [row for row in benchmark.collect(cohort)
                if row["version"] not in plan.get("environment", {})]
        for row in rows:
            if row["status"] == "ok":
                if row["commit"] != versions[row["version"]]:
                    raise ValueError(f"{cohort}: unexpected commit for {row['version']}")
                row.update(conductor_potential(cohort, row))
            elif row["status"] in ("failed", "timeout"):
                note_fatal_error(cohort, row)
                if not row["reason"].startswith("ERROR@lu_"):
                    recover_completed_loop(cohort, row)
        baselines = {(r["case"], r["block"], r["repeat"]): r for r in rows
                     if r["version"] == reference and r["status"] in VALID_TIMINGS}
        for row in rows:
            if row["status"] in VALID_TIMINGS:
                baseline = baselines.get((row["case"], row["block"], row["repeat"]), {})
                if baseline:
                    row.update(reference=reference, speedup=baseline["loop_s"] / row["loop_s"])
                for key in PHYSICS:
                    if key.startswith("final_"):
                        step = "particle_step"
                    elif key == "body_potential":
                        step = "potential_step"
                    else:
                        step = "energy_step"
                    if key in row and baseline.get(key) and row.get(step) == baseline.get(step):
                        row[f"{key}_delta_percent"] = 100 * (row[key] / baseline[key] - 1)
            samples[row["case"], row["version"]].append(row)

    result = []
    for entry in catalog:
        for case in benchmark.CASES:
            tag = entry["tag"]
            matches = samples[case, tag]
            valid = [item for item in matches if item["status"] in VALID_TIMINGS]
            if tag == reference:
                valid = [item for item in valid if not item.get("input_variant")] or valid
            # An attempted run gives more information than a pending allocation.
            observed = valid or [item for item in matches if item["status"] != "not_recorded"] or matches
            current = observed[-1] if observed else {"status": "not_recorded"}
            row = dict(version=tag, published_at=entry["published_at"], commit=entry["commit"],
                       case=case, build_group=entry["build_group"], samples=len(valid),
                       status=current["status"], reason=current.get("reason", ""),
                       campaign=current.get("campaign", ""))
            if valid:
                if any(sample["status"] == "ok" for sample in valid):
                    row.update(status="ok", reason="")
                if (case, tag) in exceptions:
                    row.update(status="physics_mismatch", reason=exceptions[case, tag])
                row["reference"] = reference
                row["snapshot_samples"] = sum(bool(item.get("snapshot_written")) for item in valid)
                row["input_variant"] = " ".join(sorted({item["input_variant"] for item in valid
                                                        if item.get("input_variant")}))
                row["job_ids"] = " ".join(sorted({item["job_id"] for item in valid}))
                for metric in (*METRICS, *(f"{key}_delta_percent" for key in PHYSICS)):
                    values = [sample[metric] for sample in valid if metric in sample]
                    if values:
                        row[metric] = statistics.median(values)
            else:
                row["job_ids"] = current.get("job_id", "")
            result.append(row)
    return result, reference


def plot(rows, reference, output, metric):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 1, figsize=(15, 8), sharex=True)
    for ax, case in zip(axes, benchmark.CASES):
        case_rows = [row for row in rows if row["case"] == case]
        x = range(len(case_rows))
        y = [row.get(metric, float("nan")) if row["status"] in VALID_TIMINGS else float("nan")
             for row in case_rows]
        if metric == "speedup":
            ax.axhline(1, color="#8092a4", linestyle="--", linewidth=1)
        ax.plot(x, y, color="#007b73", marker="o", markersize=3, linewidth=1)
        mismatch = [(i, row[metric]) for i, row in enumerate(case_rows)
                    if row["status"] == "physics_mismatch" and metric in row]
        if mismatch:
            ax.scatter(*zip(*mismatch), color=STATUS_COLORS["physics_mismatch"], marker="x", s=30)
        ax.scatter(x, [0.035] * len(case_rows), marker="s", s=15, clip_on=False,
                   transform=ax.get_xaxis_transform(),
                   color=[STATUS_COLORS[row["status"]] for row in case_rows])
        ax.set_ylabel("Speed / reference" if metric == "speedup" else "Mpart/s")
        ax.set_title(case, loc="left")
        ax.grid(axis="y", alpha=0.2)

    tags = [row["version"] for row in case_rows]
    ticks = sorted({0, len(tags) - 1, *range(8, len(tags) - 3, 8),
                    *(i for i, t in enumerate(tags) if t in ("v1.0.0", "v2.0.0", "v3.0.0", "v4.0.0"))})
    axes[-1].set_xticks(ticks, [tags[i] for i in ticks], rotation=40, ha="right")
    present = {row["status"] for row in rows}
    dots = [plt.Line2D([], [], linestyle="none", marker="s", markersize=6,
                       color=color, label=status.replace("_", " "))
            for status, color in STATUS_COLORS.items() if status in present]
    title = (f"Same-allocation reference {reference}" if metric == "speedup"
             else "Main-loop particle throughput")
    fig.suptitle(f"EMSES release history · {title}")
    fig.legend(handles=dots, loc="upper center", bbox_to_anchor=(0.5, 0.945),
               ncol=min(5, len(dots)), frameon=False)
    fig.tight_layout(rect=(0, 0, 0.98, 0.90))
    with NamedTemporaryFile(dir=output.parent, suffix=".png", delete=False) as stream:
        temporary = Path(stream.name)
    fig.savefig(temporary, dpi=165)
    plt.close(fig)
    os.replace(temporary, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--plot", action="store_true")
    parser.add_argument("--published", type=Path, help="Create a catalog from GitHub release JSON")
    parser.add_argument("--source-repo", type=Path, help="Repository containing the release tags")
    parser.add_argument("--reuse-builds", type=Path, help="Existing build directory")
    parser.add_argument("--extend", action="store_true",
                        help="Append tags missing from an existing catalog and list them in added.txt")
    args = parser.parse_args()
    if args.published:
        if not args.source_repo:
            parser.error("--published requires --source-repo")
        make_catalog(args.directory, args.source_repo, args.published, args.reuse_builds, args.extend)
        return
    rows, reference = history_rows(args.directory)
    output = args.directory / "trend.csv"
    with NamedTemporaryFile(mode="w", dir=args.directory, newline="", delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
        temporary = Path(stream.name)
    os.replace(temporary, output)
    if args.plot and reference:
        plot(rows, reference, args.directory / "trend.png", "speedup")
        plot(rows, reference, args.directory / "throughput.png", "mpart_per_s")
    for case in benchmark.CASES:
        print(case, dict(Counter(row["status"] for row in rows if row["case"] == case)))
    print(output)


if __name__ == "__main__":
    main()
