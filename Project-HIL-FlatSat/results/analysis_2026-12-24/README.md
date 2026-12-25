# Detection and delay analysis, 2026-12-24

Pooled results of the live attack trials (batch 1 on 2026-12-22, rerun and consistent-drift batch on 2026-12-24), good gyro-zero trials only: 11 clean controls and 94 attacks.

- `delay_table_pooled.csv`: per attack cell, detected/n, Wilson 95% interval, and median / p90 / min / max detection delay for the physics detector, the mag-vs-gyro check and either.
- `pooled_good_plus_cdrift.csv`: the 105 per-trial rows behind that table.
- `cdrift_scored_2026-12-24.csv`: the 20 consistent-drift trials scored with `analyze_trials.score_trial`.
- `fig_detection_by_cell.png`: detection rate with Wilson intervals, physics vs mag check, 12 cells.
- `fig_replay_jump_and_cdrift_delay.png`: (a) whole-turn replay outcome vs boundary jump, (b) mag-check delay vs consistent-drift rate.

Delay = time from the first injected packet to the first alert (about 0.0675 s per packet). Medians are over detected trials only. Notebook entry: 3e.14.
