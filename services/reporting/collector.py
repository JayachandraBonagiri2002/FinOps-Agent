"""
Metric collection for the Utilisation Report.

Team contracts implemented here:
- ONE MetricsQueryClient per run (never per call).
- Batched metric names: one API call per VM per 7-day chunk covering all four
  VM metrics (both Max and Min aggregations requested; the right one is picked
  per metric afterwards).
- Chunk merge de-duplicates on timestamp keeping the LATER-fetched value
  (Azure revises recent buckets); differing duplicates are logged.
- Series are densified to the full 5-min grid; missing buckets are None and
  STAY None (no zero-fill, ever).
- Legend aggregate (Max/Min) skips None — an all-None series is "no data",
  never 0.
- 429s: honor Retry-After, at most 2 attempts per call (incident-tool rule).
- Timestamps are asserted grain-aligned to the window start; drift aborts.
"""
import gzip
import json
import time
from datetime import timedelta, timezone

from utils.applog import get_logger
from .timewin import MonthWindow, assert_grain_aligned, chunks, full_grid

log = get_logger("report.collector")

GRAIN_SECONDS = 300
STORAGE_GRAIN_SECONDS = 3600  # UsedCapacity emits PT1H+ only


# ------------------------------------------------------------ pure helpers

def merge_chunks(chunk_maps: list) -> dict:
    """[{ts: value}, ...] fetched in order -> one map; later fetch wins."""
    merged = {}
    for chunk_map in chunk_maps:
        for ts, value in chunk_map.items():
            if ts in merged and merged[ts] != value:
                log.warning("bucket_revised", extra={"evt": {"ts": ts.isoformat(), "old": merged[ts], "new": value}})
            merged[ts] = value
    return merged


def densify(values_by_ts: dict, grid: list) -> list:
    """Full-grid series: None where Azure omitted the bucket or sent None."""
    return [values_by_ts.get(ts) for ts in grid]


def legend_aggregate(values: list, aggregation: str):
    """Max/Min/Total over the displayed window, SKIPPING None. None if empty."""
    present = [v for v in values if v is not None]
    if not present:
        return None
    if aggregation == "Minimum":
        return min(present)
    if aggregation == "Total":
        return sum(present)
    return max(present)  # Maximum (and the safe default for Max-family)


def series_is_empty(values: list) -> bool:
    return all(v is None for v in values)


def series_is_all_zero(values: list) -> bool:
    present = [v for v in values if v is not None]
    return bool(present) and all(v == 0 for v in present)


def fmt_bytes_binary(n) -> str:
    """Binary units, portal style: '22.4TiB', '8.4GiB', '0B'."""
    if n is None:
        return "no data"
    if n == 0:
        return "0B"
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if abs(value) < 1024:
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}EiB"


def fmt_percent(n) -> str:
    return "no data" if n is None else f"{n:.4g}%"


# ------------------------------------------------------------- Azure IO

def _retry_after_sleep(error, attempt: int):
    text = str(error)
    wait = 15 * (attempt + 1)
    import re
    match = re.search(r"retry.?after[':\s]+(\d+)", text, re.IGNORECASE)
    if match:
        wait = min(int(match.group(1)) + 1, 120)
    time.sleep(wait)


def _query_resource_chunk(metrics_client, resource_id: str, metric_names: list,
                          aggregations: list, start, end, grain_seconds: int):
    """One query_resource call with 429-aware retry (2 attempts)."""
    from azure.monitor.query import MetricAggregationType

    agg_map = {"Maximum": MetricAggregationType.MAXIMUM, "Minimum": MetricAggregationType.MINIMUM,
               "Average": MetricAggregationType.AVERAGE, "Total": MetricAggregationType.TOTAL}
    for attempt in range(2):
        try:
            return metrics_client.query_resource(
                resource_uri=resource_id,
                metric_names=metric_names,
                timespan=(start, end),
                granularity=timedelta(seconds=grain_seconds),
                aggregations=[agg_map[a] for a in aggregations],
            )
        except Exception as e:
            if ("429" in str(e) or "TooManyRequests" in str(e)) and attempt == 0:
                log.warning("metrics_throttled", extra={"evt": {"resource": resource_id.split('/')[-1]}})
                _retry_after_sleep(e, attempt)
                continue
            raise


