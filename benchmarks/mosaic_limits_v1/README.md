# Mosaic Stage Limits v1

This benchmark asks whether moving CPU between pipeline stages, as ANS controllers do, shortens real image-processing requests when every stage runs under its own CPU limit. [challenge.json](challenge.json) fixed the goal, physics, workload families, seeds, arms and gates before any data or controller run existed. The Thai report is [RESULTS_TH.md](RESULTS_TH.md).

**Result: the split matters (the best fixed split cuts mean latency by 41 to 53 percent against the even split), but V6 Full FAILS 5 of 19 gates with complete evidence ([decision.json](results/decision.json)).** Its restraint signal is active in most ticks on noisy real observations, so it barely moves and holds near the even split. Replay mean is 0.976 of the even split (gate 0.90) and 2.06 times the best fixed split. Over the three live runs it is 13.7 percent slower than the even split.

## Why a second mosaic benchmark

In Mosaic Queue v1 any of the four CPU slots could run any stage, so the stage split only reordered work and holding it fixed changed mean latency by less than 0.0001 s. Here each stage is a cgroup with a kernel CPU limit (CFS quota), like services with CPU limits. A stage cannot borrow idle CPU from another stage, so the split decides which stage becomes the bottleneck.

## What runs

- **Science:** the 132 pinned 2MASS frames and 72 products of Mosaic Queue v1, using its unchanged `science.py`.
- **Stages:** projection of one frame, background matching, and delivery. Delivery is the coadd plus a PNG preview (mViewer) and a gzip copy of the science FITS. Large tiles make delivery the bottleneck and small tiles make projection the bottleneck, so the request mix moves the bottleneck without any injected fault.
- **Control:** every 10 s the controller observes and decides as in the simulation's `legacy_instant` regime. Its 207 staff units are 4 CPUs, and a stage's limit is staff × 4 / 207 CPUs. At most ceil(limit) tasks of a stage run at once. Within a stage, work is first in, first out for every arm.
- **Arms:** `static` (69/69/69), `static_best` (best fixed split on development data), the frozen simulation baselines, the frozen `v6_full` candidate, and `shared` (no limits, a reference for the cost of partitioning).
- **Evidence:** a replay with this host's measured single-core costs for 7 families × 12 scoring seeds, and real runs with the kernel enforcing the limits for 3 families × 4 arms. Every delivered tile must reproduce four reference hashes.

## Run it

The environment is Linux with cgroup v1 `cpu` and `cpuacct` hierarchies writable by the runner, Python 3.12.14, NumPy 2.3.5, Montage 6.1 and gzip 1.12 in PATH. Run from this directory:

```sh
export MOSAIC_DATA=/path/to/mosaic-data MOSAIC_SCRATCH=/path/to/scratch OPENBLAS_NUM_THREADS=1
(cd ../mosaic_v1 && python fetch_inputs.py)
python -c 'import stage_science as s; s.science.init_cpu(); s.science.prepare()'
python -m unittest test_stage_engine -v
python stage_profile.py          # calibration on CPU 0 -> profile.json, calibration.json
python stage_workload.py         # -> workloads.json.gz
python stage_measure.py develop  # fixed splits only -> results/selection.json
python stage_freeze.py create
for arm in static static_best capacity_v2 capacity_balance v3_full v4_hybrid v5_full v6_full shared; do
  python stage_measure.py replay scoring "$arm"
  python stage_measure.py replay live "$arm"
done
python stage_live.py all         # real runs, about 15 minutes each
python stage_evaluate.py
python stage_check.py
```

`stage_check.py` recomputes the decision independently, re-checks every live output hash and replays one scoring stream per family again. `python stage_diagnose_v6.py` writes the descriptive V6 diagnosis (`results/v6_diagnosis.json`).

## Result files

- `results/scoring-ARM.json.gz`: replay latencies, moves and decision branches for the 84 scoring streams.
- `results/live-ARM.json.gz`: the replay of the three live streams, for comparison with the real runs.
- `results/live-FAMILY-ARM.json`: a real run, with per-request latency, every tile's four output hashes, and a per-tick ledger of staff, written and read-back quotas, cpuacct usage and throttling.
- `results/live_attempts.json`: every official live attempt. The first attempt of run 12 stopped when the session's machine stopped and was rerun from the start.
- `results/selection.json`, `results/decision.json`, `results/independent_check.json`: development selection, the decision and its independent recomputation.
