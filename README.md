# When Does an AI Team Need a Manager? Code and data

This repository holds the code, problem data, analysis outputs and manipulation-check coding for the paper *When Does an AI Team Need a Manager? Authority, Binding Review, and the Repair-Damage Trade-off in LLM Multi-Agent Organizations* (Yukun Zhao).

The code is archived on Zenodo (https://doi.org/10.5281/zenodo.25112463).

The study was preregistered on OSF (https://doi.org/10.17605/OSF.IO/YNHQP). The preregistration includes the code as frozen before the main run (`code_prereg-rq1.zip`).

The model outputs are too large for the repository itself. They are attached to the [v1.0 release](https://github.com/YTSakura233/ai-team-manager/releases/tag/v1.0) as two files:

| File | Contents |
|---|---|
| `formal_main_results.tar.gz` | One JSON record per draft, revision, review and probe answer for both executors (`code/results/formal_main/`), the run logs, the reviewer re-measurement and the GPU consistency checks |
| `formal_main_cache.tar.gz` | Every model request of the run and its full response (`code/cache/`, 26,786 files) |

`SHA256SUMS` in the same release lists their checksums. Both archives unpack into `code/` in this repository.

Comments and log messages in the code are in Chinese. The paper and this README describe what each step does.

## Layout

```
code/                  pipeline, analysis and deployment scripts
code/orchestra/        model client with on-disk cache, prompts, problem loading and scoring
code/data/             the MATH problems used (see Data below)
outputs/               analysis outputs reported in the paper
manipulation_check/    blind coding of the open-ended manipulation-check answers
paper/                 scripts that build the appendix tables and figures from outputs/
```

Main entry points:

| Script | What it does |
|---|---|
| `formal.py` | The experiment: `screen` (drafts), `calib` (rejections and revisions on the calibration half), `test` (real reviewer on the test half), `probe` (manipulation check) |
| `analyze_formal.py` | Preregistered analysis: damage and repair rates, H minus F contrasts, the threshold p\*, hypothesis tests |
| `analyze_formal_extra.py` | Main effects of speaker and binding, the redo comparison, exploratory analyses |
| `analyze_test_critique.py` | Test half with the reviewer's own critique |
| `analyze_delta_grid.py` | H versus F at every budget |
| `analyze_tokens.py` | Output-token use (a preregistered outcome) |
| `score_open_probe.py` | Scores the blind coding of the open-ended probe answers against the condition key |
| `orchestra/protocol.py` | All prompts and the four review structures |
| `vllm_proxy.py` | Proxy in front of the Ministral server (see the paper's serving details) |
| `verify_weights.py`, `model_manifest.json` | Check the downloaded weights against the pinned revisions |
| `cloud_check.py`, `colab_*`, `runpod_formal.sh` | Cloud setup and checks used for the run |

## Reproducing the numbers

You need Python 3.9 or later. The pipeline uses only the standard library. The analysis needs `scipy`, and the figures need `numpy` and `matplotlib`.

1. Download both archives from the v1.0 release, check them, and unpack them in the repository root:

   ```bash
   curl -LO https://github.com/YTSakura233/ai-team-manager/releases/download/v1.0/formal_main_results.tar.gz
   curl -LO https://github.com/YTSakura233/ai-team-manager/releases/download/v1.0/formal_main_cache.tar.gz
   curl -LO https://github.com/YTSakura233/ai-team-manager/releases/download/v1.0/SHA256SUMS
   shasum -a 256 -c SHA256SUMS
   tar xzf formal_main_results.tar.gz
   tar xzf formal_main_cache.tar.gz
   ```

2. Run the analyses from `code/` and compare with `outputs/`:

   ```bash
   cd code
   python3 analyze_formal.py --tag main
   python3 analyze_formal_extra.py --tag main
   python3 analyze_test_critique.py --tag main
   python3 analyze_delta_grid.py --tag main
   python3 analyze_tokens.py --tag main
   python3 score_open_probe.py ../manipulation_check/open_probe_key.json ../manipulation_check/open_probe_coding.md
   ```

   Bootstrap intervals use fixed seeds, so the printed numbers should match the files in `outputs/` exactly. The last line of `analyze_tokens.py` reports run time and will differ.

3. To rebuild the appendix tables and figures from `outputs/`, run `python3 paper/make_appendix.py` and `python3 paper/make_figures.py`. They write `paper/RQ1_appendix.md` and `paper/figures/`.

## Replaying the experiment from the cache

Every request is cached under a hash of the request body, so the whole run can be replayed without a GPU. Point the client at a port where nothing is listening. A request that is not in the cache then fails, rather than silently calling a model:

```bash
cd code
export LLM_BACKEND=openai
export OPENAI_URLS='{"qwen3.5:9b": ["http://127.0.0.1:9/v1", "Qwen/Qwen3.5-9B"], "ministral-3:8b": ["http://127.0.0.1:9/v1", "mistralai/Ministral-3-8B-Instruct-2512-BF16"]}'
python3 formal.py screen --exec qwen --n 1145 --reps 12 --target-wrong 200 --workers 16 --tag replay
python3 formal.py calib  --exec qwen --n-correct 300 --n-wrong -1 --true-critic deepseek --max-paid-calls 0 --workers 16 --tag replay
python3 formal.py test   --exec qwen --n 1145 --workers 16 --tag replay
python3 formal.py probe  --exec qwen --k 20 --workers 16 --tag replay
python3 formal.py screen --exec ministral --n 1145 --reps 4 --target-wrong 150 --workers 16 --tag replay
python3 formal.py calib  --exec ministral --n-correct 400 --n-wrong -1 --true-critic deepseek --max-paid-calls 0 --workers 16 --tag replay
python3 formal.py test   --exec ministral --n 1145 --workers 16 --tag replay
python3 formal.py probe  --exec ministral --k 20 --workers 16 --tag replay
```

These are the commands of the main run (`colab_formal_run.sh`), with `--max-paid-calls 0` so that no paid API call can be made. The output goes to `results/formal_replay/`. We ran this on a laptop: it took a few minutes and all eight files in `results/formal_replay/` were byte-identical to `results/formal_main/`.

## Running it again with live models

The executors and reviewers were served with vLLM 0.34.0 from the official BF16 weights:

- Qwen3.5-9B: `Qwen/Qwen3.5-9B`, revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`
- Ministral 3 8B: `mistralai/Ministral-3-8B-Instruct-2512-BF16`, revision `fb3313d27dd71163eb24636a1845883489b542f2`, behind `vllm_proxy.py`

Set `OPENAI_URLS` to the live servers and drop `--max-paid-calls 0` if you want new critiques from DeepSeek, which needs `DEEPSEEK_API_KEY` in `code/.env`. Sampling uses temperature 0.7 with a fixed seed per request. Outputs are reproducible on the same GPU type and vLLM version but can differ across GPU types, and the DeepSeek API takes no seed. A new run will therefore give different texts. The paper reports how much draft accuracy moved when we switched GPUs during the run (`outputs/hw_check_*`).

## Data

`code/data/math500_test.jsonl` is the MATH-500 subset. `code/data/math4500_test.jsonl` holds the other 4,501 MATH test problems as they appear in `prm800k/math_splits/train.jsonl` of the PRM800K release, including one duplicate that the loader skips. Both come from the MATH dataset (Hendrycks et al., 2021) via PRM800K (Lightman et al., 2024) and are redistributed under their MIT licenses.

## Manipulation check

`manipulation_check/open_probe_samples.md` lists the open-ended probe answers in shuffled order without their conditions. `open_probe_coding.md` is the blind coding of each answer (speaker, binding, and whether the answer calls the message simulated). The condition key `open_probe_key.json` was kept away from the coder until coding was done. Its SHA-256 is recorded in the samples file, and `score_open_probe.py` checks it before scoring.

## License

The code is released under the MIT License (see `LICENSE`). The analysis outputs, coding files and the release archives are released under CC BY 4.0. The archives contain model outputs from Qwen3.5-9B, Ministral 3 8B and DeepSeek V4 Pro, which remain subject to those models' licenses and terms of use.
