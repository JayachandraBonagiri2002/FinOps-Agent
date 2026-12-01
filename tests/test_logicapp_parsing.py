"""Offline tests for Logic App workflow parsing — classification, VM-list
detection, entry matching/building. Run: python -m pytest tests/ -q
(or plain: python tests/test_logicapp_parsing.py)"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("AZURE_SUBSCRIPTION_ID", "test")  # keep module import happy

from tools.azure_live import (  # noqa: E402
    _classify_logicapp, _find_vm_lists, _vm_entry_matches,
    _build_vm_entry, _extract_recurrence, _looks_like_vm_list,
)


class FakeVM:
    id = "/subscriptions/sub-1/resourceGroups/WE-NP-RG-01/providers/Microsoft.Compute/virtualMachines/zs-sw-409"
    name = "zs-sw-409"


# --- Realistic workflow shapes ---

SHUTDOWN_WORKFLOW = {
    "definition": {
        "triggers": {
            "Recurrence": {"type": "Recurrence", "recurrence": {
                "frequency": "Day", "interval": 1,
                "schedule": {"hours": [20], "minutes": [0]}, "timeZone": "India Standard Time"}},
        },
        "parameters": {},
        "actions": {
            "For_each_VM": {
                "type": "Foreach",
                "foreach": "@variables('VMList')",
                "actions": {
                    "Deallocate_VM": {
                        "type": "Http",
                        "inputs": {"method": "POST",
                                   "uri": "https://management.azure.com@{items('For_each_VM')}/deallocate?api-version=2024-03-01"},
                    },
                },
            },
            "Init_VMList": {
                "type": "InitializeVariable",
                "inputs": {"variables": [{
                    "name": "VMList", "type": "Array",
                    "value": [
                        "/subscriptions/sub-1/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/xc-s-zl05409",
                        "/subscriptions/sub-1/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/xc-s-zl05410",
                    ],
                }]},
            },
        },
    },
    "parameters": {},
    "state": "Enabled",
}

START_WORKFLOW_PARAM = {
    "definition": {
        "triggers": {"Recurrence": {"type": "Recurrence", "recurrence": {"frequency": "Day", "interval": 1}}},
        "parameters": {"TargetVMs": {"type": "Array", "defaultValue": []}},
        "actions": {
            "Start_VMs": {
                "type": "Foreach",
                "foreach": "@parameters('TargetVMs')",
                "actions": {"Start": {"type": "ApiConnection", "inputs": {
                    "path": "/subscriptions/@{item().sub}/resourcegroups/@{item().rg}/providers/Microsoft.Compute/virtualMachines/@{item().vmName}/start"}}},
            },
        },
    },
    "parameters": {"TargetVMs": {"value": [
        {"vmName": "xc-s-zw05322", "rg": "WE-NP-RG-01", "sub": "sub-1"},
        {"vmName": "xc-s-zw05323", "rg": "WE-NP-RG-01", "sub": "sub-1"},
    ]}},
    "state": "Enabled",
}

TAG_DRIVEN_WORKFLOW = {
    "definition": {
        "triggers": {"Recurrence": {"type": "Recurrence", "recurrence": {"frequency": "Day", "interval": 1}}},
        "actions": {
            "Query": {"type": "Http", "inputs": {
                "uri": "https://management.azure.com/providers/Microsoft.ResourceGraph/resources",
                "body": {"query": "resources | where tags['AutoShutdown'] == 'true'"}}},
            "PowerOff": {"type": "Http", "inputs": {"uri": "...powerOff..."}},
        },
    },
    "parameters": {},
}


def test_classification():
    assert _classify_logicapp(json.dumps(SHUTDOWN_WORKFLOW["definition"])) == "vm_shutdown"
    assert _classify_logicapp(json.dumps(START_WORKFLOW_PARAM["definition"])) == "vm_start"
    assert _classify_logicapp(json.dumps(TAG_DRIVEN_WORKFLOW["definition"])) == "vm_shutdown"
    assert _classify_logicapp('{"actions":{"Send_email":{"type":"ApiConnection"}}}') == "other"
    # A name like "vm-startup-notifier" must NOT fool start detection via unrelated text
    assert _classify_logicapp('{"triggers":{"r":{"recurrence":{"startTime":"2026-01-01"}}}}') == "other"


def test_find_vm_lists_variable():
    lists = _find_vm_lists(SHUTDOWN_WORKFLOW)
    assert len(lists) == 1
    assert lists[0]["kind"] == "initialize_variable"
    assert lists[0]["name"] == "VMList"
    assert len(lists[0]["values"]) == 2


def test_find_vm_lists_parameter_objects():
    lists = _find_vm_lists(START_WORKFLOW_PARAM)
    assert any(c["kind"] == "workflow_parameter" and c["name"] == "TargetVMs" for c in lists)


def test_tag_driven_has_no_lists():
    assert _find_vm_lists(TAG_DRIVEN_WORKFLOW) == []


def test_entry_matching():
    rid = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/zs-sw-409"
    assert _vm_entry_matches(rid, "zs-sw-409")
    assert _vm_entry_matches(rid, "ZS-SW-409")
    assert _vm_entry_matches("zs-sw-409", "zs-sw-409")
    assert not _vm_entry_matches(rid, "zs-sw-410")
    assert _vm_entry_matches({"vmName": "zs-sw-409", "rg": "x"}, "zs-sw-409")
    assert not _vm_entry_matches({"vmName": "other"}, "zs-sw-409")


def test_build_entry_formats():
    # resource-ID list -> new entry is the full ID
    entry, err = _build_vm_entry(["/subscriptions/s/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/a"], FakeVM)
    assert err is None and entry == FakeVM.id
    # plain-name list -> new entry is the bare name
    entry, err = _build_vm_entry(["other-vm"], FakeVM)
    assert err is None and entry == "zs-sw-409"
    # object list -> same keys, name/rg/sub filled from the VM
    entry, err = _build_vm_entry([{"vmName": "x", "rg": "oldrg", "sub": "oldsub"}], FakeVM)
    assert err is None
    assert entry == {"vmName": "zs-sw-409", "rg": "WE-NP-RG-01", "sub": "sub-1"}


def test_recurrence():
    rec = _extract_recurrence(SHUTDOWN_WORKFLOW["definition"])
    assert rec["frequency"] == "Day" and rec["schedule"] == {"hours": [20], "minutes": [0]}


def test_vm_list_heuristics():
    assert _looks_like_vm_list(["vm-1", "vm-2"])
    assert _looks_like_vm_list(["/subscriptions/x/providers/Microsoft.Compute/virtualMachines/a"])
    assert not _looks_like_vm_list([])
    assert not _looks_like_vm_list("not-a-list")
    assert not _looks_like_vm_list(["has spaces in it", "vm-2"])


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as e:
                failures += 1
                print(f"FAIL {name}: {e}")
    sys.exit(1 if failures else 0)
