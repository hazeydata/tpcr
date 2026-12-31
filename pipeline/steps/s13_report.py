"""WTI Pipeline Run Report — standalone post-run script.

Generates a structured run report from pipeline metrics and accuracy data.
Runs AFTER the WTI pipeline completes so it has access to the full metrics JSON
including step timings, row counts, and pass/fail status.

When metrics data is incomplete (missing steps), the report falls back to
reading directly from pipeline output files (parquets, model dirs) to
ensure the report always has real numbers.

Usage (standalone):
    cd ~/theme-park-crowd-report
    .venv/bin/python -m pipeline.steps.s13_report
    .venv/bin/python -m pipeline.steps.s13_report --output-base /path/to/pipeline

Usage (from Wilma's post-run cron — with Discord posting):
    7 7 * * * cd /home/wilma/theme-park-crowd-report && .venv/bin/python -m pipeline.steps.s13_report --output-base /home/wilma/hazeydata/pipeline --post-discord

Output:
    {logs_dir}/pipeline_report_{date}.md — formatted report for Discord posting

NOT in STEP_ORDER. This is a consumer of pipeline output, not a pipeline step.
The pipeline produces data; the report reads it after the fact.

Design: docs/PIPELINE_V4_DESIGN.md
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta
from pathlib import Path


# #wti-pipeline channel ID (formerly #pipeline)
WTI_PIPELINE_CHANNEL_ID = "1479351574177513576"

# Discord API base
DISCORD_API = "https://discord.com/api/v10"

# User-Agent required by Discord API
USER_AGENT = "DiscordBot (https://hazeydata.ai, 1.0)"

# Human-readable step names for the report
STEP_DISPLAY_NAMES = {
    "s01_sync": "Sync",
    "s02_etl": "ETL",
    "s03_dimensions": "Dimensions",
    "s04_aggregates": "Aggregates",
    "s05_conversion": "Conversion",
    "s06_synthetic": "Synthetic",
    "s07_training": "Training",
    "s08_forecast": "Forecast",
    "s09_wti": "WTI",
    "s09b_year_view": "Year view",
    "s10_accuracy": "Accuracy",
    "s11_deploy": "Deploy",
    "s12_validate": "Validate",
}


def _format_duration(seconds: float) -> str:
    """Format seconds as human-readable duration."""
    if seconds < 1:
        return "<1s"
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes = int(seconds // 60)
    secs = int(seconds % 60)
    if secs == 0:
        return f"{minutes}m"
    return f"{minutes}m{secs:02d}s"


def _status_icon(status: str) -> str:
    """Map step status to emoji."""
    return {
        "done": "\u2705",
        "failed": "\u274c",
        "skipped": "\u23ed\ufe0f",
        "running": "\U0001f7e1",
    }.get(status, "\u2753")


def _load_metrics(logs_dir: Path, run_date: str) -> dict | None:
    """Load the pipeline metrics JSON for today's run."""
    metrics_path = logs_dir / f"pipeline_metrics_{run_date}.json"
    if not metrics_path.exists():
        return None
    with open(metrics_path) as f:
        return json.load(f)


def _load_accuracy_summary(accuracy_dir: Path) -> dict:
    """Load the accuracy summary JSON."""
    path = accuracy_dir / "accuracy_summary.json"
    if not path.exists():
        return {}
    with open(path) as f:
        return json.load(f)


def _load_entity_diagnostics(accuracy_dir: Path) -> dict:
    """Load the entity diagnostics JSON."""
    path = accuracy_dir / "entity_diagnostics.json"
    if not path.exists():
        return {}
    with open(path) as f:
        return json.load(f)


