"""Pipeline steps — one module per stage.

Each step exports a `run(cfg, log)` function that:
1. Validates its inputs
2. Does its work
3. Validates its outputs
4. Returns a summary dict

Steps are executed in order by pipeline.py.
s13_report is NOT in STEP_ORDER — it runs as a standalone post-run script
after the pipeline completes and the metrics JSON is fully written.
"""

# Step execution order (s13_report excluded — runs post-pipeline)
STEP_ORDER = [
    "s01_sync",
    "s02_etl",
    "s03_dimensions",
    "s04_aggregates",
    "s05_conversion",
    "s06_synthetic",
    "s06b_training_data",
    "s07_training",
    "s08_forecast",
    "s09_wti",
    "s09b_year_view",
    "s10_accuracy",
    "s11_deploy",
    "s12_validate",
    "s14_content",
]

# Steps that run only when named with --step; the daily run never calls them.
OPTIONAL_STEPS = [
    "s09c_distributions",
]
