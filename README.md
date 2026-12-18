# When Should a Reviewer's Rejection Bind an LLM Executor? Code and data

This repository holds the code, problem data, analysis outputs and manipulation-check coding for the paper *When Should a Reviewer's Rejection Bind an LLM Executor? Damage and Repair in Two Preregistered Studies on MATH and MMLU-Pro* (Yukun Zhao). Versions 1.x of this repository went with an earlier, single-study version of the paper, which covered what is now Study 1.

The paper is available as a preprint on Zenodo: https://doi.org/10.5281/zenodo.25378681

Both studies were preregistered on OSF, and each registration includes the code as frozen before its main run:

- Study 1: https://doi.org/10.17605/OSF.IO/YNHQP (`code_prereg-rq1.zip`)
- Study 2: https://doi.org/10.17605/OSF.IO/QBDT9

The code is archived on Zenodo (https://doi.org/10.5281/zenodo.25112463).

The model outputs are too large for the repository itself and are attached to releases:

| Release | File | Contents |
|---|---|---|
| [v1.0](https://github.com/YTSakura233/ai-team-manager/releases/tag/v1.0) | `formal_main_results.tar.gz` | Study 1: one JSON record per draft, revision, review and probe answer for both executors (`code/results/formal_main/`), the run logs, the reviewer re-measurement and the GPU consistency checks |
| v1.0 | `formal_main_cache.tar.gz` | Study 1: every model request of the run and its full response (`code/cache/`, 26,786 files) |
| [v2.0](https://github.com/YTSakura233/ai-team-manager/releases/tag/v2.0) | `study2_main_results.tar.gz` | Study 2: one JSON record per draft, revision, review and probe answer for all 14 executor–task cells (`code/results/study2_main/`) and the run logs |
| v2.0 | `study2_main_cache.tar.gz` | Study 2: every model request of the run and its full response (`code/cache/`) |

`SHA256SUMS` in each release lists the checksums. All archives unpack into `code/` in this repository.

Comments and log messages in the code are in Chinese. The paper and this README describe what each step does.

## Layout

```
code/                  pipeline, analysis and deployment scripts
code/orchestra/        model clients with on-disk cache, prompts, problem loading and scoring
code/data/             the MATH and MMLU-Pro problems used (see Data below)
outputs/               Study 1 analysis outputs reported in the paper
outputs/study2/        Study 2 analysis outputs reported in the paper
manipulation_check/    blind coding of the open-ended manipulation-check answers (Study 1)
paper/                 scripts that build tables and figures from the analysis outputs
```

Main entry points for Study 1:

| Script | What it does |
|---|---|
| `formal.py` | The experiment: `screen` (drafts), `calib` (rejections and revisions on the calibration half), `test` (real reviewer on the test half), `probe` (manipulation check) |
| `analyze_formal.py` | Preregistered analysis: damage and repair rates, H minus F contrasts, the threshold p\*, hypothesis tests |
| `analyze_formal_extra.py` | Main effects of speaker and binding, the redo comparison, exploratory analyses |
| `analyze_test_critique.py` | Test half with the reviewer's own critique |
| `analyze_delta_grid.py` | H versus F at every budget |
| `analyze_tokens.py` | Output-token use (a preregistered outcome) |
| `analyze_rq1_revision.py` | Exploratory: kept-answer shares, the minimum detectable repair effect, and the threshold K as a catch-to-false-rejection ratio |
| `analyze_review_checks.py` | Exploratory checks added in revision, for both studies: resampled usual-case shares, intervals for the threshold K and for the real reviewers' a, c and c/a, test-half rates on the drafts the reviewer rejected, damage split by kind, equal-weight averages, and Study 2 comprehension counts per message |
| `score_open_probe.py` | Scores the blind coding of the open-ended probe answers against the condition key |
| `orchestra/protocol.py` | All Study 1 prompts and the four review structures |
| `vllm_proxy.py` | Proxy in front of the Ministral server (see the paper's serving details) |
| `verify_weights.py`, `model_manifest.json` | Check the downloaded weights against the pinned revisions |
| `cloud_check.py`, `colab_*`, `runpod_formal.sh` | Cloud setup and checks used for the run |

Main entry points for Study 2:

| Script | What it does |
|---|---|
| `study2.py` | The experiment, one executor and task per call: `screen`, `calib`, `probe`, `testdraft`, `review`, `test` |
| `study2_protocol.py` | The 15 rejection messages, the comprehension question, task loading and grading for MATH and MMLU-Pro |
| `orchestra/llm2.py` | Model table (Hugging Face repository and revision of every executor) and the client |
| `study2_plan.env` | Cell order and test-half reviewer pairs, frozen with the registration |
| `study2_main_run.sh`, `study2_serve.sh`, `study2_setup.py` | Cloud run: serves one model at a time with vLLM and runs the cells in the frozen order |
| `analyze_study2.py` | Preregistered analysis: H1 and H3 with Holm correction over all cells, the secondary hypotheses, thresholds and the test half |
| `analyze_study2_extra.py` | Descriptive numbers computed after the preregistered analysis (kept-answer shares, tokens, truncation, test-half predictions at three budgets) |

## Reproducing the numbers

You need Python 3.9 or later. The pipeline uses only the standard library. The analysis needs `scipy`, and the figures need `numpy` and `matplotlib`.

### Study 1

1. Download both v1.0 archives, check them, and unpack them in the repository root:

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
   python3 analyze_rq1_revision.py --tag main
   python3 analyze_review_checks.py --study 1       # outputs/analyze_review_checks_study1.txt
   python3 score_open_probe.py ../manipulation_check/open_probe_key.json ../manipulation_check/open_probe_coding.md
   ```

   Bootstrap intervals use fixed seeds, so the printed numbers should match the files in `outputs/` exactly. The last line of `analyze_tokens.py` reports run time and will differ.

3. To rebuild the Study 1 appendix tables and figures from `outputs/`, run `python3 paper/make_appendix.py` and `python3 paper/make_figures.py`. They write `paper/RQ1_appendix.md` and `paper/figures/`.

### Study 2

1. Download the v2.0 archives the same way and unpack `study2_main_results.tar.gz` in the repository root. The cache archive is only needed for replaying the run.

2. Run the analyses from `code/` and compare with `outputs/study2/`:

   ```bash
   cd code
   python3 analyze_study2.py --tag main          # 10,000 bootstrap resamples per test; this takes several hours
   python3 analyze_study2_extra.py               # a few seconds
   python3 analyze_review_checks.py --study 2    # about a minute; outputs/study2/analyze_review_checks_study2.txt
   ```

   `analyze_study2_main_14cells_1218.txt` is the output of the first command and `analyze_study2_extra_1218.txt` of the second. `analyze_study2_main_12cells_1216.txt` is an earlier run of the same frozen script on the 12 cells that had finished when the first funding phase ended; the registration fixed the order of the cells in advance so that a partial run could be analysed.

3. `python3 paper/make_study2_tables.py` rebuilds the tables behind Tables 8, G1 and G2 and Figure 3 of the paper from the results.

## Replaying Study 1 from the cache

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

Study 2 uses the same caching scheme (`orchestra/llm2.py`), and its cache archive holds every request of the main run. The commands of each cell are in `study2_main_run.sh`. We have not replayed the full Study 2 run from the cache.

## Running it again with live models

All executors and reviewers were served with vLLM 0.34.0 from the official weights at pinned revisions. Study 1 used:

- Qwen3.5-9B: `Qwen/Qwen3.5-9B`, revision `c202236235762e1c871ad0ccb60c8ee5ba337b9a`
- Ministral 3 8B: `mistralai/Ministral-3-8B-Instruct-2512-BF16`, revision `fb3313d27dd71163eb24636a1845883489b542f2`, behind `vllm_proxy.py`

Study 2 used Qwen3.5-9B (with thinking off and on), Qwen3.5-27B, gpt-oss-120b (low and medium reasoning effort), Gemma-4-31B and OLMo-3.1-32B; their repositories and revisions are listed in `orchestra/llm2.py`. Study 2 ran on one H100 NVL, serving one model at a time.

For Study 1, set `OPENAI_URLS` to the live servers and drop `--max-paid-calls 0` if you want new critiques from DeepSeek, which needs `DEEPSEEK_API_KEY` in `code/.env`. For Study 2, set `STUDY2_URL` to the live server. Sampling uses temperature 0.7 with a fixed seed per request. Outputs are reproducible on the same GPU type and vLLM version but can differ across GPU types, and the DeepSeek API takes no seed. A new run will therefore give different texts. The paper reports how much draft accuracy moved when we switched GPUs during Study 1 (`outputs/hw_check_*`).

## Data

`code/data/math500_test.jsonl` is the MATH-500 subset. `code/data/math4500_test.jsonl` holds the other 4,501 MATH test problems as they appear in `prm800k/math_splits/train.jsonl` of the PRM800K release, including one duplicate that the loader skips. Both come from the MATH dataset (Hendrycks et al., 2021) via PRM800K (Lightman et al., 2024) and are redistributed under their MIT licenses.

`code/data/mmlu_pro_test.jsonl` is the MMLU-Pro test set (Wang et al., 2024; Hugging Face `TIGER-Lab/MMLU-Pro`), redistributed under its MIT license. Study 2 draws its problems from the non-science categories with ten options (`study2_protocol.py`).

## Manipulation check

`manipulation_check/open_probe_samples.md` lists the open-ended probe answers of Study 1 in shuffled order without their conditions. `open_probe_coding.md` is the blind coding of each answer (speaker, binding, and whether the answer calls the message simulated). The condition key `open_probe_key.json` was kept away from the coder until coding was done. Its SHA-256 is recorded in the samples file, and `score_open_probe.py` checks it before scoring. Study 2 used only the closed comprehension question, which is scored automatically.

## License

The code is released under the MIT License (see `LICENSE`). The analysis outputs, coding files and the release archives are released under CC BY 4.0. The archives contain model outputs from Qwen3.5-9B, Qwen3.5-27B, Ministral 3 8B, gpt-oss-120b, Gemma-4-31B, OLMo-3.1-32B and DeepSeek V4 Pro, which remain subject to those models' licenses and terms of use.
