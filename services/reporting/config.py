"""
Utilisation Report configuration: YAML-driven template.

MANDATED METRIC RULES (never overridable by config — validation hard-fails):
    CPU utilization        -> Maximum @ 5 min
    Data/OS disk (%)       -> Maximum @ 5 min
    Available Memory Bytes -> Minimum @ 5 min
Nothing may default to "Auto" granularity or Average for these.

FLAGGED defaults (set in YAML, surfaced in the run summary — review, don't
change silently):
  - NIC Bytes Sent/Received: the API offers ONLY the Total aggregation for
    BytesSentRate/BytesReceivedRate (the spec assumed Max — impossible).
  - Storage: Used capacity = Average @ PT1H (the only grains the metric
    emits); Ingress/Egress = Maximum.
  - disk_metric_family: 'bandwidth' vs 'iops' — both platform metric pairs
    match the reference look; the acceptance month decides.
"""
import os
from dataclasses import dataclass, field

import yaml

CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "config", "utilisation_report.yaml",
)

GRAIN_MINUTES = 5

# kind -> (metric resolver, required aggregation, unit)
VM_CHART_KINDS = ("memory", "cpu", "disk_app", "disk_root")
REQUIRED_AGG = {"cpu": "Maximum", "disk_app": "Maximum", "disk_root": "Maximum", "memory": "Minimum"}
FORBIDDEN_AGGS = {"average", "avg", "auto", "none", ""}

DISK_METRICS = {
    "bandwidth": {"disk_app": "Data Disk Bandwidth Consumed Percentage",
                  "disk_root": "OS Disk Bandwidth Consumed Percentage"},
    "iops": {"disk_app": "Data Disk IOPS Consumed Percentage",
             "disk_root": "OS Disk IOPS Consumed Percentage"},
}


class ConfigError(ValueError):
    pass


@dataclass
class Tier:
    key: str
    display: str


@dataclass
class Environment:
    key: str
    heading: str
    include_network: bool
    vms: dict  # tier_key -> [vm names] — EXPLICIT lists, no Azure-tag discovery


@dataclass
class StorageAccount:
    name: str
    section: str  # e.g. "Prod Blob Storage"


@dataclass
class ReportConfig:
    client: str
    title: str
    disk_metric_family: str
    environments: list          # [Environment] in report order
    tiers: list                 # [Tier] in report order
    titles: dict                # "{env}.{tier}.{kind}" -> chart title
    storage_accounts: list      # [StorageAccount]
    storage_aggs: dict          # metric key -> aggregation (flagged defaults)
    network_agg: str            # flagged default (API: Total only)
    alerts_top: int = 100
    flagged_defaults: list = field(default_factory=list)

    def vm_metric(self, kind: str) -> str:
        if kind == "memory":
            return "Available Memory Bytes"
        if kind == "cpu":
            return "Percentage CPU"
        return DISK_METRICS[self.disk_metric_family][kind]

    def vm_aggregation(self, kind: str) -> str:
        return REQUIRED_AGG[kind]

    def chart_title(self, env_key: str, tier_key: str, kind: str) -> str:
        key = f"{env_key}.{tier_key}.{kind}"
        if key not in self.titles:
            raise ConfigError(f"missing chart title for '{key}' in config.titles")
        return self.titles[key]

    def vms_for(self, env_key: str, tier_key: str) -> list:
        for env in self.environments:
            if env.key == env_key:
                return list(env.vms.get(tier_key, []))
        return []


def _require(d: dict, key: str, path: str):
    if key not in d:
        raise ConfigError(f"config missing required key '{path}.{key}'")
    return d[key]


