# Paper Lab (paper trading only)

Side project next to the research system. Reads `data/` (never writes it) and Kalshi's public REST API. Writes only `lab/out/`.
The **Kalshi Paper Lab** dashboard (a Claude artifact) reads these files from raw.githubusercontent.com.

| File | What |
|---|---|
| `backtest.py` | 4 simple algorithms (favorite 80-95c, longshot 3-15c, momentum, reversion) on the first logged price of every settled market, 1 contract, taker fee. Writes `algos.csv`, `categories.csv`, `series.csv`, `daily.csv`. |
| `brain_replay.py` | Walk-forward "brain": replays settled markets in time order, learns per series+algorithm, then tunes one rule at a time on data before the 70% split and **keeps a change only if it also helps on the unseen 30%**. Writes `learning.csv`, `experiments.csv`, `rules.csv`, `summary.csv`. |
| `paper_lab.py` | Live paper trader (Thompson sampling, quarter Kelly) on public market data. Writes `paper_state.json`, `scorecard.md`. |
| `run.sh` | Runs the two offline scripts into `lab/out/`. |

Workflow: `.github/workflows/paper-lab.yml` (daily replay 11:17 UTC, paper trader every 30 min). Pushes with the workflow token, so it
never re-triggers the feed workflow. Undo: delete the workflow and `lab/`.