def _extract(result, metric_name: str, agg_field: str) -> dict:
    """MetricsQueryResult -> {ts_utc: value} for one metric/aggregation."""
    out = {}
    for metric in result.metrics:
        if metric.name != metric_name:
            continue
        for ts_elem in metric.timeseries:
            for point in ts_elem.data or []:
                value = getattr(point, agg_field, None)
                if value is not None:
                    ts = point.timestamp
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    out[ts] = value
    return out


def collect_vm_series(metrics_client, resource_id: str, display_name: str,
                      window: MonthWindow, metric_specs: list) -> dict:
    """All VM metrics for one resource across all chunks.
    metric_specs: [(kind, metric_name, aggregation)].
    Returns {kind: {"name", "values", "legend_value"}} on the full 5-min grid."""
    grid = full_grid(window, GRAIN_SECONDS)
    metric_names = [m for _, m, _ in metric_specs]
    aggs_needed = sorted({a for _, _, a in metric_specs})
    per_metric_chunks = {kind: [] for kind, _, _ in metric_specs}

    for start, end in chunks(window):
        result = _query_resource_chunk(metrics_client, resource_id, metric_names,
                                       aggs_needed, start, end, GRAIN_SECONDS)
        for kind, metric_name, agg in metric_specs:
            field = agg.lower()  # MetricValue attrs: maximum/minimum/average/total
            chunk_map = _extract(result, metric_name, field)
            for ts in chunk_map:
                assert_grain_aligned(ts, window, GRAIN_SECONDS)
            per_metric_chunks[kind].append(chunk_map)

    out = {}
    for kind, metric_name, agg in metric_specs:
        values = densify(merge_chunks(per_metric_chunks[kind]), grid)
        out[kind] = {
            "name": display_name,
            "metric": metric_name,
            "aggregation": agg,
            "values": values,
            "legend_value": legend_aggregate(values, agg),
            "empty": series_is_empty(values),
            "all_zero": series_is_all_zero(values),
        }
    return out


def collect_simple_series(metrics_client, resource_id: str, display_name: str,
                          window: MonthWindow, metric_name: str, aggregation: str,
                          grain_seconds: int) -> dict:
    """One metric on one resource (NIC / storage), chunked + densified."""
    grid = full_grid(window, grain_seconds)
    chunk_maps = []
    for start, end in chunks(window):
        result = _query_resource_chunk(metrics_client, resource_id, [metric_name],
                                       [aggregation], start, end, grain_seconds)
        chunk_map = _extract(result, metric_name, aggregation.lower())
        for ts in chunk_map:
            assert_grain_aligned(ts, window, grain_seconds)
        chunk_maps.append(chunk_map)
    values = densify(merge_chunks(chunk_maps), grid)
    return {
        "name": display_name,
        "metric": metric_name,
        "aggregation": aggregation,
        "values": values,
        "legend_value": legend_aggregate(values, aggregation),
        "empty": series_is_empty(values),
        "all_zero": series_is_all_zero(values),
    }


# ------------------------------------------- VM resolution (explicit lists)

def resolve_vms(credential, subscription_ids: list, vm_names: list) -> tuple:
    """Resolve an EXPLICIT list of VM names (the team-maintained server list —
    no Azure-tag discovery) to [{'name','id','nic_ids'}].
    Returns (vms_in_input_order, missing_names)."""
    import azure.mgmt.resourcegraph as arg

    names = [str(n).strip() for n in vm_names if str(n).strip()]
    if not names:
        return [], []
    safe_names = [n.replace("'", "").replace("\\", "").lower() for n in names]
    name_list = ",".join(f"'{n}'" for n in safe_names)
    kql = (
        "resources"
        " | where type == 'microsoft.compute/virtualmachines'"
        f" | where tolower(name) in ({name_list})"
        " | extend nics = properties.networkProfile.networkInterfaces"
        " | project name, id, nics"
    )
    client = arg.ResourceGraphClient(credential, base_url="https://management.azure.com")
    request = arg.models.QueryRequest(
        subscriptions=subscription_ids, query=kql,
        options=arg.models.QueryRequestOptions(top=200, result_format="objectArray"),
    )
    rows = client.resources(request).data or []
    by_name = {}
    for row in rows:
        nic_ids = [n.get("id") for n in (row.get("nics") or []) if isinstance(n, dict) and n.get("id")]
        by_name[row["name"].lower()] = {"name": row["name"], "id": row["id"], "nic_ids": nic_ids}

    vms, missing = [], []
    for original in names:  # preserve the team's list order in charts/legends
        found = by_name.get(original.lower())
        if found:
            vms.append(found)
        else:
            missing.append(original)
    return vms, missing