def _probe_output_files(output_base: Path) -> dict:
    """Probe pipeline output files directly for stats.

    This is the fallback when metrics JSON is incomplete or missing.
    Reads row counts from parquet files and counts model directories.
    Returns a dict of discovered values.
    """
    stats = {}

    # Count baseline models
    models_dir = output_base / "models"
    if models_dir.exists():
        entity_dirs = [d for d in models_dir.iterdir() if d.is_dir() and not d.name.startswith("_")]
        baseline = sum(1 for d in entity_dirs if (d / "model_baseline.json").exists())
        legacy = sum(1 for d in entity_dirs if (d / "model_v3.json").exists() and not (d / "model_baseline.json").exists())
        stats["models_baseline"] = baseline
        stats["models_legacy"] = legacy
        stats["models_total"] = baseline + legacy

    # Count forecast rows via file size heuristic or DuckDB if available
    forecast_path = output_base / "forecasts" / "all_forecasts.parquet"
    if not forecast_path.exists():
        forecast_path = output_base / "forecasts" / "all_forecasts_v3.parquet"
    if forecast_path.exists():
        try:
            import duckdb
            con = duckdb.connect()
            result = con.execute(f"SELECT COUNT(*) FROM read_parquet('{forecast_path}')").fetchone()
            stats["forecast_rows"] = result[0] if result else 0
            con.close()
        except Exception:
            # Fallback: estimate from file size (roughly 100 bytes per row for this schema)
            size_mb = forecast_path.stat().st_size / (1024 * 1024)
            stats["forecast_rows_approx"] = int(size_mb * 10000)  # rough estimate

    # Count WTI rows
    wti_path = output_base / "wti" / "wti.parquet"
    if not wti_path.exists():
        wti_path = output_base / "wti" / "wti_v3.parquet"
    if wti_path.exists():
        try:
            import duckdb
            con = duckdb.connect()
            result = con.execute(f"SELECT COUNT(*) FROM read_parquet('{wti_path}') WHERE source = 'forecast'").fetchone()
            stats["wti_forecast_rows"] = result[0] if result else 0
            con.close()
        except Exception:
            pass

    return stats


def _format_entity_diagnostics_section(entity_diag: dict) -> list[str]:
    """Format the entity diagnostics section for the Discord report."""
    if not entity_diag or entity_diag.get('error'):
        return ["**🔍 ENTITY DIAGNOSTICS:**", "  No diagnostics available", ""]
    
    lines = ["**🔍 ENTITY DIAGNOSTICS:**"]
    
    # Worst 5 entities by MAE
    worst = entity_diag.get('worst_entities', [])[:5]
    if worst:
        worst_names = [f"{e['entity_name']} ({e['entity_code']}) MAE {e['mae']}" for e in worst]
        lines.append(f"  Worst 5: {' | '.join(worst_names)}")
    else:
        lines.append("  Worst entities: No data")
    
    # Daily movers (entities with significant changes)
    movers = entity_diag.get('daily_movers', [])
    spiking = [m for m in movers if m['direction'] == 'worsening'][:3]
    improving = [m for m in movers if m['direction'] == 'improving'][:2]
    
    if spiking:
        spike_desc = []
        for m in spiking:
            spike_desc.append(f"{m['entity_name']} ({m['entity_code']}) MAE {m['historical_avg']} → {m['recent_mae']} ({m['change_description']})")
        lines.append(f"  ⚠️ Spiking: {' | '.join(spike_desc)}")
    
    if improving and not spiking:  # Only show improving if no spiking entities (keep it concise)
        improv_desc = []
        for m in improving:
            improv_desc.append(f"{m['entity_name']} ({m['entity_code']}) {m['change_description']}")
        lines.append(f"  ✅ Improving: {' | '.join(improv_desc)}")
    
    # Coverage summary
    coverage = entity_diag.get('coverage', {})
    baseline_count = coverage.get('baseline_count', 0)
    fallback_count = coverage.get('fallback_count', 0)
    lines.append(f"  Coverage: {baseline_count} baseline models, {fallback_count} on fallback")
    
    # Distribution summary  
    dist = entity_diag.get('distribution', {})
    good_count = dist.get('0-5', 0)
    ok_count = dist.get('5-10', 0)
    bad_count = dist.get('10-15', 0) + dist.get('15-20', 0) + dist.get('20+', 0)
    lines.append(f"  Distribution: {good_count} entities <5 min | {ok_count} at 5-10 | {bad_count} at 10+")
    
    lines.append("")
    return lines


