"""
Run orchestrator for the Utilisation Report.

Team contracts:
- Dedicated 1-worker job executor (daemon threads) — NEVER the request thread
  or the LLM tool pool. The requesting user's credential travels via
  contextvars (submit_ctx); if their session ends mid-run the job fails
  closed with "sign-in session ended".
- Inner collection parallelism capped at 4 (Azure Monitor ~200 calls/30s).
- Stream per chart: collect -> snapshot -> render -> free; progress written
  once per chart (never per API call).
- A failed chart renders a marked placeholder and is listed in the run
  summary; it never aborts the run.
- Runs are budgeted (45 min hard cap) and pruned (keep last N).
"""
import os
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from utils import store
from utils.applog import get_logger
from utils.auth_context import get_user_context, submit_ctx, current_user_label

from . import builder, collector, renderer
from .config import VM_CHART_KINDS, load_config
from .timewin import month_window

log = get_logger("report.runner")

REPORTS_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "reports", "runs",
)
RUN_BUDGET_SECONDS = 45 * 60
KEEP_LAST_RUNS = 10
COLLECT_WORKERS = 4

_JOB_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="report-job")


def start_run(month: str, environments: list = None) -> str:
    """Validate, register and launch a run. Returns run_id. Raises ValueError
    on bad input or when the concurrency cap is hit."""
    config = load_config()
    window = month_window(month)  # raises ReportWindowError on bad/old month
    env_keys = [e.key for e in config.environments]
    environments = [e for e in (environments or env_keys) if e in env_keys] or env_keys

    run_id = f"rep-{uuid.uuid4().hex[:12]}"
    store.create_report_run(run_id, month=month, environments=",".join(environments),
                            requested_by=current_user_label())
    _prune_old_runs()

    import contextvars
    ctx = contextvars.copy_context()
    _JOB_EXECUTOR.submit(ctx.run, _execute_run, run_id, month, environments)
    log.info("report_run_started", extra={"evt": {"run_id": run_id, "month": month, "by": current_user_label()}})
    return run_id


def _prune_old_runs():
    try:
        if not os.path.isdir(REPORTS_ROOT):
            return
        runs = sorted(os.listdir(REPORTS_ROOT))
        for old in runs[:-KEEP_LAST_RUNS]:
            shutil.rmtree(os.path.join(REPORTS_ROOT, old), ignore_errors=True)
    except OSError:
        pass


def _progress(run_id: str, pct: int, step: str):
    store.update_report_run(run_id, progress=min(int(pct), 99), current_step=step[:160])


