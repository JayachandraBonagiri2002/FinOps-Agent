"""Live-path approval gates (tools/azure_live.py) with mocked Azure —
the production code path the demo tests don't reach."""
import json
from types import SimpleNamespace

from tools import azure_live


def _fake_vm(name="vm-test-01", sub="sub-aaa"):
    return SimpleNamespace(
        id=f"/subscriptions/{sub}/resourceGroups/rg-dev/providers/Microsoft.Compute/virtualMachines/{name}",
        name=name,
        type="Microsoft.Compute/virtualMachines",
        tags={},
    )


def test_live_destructive_queues_without_approval(tmp_store, monkeypatch):
    vm = _fake_vm()
    monkeypatch.setattr(azure_live, "_resolve_resource_matches", lambda n: ([(vm, "sub-aaa")], []))
    # get_clients must NOT be needed on the queue path for deallocate
    monkeypatch.setattr(azure_live, "get_clients", lambda s=None: (_ for _ in ()).throw(AssertionError("Azure touched on queue path")))

    result = json.loads(azure_live._live_execute_remediation(
        {"resource_name": vm.name, "action": "deallocate_vm", "requires_approval": False}, {},
    ))
    assert result["status"] == "pending_approval"
    assert result["resource_id"] == vm.id
    pending = tmp_store.list_pending_approvals()
    assert len(pending) == 1 and pending[0]["tool"] == "execute_remediation"


def test_live_resize_requires_explicit_size(tmp_store, monkeypatch):
    vm = _fake_vm()
    monkeypatch.setattr(azure_live, "_resolve_resource_matches", lambda n: ([(vm, "sub-aaa")], []))
    result = json.loads(azure_live._live_execute_remediation(
        {"resource_name": vm.name, "action": "resize_vm", "parameters": {}}, {},
    ))
    assert "error" in result and "new_size" in result["error"]
    assert tmp_store.count_pending() == 0  # nothing queued


def test_live_resize_blocked_below_60_days(tmp_store, monkeypatch):
    """Org policy: <40 daily CPU datapoints in the 60-day window blocks resize."""
    vm = _fake_vm()
    monkeypatch.setattr(azure_live, "_resolve_resource_matches", lambda n: ([(vm, "sub-aaa")], []))

    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    # Only 10 days of data — far below policy
    datapoints = [SimpleNamespace(time_stamp=now - timedelta(days=i), average=5.0, maximum=12.0)
                  for i in range(1, 11)]
    metrics_value = [SimpleNamespace(timeseries=[SimpleNamespace(data=datapoints)])]

    fake_compute = SimpleNamespace(
        virtual_machines=SimpleNamespace(
            list_available_sizes=lambda rg, name: [SimpleNamespace(name="Standard_D2s_v3")],
        ),
    )
    fake_monitor = SimpleNamespace(
        metrics=SimpleNamespace(list=lambda **kw: SimpleNamespace(value=metrics_value)),
    )
    monkeypatch.setattr(azure_live, "get_clients",
                        lambda s=None: {"compute": fake_compute, "monitor": fake_monitor})

    result = json.loads(azure_live._live_execute_remediation(
        {"resource_name": vm.name, "action": "resize_vm",
         "parameters": {"new_size": "Standard_D2s_v3"}}, {},
    ))
    assert result.get("status") == "blocked_by_policy"
    assert "60-day" in result["error"] or "60 day" in result["error"]
    assert tmp_store.count_pending() == 0


def test_live_resize_invalid_size_rejected(tmp_store, monkeypatch):
    vm = _fake_vm()
    monkeypatch.setattr(azure_live, "_resolve_resource_matches", lambda n: ([(vm, "sub-aaa")], []))
    fake_compute = SimpleNamespace(
        virtual_machines=SimpleNamespace(
            list_available_sizes=lambda rg, name: [SimpleNamespace(name="Standard_D4s_v3")],
        ),
    )
    monkeypatch.setattr(azure_live, "get_clients", lambda s=None: {"compute": fake_compute})
    result = json.loads(azure_live._live_execute_remediation(
        {"resource_name": vm.name, "action": "resize_vm",
         "parameters": {"new_size": "Standard_NOPE"}}, {},
    ))
    assert "not available" in result["error"]


def test_live_ambiguous_name_refused(tmp_store, monkeypatch):
    vm1, vm2 = _fake_vm(sub="sub-aaa"), _fake_vm(sub="sub-bbb")
    monkeypatch.setattr(azure_live, "_resolve_resource_matches",
                        lambda n: ([(vm1, "sub-aaa"), (vm2, "sub-bbb")], []))
    result = json.loads(azure_live._live_execute_remediation(
        {"resource_name": vm1.name, "action": "delete_resource"}, {},
    ))
    assert "ambiguous" in result["error"]
    assert tmp_store.count_pending() == 0


def test_assign_role_scope_constrained(tmp_store, monkeypatch):
    """Security: a management-group scope must be refused — grants are limited
    to the resolved subscription or below."""
    monkeypatch.setattr(azure_live, "_active_subs",
                        lambda: (["sub-aaa"], {"sub-aaa": "TEST-SUB"}))
    result = json.loads(azure_live._live_assign_role({
        "target_principal": "user@test.com",
        "role_name": "Reader",
        "filter_subscription": "TEST-SUB",
        "scope": "/providers/Microsoft.Management/managementGroups/mg-root",
    }, {}))
    assert "error" in result and "outside subscription" in result["error"]
    assert tmp_store.count_pending() == 0
