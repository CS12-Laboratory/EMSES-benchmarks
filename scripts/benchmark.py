#!/usr/bin/env python3
"""Stage, submit and collect fixed-size ESSES release benchmarks on Camphor."""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import resource
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {"hole": 1000, "probe": 150, "spacecraft": 120}
TAG = re.compile(r"v\.?\d+\.\d+\.\d+")
VARIANT = re.compile(r"(v\.?\d+\.\d+\.\d+)\+[a-z0-9-]+")
STEP = re.compile(r"^\s*\*{4} step -+\s+(\d+)\s*$", re.MULTILINE)
LOOP_TIME = re.compile(r"^\s*time main loop\s+(\S+)\s*$", re.MULTILINE)
GRID = re.compile(r"^\s*nx,ny,nz\s*=\s*(\d+)\s+(\d+)\s+(\d+)\s*$", re.MULTILINE)
INITIAL_PARTICLES = re.compile(r"^\s*is,np\s*=\s*[12]\s+(\d+)\s*$", re.MULTILINE)
GLOBAL_PARTICLES = re.compile(r"globalp\s*=\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", re.I)
PARTICLES = re.compile(r"^\s*total N\. of processed part\.\s+(\d+)\s*$", re.MULTILINE)
FIELDS = (
    "campaign", "case", "version", "commit", "block", "repeat", "status", "reason", "job_id",
    "nodes", "ranks", "grid", "initial_particles", "steps", "wall_s", "loop_s",
    "ms_per_step", "processed_particles", "mpart_per_s", "reference", "speedup",
    "final_electrons", "final_ions", "particle_step", "energy_step", "field_energy", "electron_energy",
    "ion_energy", "snapshot_written", "input_variant",
)


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.replace(path)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def setting(inp, name, count):
    pattern = rf"^\s*{name}(?:\(1:{count}\))?\s*=\s*([0-9, \t]+)"
    match = re.search(pattern, inp, re.M)
    if match is None:
        raise ValueError(f"Missing generated input setting: {name}")
    return [int(x) for x in re.findall(r"\d+", match[1])]


def stage_input(case, steps, output, nodes=None, raw_input=None):
    template = ROOT / "experiments" / f"exp_{case}" / "plasma.preinp"
    if raw_input:
        shutil.copyfile(raw_input, output)
    else:
        subprocess.run(["preinp", "-i", template, "-o", output], check=True)
    inp = output.read_text()
    for name, value in (("nstep", str(steps)), (r"jobnum(?:\(1:2\))?", "0, 0")):
        inp, count = re.subn(rf"^([ \t]*{name}[ \t]*=[ \t]*)[^\n!]+",
                             rf"\g<1>{value}", inp, flags=re.M)
        if count != 1:
            raise ValueError(f"{template}: expected one {name} assignment")
    grid = [setting(inp, name, 1)[0] for name in ("nx", "ny", "nz")]
    decomposition = setting(inp, "nodes", 3)
    if nodes:
        if math.prod(nodes) != math.prod(decomposition):
            raise ValueError(f"{case}: --nodes must preserve the MPI rank count")
        inp = re.sub(r"^([ \t]*nodes(?:\(1:3\))?[ \t]*=[ \t]*)[^!\n]+",
                     lambda match: match[1] + ", ".join(map(str, nodes)), inp, flags=re.M)
        decomposition = nodes
    output.write_text(inp)
    if len(decomposition) != 3 or any(n < 1 or size % n for size, n in zip(grid, decomposition)):
        raise ValueError(f"{template}: invalid MPI decomposition {decomposition} for {grid}")
    particles = sum(setting(inp, rf"npin\({species}\)", 1)[0] for species in (1, 2))
    return {"case": case, "ranks": math.prod(decomposition), "grid": "x".join(map(str, grid)),
            "initial_particles": particles, "steps": steps, "decomposition": decomposition,
            "input_sha256": digest(output)}


