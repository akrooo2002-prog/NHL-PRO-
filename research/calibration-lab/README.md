# NHL PRO — Calibration Lab (isolated research)

This directory is an experimental research workspace. It is deliberately separate from
`engine.py`, the production Worker, Telegram and the deployed site.

## Data policy

- NHL public endpoints: schedule, play-by-play, boxscores and official player outcomes.
- Existing SportsGameOdds key: use the same GitHub Actions secret already used by the
  project. Never commit or print the key. Read it from an environment variable.
- SofaScore: no account is required for public browsing, but this lab will not depend on
  undocumented/private endpoints or automated extraction that may violate its terms.
- No new paid account or second API key is required.
- The free SportsGameOdds tier does not provide the full historical odds archive. Historical
  model validation can still use archived NHL predictions and official outcomes; market
  value / CLV tests start only where timestamped odds are actually available.

## Research stages

1. **Data audit** — verify coverage, timestamps, duplicates, player IDs, market definitions,
   missing outcomes and pre-game cutoff. Missing data is never counted as a losing pick.
2. **Walk-forward baseline** — raw probabilities vs factor, Platt and isotonic calibration,
   with all fitting restricted to earlier dates.
3. **Independent model families** — regularized logistic regression, tree ensembles and a
   hierarchical/Bayesian model where the dataset supports it.
4. **Player-event simulation** — simulate team goals and player goal/assist/point events,
   preserving team and player opportunity constraints. Report uncertainty, not just a point
   estimate.
5. **Nested temporal tuning** — hyperparameters and feature selection only inside training
   windows; final holdout remains untouched.
6. **Market evaluation** — compare to timestamped, vig-adjusted SGO prices only when captured;
   report calibration, Brier, log loss, ROI, CLV and drawdown separately.
7. **Promotion gate** — no experimental model or calibration enters production unless it
   beats the baseline on untouched out-of-time data, has adequate sample size and passes
   robustness checks.

## Input contract for the first evaluator

A JSON array of settled prediction rows:

```json
[
  {"date":"2026-10-01","market":"goal","prob":0.18,"hit":0,
   "player_id":"8471234","game_id":"2026020001"}
]
```

Required: ISO date, market, probability in [0,1], binary settled outcome.
Rows with unresolved outcomes must be omitted, not encoded as losses.

## Run

```bash
python research/calibration-lab/calibration_metrics.py --input data/verifs.json
```

No third-party packages are needed. This first tool is diagnostic only; it does not write
production files or change any production probability.