def _build_report(metrics: dict, accuracy: dict, output_base: Path | None = None) -> str:
    """Build the formatted run report string.

    Uses metrics JSON as the primary source. When step data is missing
    (e.g., metrics were overwritten by a single-step re-run), falls back
    to probing the output files directly.
    """
    run_date = metrics.get("run_date", date.today().isoformat())
    status = metrics.get("status", "unknown")
    total_sec = metrics.get("total_duration_sec", 0)
    steps = metrics.get("steps", {})

    # Probe output files if metrics look incomplete (fewer than 6 steps)
    file_stats = {}
    if output_base and len(steps) < 6:
        file_stats = _probe_output_files(output_base)

    status_icon = "\u2705 COMPLETE" if status == "done" else "\u274c FAILED"
    lines = []
    lines.append(f"\U0001f4ca **WTI PIPELINE RUN REPORT \u2014 {run_date}**")
    lines.append("")
    lines.append(f"**Status:** {status_icon} ({_format_duration(total_sec)})")
    lines.append("")

    # --- DATA HEALTH ---
    etl_step = steps.get("s02_etl", {})
    new_obs = etl_step.get("new_observations", None)
    if new_obs is None:
        new_obs = etl_step.get("rows_out", None)

    lines.append("**DATA HEALTH:**")
    if new_obs is not None and new_obs == 0:
        lines.append("  \u26a0\ufe0f **NO NEW DATA YESTERDAY** \u2014 data feed may be broken")
    elif new_obs is not None and new_obs > 0:
        lines.append(f"  New observations yesterday: {new_obs:,}")
    elif new_obs is not None and new_obs < 0:
        lines.append("  New observations: \u2753 (count failed)")
    else:
        lines.append("  New observations: N/A")

    sync_step = steps.get("s01_sync", {})
    lines.append(f"  S3 sync: {_status_icon(sync_step.get('status', 'unknown'))} ({_format_duration(sync_step.get('duration_sec', 0))})")
    lines.append("")

    # --- MODELS & FORECASTS ---
    train_step = steps.get("s07_training", {})
    forecast_step = steps.get("s08_forecast", {})
    wti_step = steps.get("s09_wti", {})

    lines.append("**MODELS & FORECASTS:**")

    # Training: prefer metrics, fallback to file probe
    train_rows = train_step.get("rows_out", 0)
    if train_rows == 0 and file_stats.get("models_total", 0) > 0:
        train_rows = file_stats["models_total"]
    train_dur = train_step.get("duration_sec", 0)
    lines.append(f"  Training: {train_rows} baseline models ({_format_duration(train_dur)})")

    # Forecasts: prefer metrics, fallback to file probe
    forecast_rows = forecast_step.get("rows_out", 0)
    if forecast_rows == 0:
        forecast_rows = file_stats.get("forecast_rows", file_stats.get("forecast_rows_approx", 0))
    forecast_dur = forecast_step.get("duration_sec", 0)
    lines.append(f"  Forecast: {forecast_rows:,} predictions ({_format_duration(forecast_dur)})")

    # WTI: prefer metrics, fallback to file probe
    wti_rows = wti_step.get("rows_out", 0)
    if wti_rows == 0:
        wti_rows = file_stats.get("wti_forecast_rows", 0)
    wti_dur = wti_step.get("duration_sec", 0)
    lines.append(f"  WTI: {wti_rows:,} park-dates ({_format_duration(wti_dur)})")
    lines.append("")

    # --- ACCURACY ---
    lines.append("**ACCURACY:**")
    mae = accuracy.get("overall_mae")
    bias = accuracy.get("overall_bias")
    wti_mae = accuracy.get("wti_mae")
    mae_1d = accuracy.get("mae_1day")
    mae_7d = accuracy.get("mae_7day")
    mae_30d = accuracy.get("mae_30day")
    dates_eval = accuracy.get("dates_evaluated", 0)
    entities_eval = accuracy.get("entities_evaluated", 0)

    if mae is not None:
        lines.append(f"  Overall MAE: {float(mae):.1f} min (bias: {float(bias or 0):+.1f})")
    else:
        lines.append("  Overall MAE: awaiting first evaluation")

    if wti_mae is not None:
        lines.append(f"  WTI MAE: {float(wti_mae):.1f} min")

    if mae_1d is not None:
        parts = []
        if mae_1d is not None:
            parts.append(f"1-day: {float(mae_1d):.1f}")
        if mae_7d is not None:
            parts.append(f"7-day: {float(mae_7d):.1f}")
        if mae_30d is not None:
            parts.append(f"30-day: {float(mae_30d):.1f}")
        if parts:
            lines.append(f"  {' | '.join(parts)}")

    if dates_eval:
        lines.append(f"  Evaluated: {dates_eval} dates, {entities_eval} entities")
    lines.append("")

    # --- ENTITY DIAGNOSTICS ---
    if output_base:
        entity_diag = _load_entity_diagnostics(output_base / "accuracy")
        entity_lines = _format_entity_diagnostics_section(entity_diag)
        lines.extend(entity_lines)

    # --- TIMING ---
    lines.append("**TIMING:**")
    timing_parts = []
    for step_name, step_data in steps.items():
        display = STEP_DISPLAY_NAMES.get(step_name, step_name)
        icon = _status_icon(step_data.get("status", "unknown"))
        dur = _format_duration(step_data.get("duration_sec", 0))
        timing_parts.append(f"{display} {icon} {dur}")

    # Format as two rows of ~6 steps each
    mid = len(timing_parts) // 2
    if timing_parts:
        lines.append(f"  {' \u2192 '.join(timing_parts[:mid])}")
        lines.append(f"  {' \u2192 '.join(timing_parts[mid:])}")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Discord posting — uses bot token directly, no external dependencies