def prepare(args):
    versions = args.versions
    reference = args.reference or versions[0]
    if len(set(versions)) != len(versions) or any(not TAG.fullmatch(v) for v in versions):
        raise ValueError("Choose distinct release tags such as v4.26.0")
    if reference not in versions:
        raise ValueError("Reference must appear in the release list")
    steps = dict(CASES)
    for option in args.steps:
        case, sep, value = option.partition("=")
        if not sep or case not in steps or int(value) <= 0:
            raise ValueError(f"Expected --steps CASE=POSITIVE_INTEGER, got {option}")
        steps[case] = int(value)

    environment = {}
    for option in args.variant:
        label, *settings = option.split(":")
        match = VARIANT.fullmatch(label)
        pairs = [setting.partition("=") for setting in settings]
        if (not match or match[1] not in versions or label in environment or not pairs
                or any(not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or not sep for name, sep, _ in pairs)):
            raise ValueError(f"Expected --variant TAG+NAME:VARIABLE=VALUE[:...] of a listed tag, got {option}")
        environment[label] = {name: value for name, _, value in pairs}

    decompositions = {}
    for option in args.nodes:
        case, sep, value = option.partition("=")
        if not sep or case not in CASES or not re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*){2}", value):
            raise ValueError(f"Expected --nodes CASE=NX,NY,NZ, got {option}")
        decompositions[case] = list(map(int, value.split(",")))

    skips = {}
    if args.skip:
        with args.skip.open(newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != ["version", "case", "reason"]:
                raise ValueError(f"{args.skip}: expected version,case,reason header")
            for row in reader:
                key = (row["version"], row["case"])
                if (not TAG.fullmatch(key[0]) or key[1] not in [*CASES, "*"]
                        or not (row["reason"] or "").strip() or key in skips):
                    raise ValueError(f"Invalid or duplicate skip entry: {row}")
                skips[key] = row["reason"]

    catalog = {entry["tag"]: entry["commit"] for entry in read_json(args.catalog)} if args.catalog else {}
    if args.catalog and set(versions) - catalog.keys():
        raise ValueError("Every requested tag must have a commit in the release catalog")
    builds = {}
    for version in versions:
        directory = args.build_dir.resolve() / version
        binary = directory / "mpiemses3D"
        commit = directory / "commit.txt"
        if binary.is_file() and os.access(binary, os.X_OK) and commit.is_file():
            revision = commit.read_text().strip()
            if version in catalog and revision != catalog[version]:
                raise ValueError(f"{binary}: commit differs from the release catalog")
            builds[version] = {"binary": str(binary), "sha256": digest(binary), "commit": revision}
        elif version in catalog:
            builds[version] = {"binary": str(binary), "commit": catalog[version]}

    campaign = args.campaign.resolve()
    campaign.mkdir(parents=True)
    (campaign / "inputs").mkdir()
    shutil.copyfile(Path(__file__).resolve(), campaign / "benchmark.py")
    jobs = []
    excluded = []
    for case in dict.fromkeys(args.case or CASES):
        config = stage_input(case, steps[case], campaign / "inputs" / f"{case}.inp",
                             decompositions.get(case))
        available = []
        variants = {}
        for version in versions:
            reason = skips.get((version, case), skips.get((version, "*")))
            if reason:
                excluded.append(dict(config, version=version, status="skipped", reason=reason))
            elif version not in builds:
                excluded.append(dict(config, version=version, status="unavailable",
                                     reason=f"Missing executable or commit.txt under {args.build_dir}/{version}"))
            else:
                available.append(version)
                variant = args.input_overrides / version / f"{case}.inp" if args.input_overrides else None
                if variant and variant.is_file():
                    local = campaign / "inputs" / version / f"{case}.inp"
                    local.parent.mkdir(exist_ok=True)
                    candidate = stage_input(case, steps[case], local, raw_input=variant)
                    for key in ("decomposition", "grid", "initial_particles"):
                        if candidate[key] != config[key]:
                            raise ValueError(f"{variant}: input override changes {key}")
                    variants[version] = candidate["input_sha256"]
        # Keep one reference in each allocation so speedups use the same nodes.
        others = [version for version in available if version != reference]
        size = args.comparisons
        blocks = [others[i:i + size] for i in range(0, len(others), size)] or [[]]
        for block, members in enumerate(blocks, 1):
            group = ([reference] if reference in available else []) + members
            # A variant runs right after its own release, in the same allocation.
            group = [item for version in group
                     for item in (version, *(v for v in environment if v.partition("+")[0] == version))]
            if not group:
                continue
            for repeat in range(1, args.repeat + 1):
                jobs.append(dict(config, block=block, repeat=repeat,
                                 key=f"{case}-b{block}-r{repeat}",
                                 versions=group if repeat % 2 else group[::-1],
                                 input_overrides={v: variants[v.partition("+")[0]] for v in group
                                                  if v.partition("+")[0] in variants}))

    for label in environment:
        tag = label.partition("+")[0]
        if tag in builds:
            builds[label] = builds[tag]
    plan = {"reference": reference, "builds": builds, "jobs": jobs, "excluded": excluded,
            "timeout": args.timeout}
    if environment:
        plan["environment"] = environment
    write_json(campaign / "plan.json", plan)
    print(f"{campaign}: {len(jobs)} jobs, {len(excluded)} excluded case/release pairs")


def submit_job(args, command, receipt, label):
    if args.afterany:
        if not all(job_id.isdigit() for job_id in args.afterany):
            raise ValueError("Dependencies must be numeric Slurm job IDs")
        command.insert(1, "--dependency=afterany:" + ":".join(args.afterany))
    if args.dry_run:
        print(shlex.join(command))
        return
    try:
        receipt.touch(exist_ok=False)
    except FileExistsError:
        print(f"{label}: submission already recorded in {receipt}")
        return
    try:
        submitted = subprocess.check_output(command, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        receipt.unlink()
        raise
    receipt.write_text(submitted + "\n")
    print(f"{label}: {submitted}", flush=True)


def submit(args):
    campaign = args.campaign.resolve()
    plan = read_json(campaign / "plan.json")
    queue = ["sbatch", "--parsable", "-p", args.partition, "-t", str(args.minutes)]
    wrapper = str(ROOT / "scripts" / "run-benchmark.sh")
    if args.array_parallel:
        for case in CASES:
            jobs = [job for job in plan["jobs"] if job["case"] == case]
            if not jobs:
                continue
            command = [
                *queue, "--rsc", f"p={jobs[0]['ranks']}:t=1:c=1",
                "--array", f"0-{len(jobs) - 1}%{args.array_parallel}",
                "-J", f"emses-{campaign.name}-{case}",
                "-o", str(campaign / f"{case}.slurm.%A_%a.log"),
                wrapper, str(campaign), case, "--array-case",
            ]
            submit_job(args, command, campaign / f"{case}.submission.txt", case)
        return

    for job in plan["jobs"]:
        directory = campaign / job["key"]
        directory.mkdir(exist_ok=True)
        command = [
            *queue, "--rsc", f"p={job['ranks']}:t=1:c=1",
            "-J", f"emses-{job['key']}", "-o", str(directory / "slurm.%j.log"),
            wrapper, str(campaign), job["key"],
        ]
        submit_job(args, command, directory / "submission.txt", job["key"])


def particle_counts(stdout):
    counts = list(GLOBAL_PARTICLES.finditer(stdout))
    if not counts:
        return {}
    # Fortran prints gcount%globalp(1:2, :) in column order, one pair per slot.
    primary_e, primary_i, secondary_e, secondary_i = map(int, counts[-1].groups())
    preceding_steps = STEP.findall(stdout, 0, counts[-1].start())
    return {"final_electrons": primary_e + secondary_e, "final_ions": primary_i + secondary_i,
            "particle_step": int(preceding_steps[-1]) if preceding_steps else 0}



def parse_run(stdout, job):
    steps = job["steps"]
    rejected = re.search(
        r"nml\s*=\s*(jobcon|digcon|plasma|tmgrid|system|intp|inp|ptcond|mpi)\s+not found",
        stdout, flags=re.I,
    )
    if rejected:
        raise ValueError(f"Case namelist rejected: {rejected[1]}")
    grid = GRID.search(stdout)
    if grid is None or "x".join(grid.groups()) != job["grid"]:
        raise ValueError(f"Expected grid {job['grid']} in initialization log")
    counts = INITIAL_PARTICLES.findall(stdout)
    if len(counts) != 2 or sum(map(int, counts)) != job["initial_particles"]:
        raise ValueError(f"Expected {job['initial_particles']} initial particles in log")
    last_steps = STEP.findall(stdout)
    elapsed = LOOP_TIME.findall(stdout)
    particles = PARTICLES.findall(stdout)
    if not last_steps or int(last_steps[-1]) != steps:
        raise ValueError(f"Final step {steps} missing (last step: {last_steps[-1] if last_steps else 'none'})")
    if len(elapsed) != 1 or len(particles) != 1:
        raise ValueError("Expected one main-loop timing and one processed particle count")
    loop_s = float(elapsed[0].upper().replace("D", "E"))
    processed = int(particles[0])
    if not math.isfinite(loop_s) or loop_s <= 0 or processed <= 0:
        raise ValueError("Invalid main-loop time or particle count")
    metrics = {"loop_s": loop_s, "ms_per_step": 1000 * loop_s / steps,
               "processed_particles": processed, "mpart_per_s": processed / loop_s / 1e6,
               "snapshot_written": bool(re.search(r"ESDAT written|HDF5 snapshot written", stdout))}
    metrics.update(particle_counts(stdout))
    return metrics


def save_diagnostics(scratch, output):
    for name in ("energy", "pbody"):
        source = Path(scratch) / name
        if source.is_file():
            shutil.copyfile(source, output / name)
    energy = output / "energy"
    if not energy.is_file():
        return {}
    for line in reversed(energy.read_text().splitlines()):
        fields = line.split()
        if len(fields) < 9 or not fields[0].isdigit():
            continue
        values = [float(field.upper().replace("D", "E")) for field in fields[1:9]]
        if not all(map(math.isfinite, values)):
            raise ValueError("Non-finite energy diagnostic")
        return {"energy_step": int(fields[0]), "field_energy": sum(values[:2]),
                "electron_energy": sum(values[2:5]), "ion_energy": sum(values[5:8])}
    return {}


def run(args):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    campaign = args.campaign.resolve()
    plan = read_json(campaign / "plan.json")
    if args.array_case:
        jobs = [job for job in plan["jobs"] if job["case"] == args.key]
        job = jobs[int(os.environ["SLURM_ARRAY_TASK_ID"])]
    else:
        job = next(j for j in plan["jobs"] if j["key"] == args.key)
    if int(os.environ["SLURM_NTASKS"]) != job["ranks"]:
        raise ValueError(f"{args.key} needs {job['ranks']} Slurm tasks")

    directory = campaign / job["key"]
    directory.mkdir(exist_ok=True)
    for version in job["versions"]:
        output = directory / version
        output.mkdir(exist_ok=True)
        if (output / "result.json").is_file():
            continue
        environment = plan.get("environment", {}).get(version, {})
        build = plan["builds"][version]
        binary = Path(build["binary"])
        row = {key: job[key] for key in ("case", "block", "repeat", "ranks", "grid",
                                         "initial_particles", "steps")}
        row.update(version=version, commit=build["commit"], decomposition=job.get("decomposition"),
                   input_sha256=job["input_sha256"],
                   job_id=os.environ["SLURM_JOB_ID"], nodes=os.environ["SLURM_JOB_NODELIST"])
        if environment:
            row["environment"] = environment
        print(f"{job['key']} {version}", flush=True)
        if not binary.is_file():
            row.update(status="unavailable", reason=f"Build produced no executable; see {binary.parent / 'build.log'}")
            write_json(output / "result.json", row)
            print(f"{version}: {row['reason']}", flush=True)
            continue
        try:
            if (binary.parent / "commit.txt").read_text().strip() != build["commit"]:
                raise ValueError(f"Build commit differs from the plan: {binary}")
            row["binary_sha256"] = digest(binary)
            if "sha256" in build and row["binary_sha256"] != build["sha256"]:
                raise ValueError(f"Executable changed after planning: {binary}")
            inp = campaign / "inputs" / f"{job['case']}.inp"
            overrides = job.get("input_overrides", {})
            if version in overrides:
                inp = inp.parent / version.partition("+")[0] / inp.name
                row.update(input_sha256=overrides[version], input_variant=str(inp))
            shutil.copyfile(inp, output / "plasma.inp")
            if digest(output / "plasma.inp") != row["input_sha256"]:
                raise ValueError(f"Input changed after planning: {inp}")
            with tempfile.TemporaryDirectory(prefix="work-", dir=directory) as scratch:
                shutil.copyfile(output / "plasma.inp", Path(scratch) / "plasma.inp")
                command = ["timeout", "--verbose", "--kill-after=15s", f"{plan['timeout']}s",
                           "srun", "--kill-on-bad-exit=1", str(binary), "plasma.inp"]
                with (output / "stdout.log").open("w") as out, (output / "stderr.log").open("w") as err:
                    start = time.monotonic()
                    result = subprocess.run(command, cwd=scratch, stdout=out, stderr=err,
                                            env=dict(os.environ, LC_ALL="C", **environment))
                    row["wall_s"] = time.monotonic() - start
                row["exit_code"] = result.returncode
                stderr = (output / "stderr.log").read_text(errors="replace")
                expired = any(line.startswith("timeout: sending signal ") for line in stderr.splitlines())
                # A forced kill can return SIGKILL instead of timeout's usual 124.
                if result.returncode == 124 or expired:
                    row.update(status="timeout", reason=f"Exceeded {plan['timeout']} s launch budget")
                elif result.returncode:
                    row.update(status="failed", reason=f"Launcher exit {result.returncode}; see stderr.log")
                else:
                    row.update(parse_run((output / "stdout.log").read_text(), job))
                    row.update(save_diagnostics(scratch, output))
                    row.update(status="ok")
        except (OSError, ValueError) as error:
            row.update(status="failed", reason=str(error))
        write_json(output / "result.json", row)
        print(f"{version}: {row['status']} ({row.get('wall_s', 0):.1f} s)", flush=True)


def collect(campaign):
    plan = read_json(campaign / "plan.json")
    rows = plan["excluded"].copy()
    reference = plan["reference"]
    for job in plan["jobs"]:
        block = []
        for version in job["versions"]:
            result = campaign / job["key"] / version / "result.json"
            if result.is_file():
                row = read_json(result)
                log = result.with_name("stdout.log")
                if row["status"] == "ok" and log.is_file():
                    with log.open("rb") as stream:
                        stream.seek(max(0, log.stat().st_size - 65536))
                        counts = particle_counts(stream.read(65536).decode(errors="replace"))
                    if counts:
                        row.update(counts)
                block.append(row)
            else:
                block.append(dict(job, version=version, status="not_recorded",
                                  reason="No completed result; see the Slurm log"))
        baseline = next((row for row in block if row["version"] == reference and row["status"] == "ok"), None)
        if baseline:
            for row in block:
                if row["status"] == "ok":
                    row.update(reference=reference, speedup=baseline["loop_s"] / row["loop_s"])
        rows.extend(block)
    return [dict(row, campaign=str(campaign.resolve())) for row in rows]


def plot(rows, output):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, len(CASES), figsize=(12, 4), sharey=True)
    for case, ax in zip(CASES, axes):
        values = {}
        for row in rows:
            if row["case"] == case and "speedup" in row:
                values.setdefault(row["version"], []).append(row["speedup"])
        tags = sorted(values, key=lambda tag: (
            tuple(map(int, tag.partition("+")[0][1:].lstrip(".").split("."))), tag))
        ax.axhline(1, color="#64748b", linewidth=1)
        for i, tag in enumerate(tags):
            points = values[tag]
            ax.scatter([i] * len(points), points, alpha=0.45, color="#266092", s=18)
            ax.scatter(i, statistics.median(points), color="#266092", marker="_", s=230)
        ax.set_xticks(range(len(tags)), tags, rotation=35, ha="right")
        ax.set_title(case)
        ax.grid(axis="y", alpha=0.22)
    axes[0].set_ylabel("Main-loop speedup vs same-job reference")
    reference = next(row["reference"] for row in rows if "speedup" in row)
    fig.suptitle(f"EMSES release benchmark · {reference} reference")
    fig.tight_layout()
    fig.savefig(output, dpi=180)
    plt.close(fig)


def report(args):
    plan = read_json(args.campaign / "plan.json")
    inputs = {job["case"]: job["input_sha256"] for job in plan["jobs"]}
    rows = collect(args.campaign)
    for campaign in args.include:
        other = read_json(campaign / "plan.json")
        if other["reference"] != plan["reference"]:
            raise ValueError(f"{campaign}: reference differs from the main campaign")
        for job in other["jobs"]:
            if inputs.setdefault(job["case"], job["input_sha256"]) != job["input_sha256"]:
                raise ValueError(f"{campaign}: {job['case']} input differs from the main campaign")
        rows.extend(collect(campaign))
    with (args.campaign / "summary.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    if args.plot and any("speedup" in row for row in rows):
        plot(rows, args.campaign / "speedup.png")
    for status in sorted({row["status"] for row in rows}):
        print(f"{status}: {sum(row['status'] == status for row in rows)}")
    print(args.campaign / "summary.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="Prepare inputs and group releases into allocations")
    plan.add_argument("campaign", type=Path)
    plan.add_argument("versions", nargs="+")
    plan.add_argument("--build-dir", required=True, type=Path)
    plan.add_argument("--reference")
    plan.add_argument("--catalog", type=Path, help="Release JSON with expected commits for deferred builds")
    plan.add_argument("--input-overrides", type=Path, help="Directory of TAG/CASE.inp input variants")
    plan.add_argument("--variant", action="append", default=[], metavar="TAG+NAME:VAR=VALUE[:...]",
                      help="Run TAG once more with environment variables, next to its default run")
    plan.add_argument("--comparisons", type=int, default=2, help="Candidate tags per allocation")
    plan.add_argument("--case", action="append", choices=CASES)
    plan.add_argument("--steps", action="append", default=[], metavar="CASE=N")
    plan.add_argument("--nodes", action="append", default=[], metavar="CASE=NX,NY,NZ",
                      help="Change the MPI domain split with the same rank count")
    plan.add_argument("--repeat", type=int, default=1)
    plan.add_argument("--timeout", type=int, default=200, help="Launch limit in seconds")
    plan.add_argument("--skip", type=Path, default=ROOT / "release-skips.csv",
                      help="CSV with version,case,reason columns (default: release-skips.csv)")
    submission = commands.add_parser("submit", help="Submit the prepared Slurm jobs")
    submission.add_argument("campaign", type=Path)
    submission.add_argument("--partition", required=True)
    submission.add_argument("--minutes", type=int, default=11)
    submission.add_argument("--dry-run", action="store_true")
    submission.add_argument("--array-parallel", type=int, help="Submit an array per case with this concurrency")
    submission.add_argument("--afterany", action="append", default=[], help="Wait for a build job or array")
    collect_results = commands.add_parser("report", help="Write summary.csv and optionally a plot")
    collect_results.add_argument("campaign", type=Path)
    collect_results.add_argument("--plot", action="store_true")
    collect_results.add_argument("--include", action="append", default=[], type=Path,
                                 help="Include another campaign with matching inputs and reference")
    worker = commands.add_parser("run", help="Execute one allocation, called by the job script")
    worker.add_argument("campaign", type=Path)
    worker.add_argument("key")
    worker.add_argument("--array-case", action="store_true")
    args = parser.parse_args()
    try:
        for key in ("repeat", "timeout", "minutes", "comparisons", "array_parallel"):
            value = getattr(args, key, None)
            if value is not None and value < 1:
                raise ValueError(f"--{key.replace('_', '-')} must be positive")
        {"plan": prepare, "submit": submit, "run": run, "report": report}[args.command](args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