def load_config(path: str = None) -> ReportConfig:
    path = path or CONFIG_PATH
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)  # safe_load ONLY (security mandate)
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")

    # --- hard validation of the mandated aggregations -----------------
    overrides = raw.get("vm_metric_aggregations") or {}
    for kind, agg in overrides.items():
        if kind in REQUIRED_AGG and str(agg) != REQUIRED_AGG[kind]:
            raise ConfigError(
                f"vm_metric_aggregations.{kind}={agg!r} violates the mandated rule "
                f"({kind} must be {REQUIRED_AGG[kind]} @ {GRAIN_MINUTES} min — fixed, not configurable)"
            )
    if int(raw.get("granularity_minutes", GRAIN_MINUTES)) != GRAIN_MINUTES:
        raise ConfigError(f"granularity_minutes must be {GRAIN_MINUTES} (mandated); got {raw.get('granularity_minutes')}")

    family = str(raw.get("disk_metric_family", "bandwidth"))
    if family not in DISK_METRICS:
        raise ConfigError(f"disk_metric_family must be one of {sorted(DISK_METRICS)}; got {family!r}")

    net_agg = str(raw.get("network_aggregation", "Total"))
    if net_agg.lower() in FORBIDDEN_AGGS:
        raise ConfigError(f"network_aggregation may not be '{net_agg}' (no Auto/Average)")

    storage_aggs = {
        "used_capacity": str((raw.get("storage_aggregations") or {}).get("used_capacity", "Average")),
        "ingress": str((raw.get("storage_aggregations") or {}).get("ingress", "Maximum")),
        "egress": str((raw.get("storage_aggregations") or {}).get("egress", "Maximum")),
    }
    for key, agg in storage_aggs.items():
        if key != "used_capacity" and agg.lower() in FORBIDDEN_AGGS:
            raise ConfigError(f"storage_aggregations.{key} may not be '{agg}'")

    tiers = [Tier(key=_require(t, "key", "tiers[]"), display=_require(t, "display", "tiers[]"))
             for t in _require(raw, "tiers", "")]
    tier_keys = [t.key for t in tiers]

    environments = []
    for env_key, env_raw in _require(raw, "environments", "").items():
        vms_raw = _require(env_raw, "vms", f"environments.{env_key}")
        vms = {}
        for tier_key in tier_keys:
            if tier_key not in vms_raw:
                raise ConfigError(
                    f"environments.{env_key}.vms is missing the '{tier_key}' server list "
                    "(explicit VM names — this report does NOT use Azure tags)"
                )
            names = [str(n).strip() for n in (vms_raw[tier_key] or []) if str(n).strip()]
            vms[tier_key] = names
        environments.append(Environment(
            key=env_key,
            heading=_require(env_raw, "heading", f"environments.{env_key}"),
            include_network=bool(env_raw.get("include_network", False)),
            vms=vms,
        ))

    titles = dict(_require(raw, "titles", ""))
    # Every env × tier × kind (+ network for network-enabled envs) must have a title
    for env in environments:
        kinds = list(VM_CHART_KINDS) + (["network"] if env.include_network else [])
        for tier in tiers:
            for kind in kinds:
                key = f"{env.key}.{tier.key}.{kind}"
                if key not in titles:
                    raise ConfigError(f"titles missing entry '{key}'")

    storage_accounts = [StorageAccount(name=_require(s, "name", "storage_accounts[]"),
                                       section=_require(s, "section", "storage_accounts[]"))
                        for s in _require(raw, "storage_accounts", "")]

    flagged = [
        f"network_aggregation={net_agg} (API offers Total only for NIC BytesSent/ReceivedRate; spec assumed Max — review)",
        f"storage_aggregations={storage_aggs} (inferred from reference screenshots — review)",
        f"disk_metric_family={family} (bandwidth vs iops both match the reference look — confirm in the acceptance month)",
    ]

    return ReportConfig(
        client=str(raw.get("client", "default")),
        title=str(raw.get("title", "PROD & STAGE ALERTS")),
        disk_metric_family=family,
        environments=environments,
        tiers=tiers,
        titles=titles,
        storage_accounts=storage_accounts,
        storage_aggs=storage_aggs,
        network_agg=net_agg,
        alerts_top=int(raw.get("alerts_top", 100)),
        flagged_defaults=flagged,
    )