# ---------------------------------------------------------------------------

def _load_bot_token() -> str | None:
    """Load DISCORD_BOT_TOKEN from ~/.env or environment."""
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if token:
        return token.strip()

    env_path = Path.home() / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line.startswith("DISCORD_BOT_TOKEN="):
                return line.split("=", 1)[1].strip().strip("'\"")
    return None


def _discord_api(method: str, endpoint: str, token: str, payload: dict | None = None) -> dict | None:
    """Make a Discord REST API call. Returns parsed JSON or None."""
    url = f"{DISCORD_API}{endpoint}"
    headers = {
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    data = json.dumps(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            body = resp.read()
            if body:
                return json.loads(body)
            return {}
    except urllib.error.HTTPError as e:
        print(f"Discord API error: {e.code} {e.reason}")
        try:
            print(f"  Body: {e.read().decode()[:500]}")
        except Exception:
            pass
        return None


def _unpin_previous_reports(token: str, channel_id: str) -> None:
    """Unpin any previous pipeline run reports in the channel."""
    pins = _discord_api("GET", f"/channels/{channel_id}/pins", token)
    if not pins or not isinstance(pins, list):
        return
    for msg in pins:
        content = msg.get("content", "")
        # Match both old "PIPELINE RUN REPORT" and new "WTI PIPELINE RUN REPORT"
        if "PIPELINE RUN REPORT" in content:
            msg_id = msg["id"]
            print(f"  Unpinning previous report (message {msg_id})")
            _discord_api("DELETE", f"/channels/{channel_id}/pins/{msg_id}", token)


def _post_and_pin(report: str, token: str, channel_id: str) -> bool:
    """Post the report to Discord and pin it. Returns True on success."""
    chunks = []
    if len(report) <= 2000:
        chunks = [report]
    else:
        sections = report.split("\n\n")
        current = ""
        for section in sections:
            candidate = f"{current}\n\n{section}" if current else section
            if len(candidate) > 1950:
                if current:
                    chunks.append(current)
                current = section
            else:
                current = candidate
        if current:
            chunks.append(current)

    first_msg_id = None
    for i, chunk in enumerate(chunks):
        result = _discord_api("POST", f"/channels/{channel_id}/messages", token, {"content": chunk})
        if result is None:
            print(f"Failed to post message chunk {i + 1}")
            return False
        if i == 0:
            first_msg_id = result.get("id")
            print(f"  Posted report to #wti-pipeline (message {first_msg_id})")

    if first_msg_id:
        _unpin_previous_reports(token, channel_id)
        pin_result = _discord_api("PUT", f"/channels/{channel_id}/pins/{first_msg_id}", token)
        if pin_result is not None:
            print(f"  Pinned message {first_msg_id}")
        else:
            print(f"  Warning: failed to pin message {first_msg_id}")

    return True


def post_to_discord(report: str) -> bool:
    """Post the WTI pipeline run report to #wti-pipeline and pin it."""
    token = _load_bot_token()
    if not token:
        print("DISCORD_BOT_TOKEN not found in ~/.env or environment — skipping Discord post")
        return False

    print(f"Posting report to #wti-pipeline ({WTI_PIPELINE_CHANNEL_ID})...")
    return _post_and_pin(report, token, WTI_PIPELINE_CHANNEL_ID)


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------

def run_report(output_base: Path, post_discord: bool = False) -> str | None:
    """Generate the WTI Pipeline Run Report. Returns the report text, or None on failure."""
    from pipeline.config import load_config

    cfg = load_config(output_base=output_base)
    run_date = date.today().isoformat()

    # Load metrics
    metrics = _load_metrics(cfg.logs_dir, run_date)
    if metrics is None:
        print(f"No metrics file found at {cfg.logs_dir}/pipeline_metrics_{run_date}.json")
        return None

    # Load accuracy summary
    accuracy = _load_accuracy_summary(cfg.accuracy_dir)

    # Build report — pass output_base so it can probe files as fallback
    report = _build_report(metrics, accuracy, output_base=output_base)

    # Save report to file
    report_path = cfg.logs_dir / f"pipeline_report_{run_date}.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w") as f:
        f.write(report)

    print(f"Report saved: {report_path}")
    print()
    print(report)

    # Post to Discord if requested
    if post_discord:
        post_to_discord(report)

    return report


# Legacy interface for pipeline.py (if ever re-added to STEP_ORDER)
def run(cfg, log) -> dict:
    """Pipeline step interface (not currently used — runs standalone)."""
    run_date = date.today().isoformat()
    metrics = _load_metrics(cfg.logs_dir, run_date)
    if metrics is None:
        log.info("No metrics file found — building report from accuracy data only")
        metrics = {"run_date": run_date, "status": "done", "total_duration_sec": 0, "steps": {}}

    accuracy = _load_accuracy_summary(cfg.accuracy_dir)
    report = _build_report(metrics, accuracy, output_base=cfg.output_base)

    report_path = cfg.logs_dir / f"pipeline_report_{run_date}.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w") as f:
        f.write(report)

    log.info(f"Report saved: {report_path}")
    return {"rows": 0, "report_path": str(report_path)}


if __name__ == "__main__":
    _repo_root = str(Path(__file__).parent.parent.parent)
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

    parser = argparse.ArgumentParser(description="Generate WTI Pipeline Run Report")
    parser.add_argument(
        "--output-base", type=Path,
        default=Path("/home/wilma/hazeydata/pipeline"),
        help="Pipeline output base directory",
    )
    parser.add_argument(
        "--post-discord", action="store_true",
        help="Post the report to #wti-pipeline and pin it",
    )
    args = parser.parse_args()

    result = run_report(args.output_base, post_discord=args.post_discord)
    sys.exit(0 if result else 1)