def discover_storage_account(credential, subscription_ids: list, account_name: str):
    import azure.mgmt.resourcegraph as arg
    safe = str(account_name).replace("'", "").replace("\\", "").lower()
    kql = ("resources | where type == 'microsoft.storage/storageaccounts'"
           f" | where name == '{safe}' | project name, id | limit 1")
    client = arg.ResourceGraphClient(credential, base_url="https://management.azure.com")
    request = arg.models.QueryRequest(subscriptions=subscription_ids, query=kql,
                                      options=arg.models.QueryRequestOptions(top=1, result_format="objectArray"))
    rows = client.resources(request).data or []
    return rows[0]["id"] if rows else None


def collect_alerts(credential, subscription_ids: list, window: MonthWindow, top: int) -> dict:
    """Fired alerts in the window: severity counts + first `top` rows."""
    import azure.mgmt.resourcegraph as arg
    kql = (
        "alertsmanagementresources"
        " | where type == 'microsoft.alertsmanagement/alerts'"
        f" | where todatetime(properties.essentials.startDateTime) >= datetime({window.start_utc.strftime('%Y-%m-%dT%H:%M:%SZ')})"
        f" and todatetime(properties.essentials.startDateTime) < datetime({window.end_utc.strftime('%Y-%m-%dT%H:%M:%SZ')})"
        " | extend sev = tostring(properties.essentials.severity),"
        " target = tostring(properties.essentials.targetResourceName)"
        " | project name, sev, target, fired = tostring(properties.essentials.startDateTime)"
        " | order by fired asc"
    )
    client = arg.ResourceGraphClient(credential, base_url="https://management.azure.com")
    request = arg.models.QueryRequest(
        subscriptions=subscription_ids, query=kql,
        options=arg.models.QueryRequestOptions(top=1000, result_format="objectArray"),
    )
    result = client.resources(request)
    rows = result.data or []
    sev_names = {"Sev0": "Critical", "Sev1": "Error", "Sev2": "Warning", "Sev3": "Informational", "Sev4": "Verbose"}
    counts = {label: 0 for label in sev_names.values()}
    for row in rows:
        label = sev_names.get(row.get("sev"))
        if label:
            counts[label] += 1
    return {
        "total": result.total_records,
        "counts": counts,
        "rows": [{"name": r.get("name", ""), "severity": f"{list(sev_names).index(r['sev'])} - {sev_names[r['sev']]}"
                  if r.get("sev") in sev_names else str(r.get("sev")),
                  "resource": r.get("target", "")} for r in rows[:top]],
        "shown": min(top, len(rows)),
    }


# ------------------------------------------------------------- snapshot

def write_snapshot(run_dir: str, chart_key: str, window: MonthWindow,
                   grain_seconds: int, series_list: list):
    """One gzipped JSON per chart: auditable, regenerable."""
    import os
    os.makedirs(run_dir, exist_ok=True)
    payload = {
        "schema_version": 1,
        "chart": chart_key,
        "window_utc": [window.start_utc.isoformat(), window.end_utc.isoformat()],
        "window_label_ist": window.label,
        "grain_seconds": grain_seconds,
        "series": [{**s, "values": s["values"]} for s in series_list],
    }
    path = os.path.join(run_dir, f"{chart_key}.json.gz")
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh, default=str)
    return path
