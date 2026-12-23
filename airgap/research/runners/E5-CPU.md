# Warm E5 CPU comparison

Run with the extracted Nova 1.1 runtime. From the checkout root in PowerShell, set `$nova` to the local extracted directory.

```powershell
$python = Join-Path $nova 'runtime\python.exe'
$bench = (Resolve-Path .\airgap\research\runners\e5_cpu.py).Path
& $python -I -B -u -X utf8 $bench 3fd --pairs 30 --idle-ms 175 --seed 37
if ($LASTEXITCODE -ne 0) { throw 'Incomplete measurement or changed output' }
& $python -I -B -u -X utf8 $bench 4f --pairs 30 --idle-ms 175 --seed 921
```

For a development environment with matching local weights, run from `airgap`.

```sh
PYTHONPATH=.:../src python -B research/runners/e5_cpu.py 3fd --brain .work/build/Nova/runtime/brain --pairs 30 --idle-ms 175
```

Two warmed sessions coexist. One uses the original three-thread configuration with worker spinning off. For the other, the number chooses the intra-op thread count, `f` requests spinning during inference and forces workers to stop spinning after each run, and `d` requests dynamic block scheduling with base 4. Repeat in reverse load order by changing the seed and inspect `load_order`. Avoid competing benchmarks.

Each session sees the same 40 synthetic queries plus 30 English and 30 Hebrew scroll-down trials, in balanced randomized order. The optional `--single` flag omits the 40 extra prompts. Exactly one fresh ONNX call is required per query. The screen includes preparation, model execution and scoring. Startup and the stock scroll-up warm-up are reported separately. Output includes per-call microseconds, summary milliseconds, nearest-rank P95, process CPU time, CPU time while sleeping, and differences in raw model outputs, normalized embeddings or final actions. Post-inference refusals count toward time. Keep stdout as JSONL and stderr separate.

Exit 0 requires complete inference and identical outputs. It does not establish a speed win or speech accuracy. Test latency and CPU contention independently in the real desktop workload before changing defaults.