def _execute_run(run_id: str, month: str, environments: list):
    started = time.time()
    run_dir = os.path.join(REPORTS_ROOT, run_id)
    os.makedirs(run_dir, exist_ok=True)
    summary = {"failed_charts": [], "empty_series": [], "all_zero_series": [],
               "flagged_defaults": [], "notes": []}
    try:
        store.update_report_run(run_id, status="running", started_at=datetime.now(timezone.utc).isoformat())
        config = load_config()
        window = month_window(month)
        summary["flagged_defaults"] = list(config.flagged_defaults)
        summary["notes"].append("alerts list emitted as a native table (not a screenshot) — deliberate deviation")

        from azure.monitor.query import MetricsQueryClient
        from tools.azure_live import _active_subs, get_credential
        credential = get_credential()  # the REQUESTER's credential (contextvars)
        metrics_client = MetricsQueryClient(credential)  # ONE client per run
        subscription_ids, _ = _active_subs()

        def budget_ok():
            return time.time() - started < RUN_BUDGET_SECONDS

        # ---- 1. Alerts -------------------------------------------------
        _progress(run_id, 2, "Collecting alerts")
        alerts, alerts_png = {}, None
        try:
            alerts = collector.collect_alerts(credential, subscription_ids, window, config.alerts_top)
            alerts_png = os.path.join(run_dir, "alerts_summary.png")
            renderer.render_alerts_summary(alerts_png, alerts)
        except Exception as e:
            summary["failed_charts"].append({"chart": "alerts_summary", "error": str(e)[:200]})
            alerts_png = None

        # ---- 2. Resolve the EXPLICIT server lists (no tag discovery) ----
        _progress(run_id, 5, "Resolving the configured server lists")
        vms_by_env_tier = {}
        for env in config.environments:
            if env.key not in environments:
                continue
            for tier in config.tiers:
                names = config.vms_for(env.key, tier.key)
                vms, missing = [], []
                if names:
                    try:
                        vms, missing = collector.resolve_vms(credential, subscription_ids, names)
                    except Exception as e:
                        summary["failed_charts"].append(
                            {"chart": f"resolve:{env.key}.{tier.key}", "error": str(e)[:200]})
                else:
                    summary["notes"].append(
                        f"{env.key}/{tier.display}: no servers configured — set environments.{env.key}.vms.{tier.key}")
                if missing:
                    summary["notes"].append(
                        f"{env.key}/{tier.display}: not found in Azure (check names/subscription access): {', '.join(missing[:10])}")
                vms_by_env_tier[(env.key, tier.key)] = vms

        # ---- 3. VM charts (collect -> snapshot -> render, streamed) ----
        charts = []           # ordered for the builder
        chart_total = sum(
            (len(VM_CHART_KINDS) + (2 if env.include_network else 0)) * len(config.tiers)
            for env in config.environments if env.key in environments
        ) + len(config.storage_accounts) * 3
        done = 0

        def finish_chart(chart_key, title, heading, render_fn):
            nonlocal done
            png_path = os.path.join(run_dir, f"{chart_key}.png")
            try:
                if not budget_ok():
                    raise TimeoutError("run budget (45 min) exceeded")
                render_fn(png_path)
            except Exception as e:
                summary["failed_charts"].append({"chart": chart_key, "error": str(e)[:200]})
                try:
                    renderer.render_placeholder(png_path, title, str(e)[:150])
                except Exception:
                    png_path = None
            charts.append({"title": title, "png": png_path, "heading": heading})
            done += 1
            _progress(run_id, 5 + int(90 * done / max(chart_total, 1)),
                      f"Rendering chart {done}/{chart_total}: {title[:60]}")
            log.info("report_chart", extra={"evt": {"run_id": run_id, "chart": chart_key,
                                                    "ok": not (summary["failed_charts"] and summary["failed_charts"][-1]["chart"] == chart_key)}})

        for env in config.environments:
            if env.key not in environments:
                continue
            first_in_env = True

            # Per the reference: all memory charts, then all CPU, then APP
            # disk, then root disk (tier order within each kind)
            vm_series_cache = {}

            def collect_tier(env_key, tier):
                vms = vms_by_env_tier.get((env_key, tier.key), [])
                specs = [(kind, config.vm_metric(kind), config.vm_aggregation(kind))
                         for kind in VM_CHART_KINDS]
                series = {kind: [] for kind in VM_CHART_KINDS}
                with ThreadPoolExecutor(max_workers=COLLECT_WORKERS) as pool:
                    futures = {submit_ctx(pool, collector.collect_vm_series, metrics_client,
                                          vm["id"], vm["name"], window, specs): vm for vm in vms}
                    for future, vm in futures.items():
                        try:
                            per_kind = future.result(timeout=600)
                            for kind in VM_CHART_KINDS:
                                entry = per_kind[kind]
                                series[kind].append(entry)
                                if entry["empty"]:
                                    summary["empty_series"].append(f"{env_key}.{tier.key}.{kind}:{vm['name']}")
                                if entry["all_zero"]:
                                    summary["all_zero_series"].append(f"{env_key}.{tier.key}.{kind}:{vm['name']}")
                        except Exception as e:
                            summary["failed_charts"].append(
                                {"chart": f"collect:{env_key}.{tier.key}:{vm['name']}", "error": str(e)[:200]})
                return series

            for tier in config.tiers:
                _progress(run_id, 5 + int(90 * done / max(chart_total, 1)),
                          f"Collecting {env.key}/{tier.display} metrics")
                vm_series_cache[tier.key] = collect_tier(env.key, tier)

            for kind in VM_CHART_KINDS:
                unit = "percent" if kind in ("cpu", "disk_app", "disk_root") else "bytes"
                for tier in config.tiers:
                    chart_key = f"{env.key}_{tier.key}_{kind}"
                    title = config.chart_title(env.key, tier.key, kind)
                    series_list = vm_series_cache[tier.key][kind]
                    heading = env.heading if first_in_env else None
                    first_in_env = False
                    collector.write_snapshot(run_dir, chart_key, window,
                                             collector.GRAIN_SECONDS, series_list)
                    finish_chart(chart_key, title, heading,
                                 lambda p, s=series_list, u=unit: renderer.render_timeseries_chart(p, s, u, window))

            # Network: two charts per tier (Sent, Received), PROD only
            if env.include_network:
                for tier in config.tiers:
                    title = config.chart_title(env.key, tier.key, "network")
                    for direction, metric in (("sent", "BytesSentRate"), ("received", "BytesReceivedRate")):
                        chart_key = f"{env.key}_{tier.key}_net_{direction}"
                        series_list = []
                        for vm in vms_by_env_tier.get((env.key, tier.key), []):
                            for nic_id in vm["nic_ids"]:
                                try:
                                    series_list.append(collector.collect_simple_series(
                                        metrics_client, nic_id, nic_id.split("/")[-1],
                                        window, metric, config.network_agg, collector.GRAIN_SECONDS))
                                except Exception as e:
                                    summary["failed_charts"].append(
                                        {"chart": f"{chart_key}:{nic_id.split('/')[-1]}", "error": str(e)[:200]})
                        collector.write_snapshot(run_dir, chart_key, window,
                                                 collector.GRAIN_SECONDS, series_list)
                        finish_chart(chart_key, title if direction == "sent" else f"{title} (Received)",
                                     None, lambda p, s=series_list: renderer.render_timeseries_chart(p, s, "bytes", window))

        # ---- 4. Storage -------------------------------------------------
        storage_metrics = (("used_capacity", "UsedCapacity", "Used capacity"),
                           ("ingress", "Ingress", "Ingress"),
                           ("egress", "Egress", "Egress"))
        for account in config.storage_accounts:
            account_id = None
            try:
                account_id = collector.discover_storage_account(credential, subscription_ids, account.name)
            except Exception as e:
                summary["failed_charts"].append({"chart": f"storage:{account.name}", "error": str(e)[:200]})
            for key, metric, label in storage_metrics:
                chart_key = f"storage_{account.name}_{key}"
                title = f"{account.section} {label} for {account.name}"
                series_list = []
                if account_id:
                    scope = account_id if key == "used_capacity" else f"{account_id}/blobServices/default"
                    try:
                        series_list = [collector.collect_simple_series(
                            metrics_client, scope,
                            f"{label} ({'Avg' if config.storage_aggs[key] == 'Average' else config.storage_aggs[key]}), {account.name}",
                            window, metric, config.storage_aggs[key], collector.STORAGE_GRAIN_SECONDS)]
                    except Exception as e:
                        summary["failed_charts"].append({"chart": chart_key, "error": str(e)[:200]})
                collector.write_snapshot(run_dir, chart_key, window,
                                         collector.STORAGE_GRAIN_SECONDS, series_list)
                finish_chart(chart_key, title, None,
                             lambda p, s=series_list: renderer.render_timeseries_chart(
                                 p, s, "bytes", window, grain_seconds=collector.STORAGE_GRAIN_SECONDS))

        # ---- 5. Build the document --------------------------------------
        _progress(run_id, 97, "Building DOCX")
        docx_path = os.path.join(run_dir, f"Utilisation_Report_{month}.docx")
        builder.build_report(docx_path, window, config, alerts, alerts_png, charts)
        pdf_path = builder.try_export_pdf(docx_path)

        artifacts = {"docx": docx_path, "run_dir": run_dir}
        if pdf_path:
            artifacts["pdf"] = pdf_path
        store.update_report_run(
            run_id, status="completed", progress=100, current_step="done",
            finished_at=datetime.now(timezone.utc).isoformat(),
            summary=summary, artifacts=artifacts,
        )
        log.info("report_run_completed", extra={"evt": {
            "run_id": run_id, "charts": len(charts),
            "failed": len(summary["failed_charts"]),
            "seconds": round(time.time() - started),
        }})
    except Exception as e:
        reason = str(e)[:300]
        if "session expired" in reason.lower() or "ClientAuthenticationError" in type(e).__name__:
            reason = "sign-in session ended during the run — log in and run again"
        store.update_report_run(run_id, status="failed", error=reason,
                                finished_at=datetime.now(timezone.utc).isoformat(), summary=summary)
        log.error("report_run_failed", extra={"evt": {"run_id": run_id, "err": reason}})
