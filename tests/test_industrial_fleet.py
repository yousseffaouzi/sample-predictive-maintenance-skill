import math
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys,"path",[str(ROOT),*sys.path]):
    from examples.industrial_fleet.simulate import DEVICES, Device, SCENARIOS, readings, fleet_streams, envelopes, device_seed
    from examples.industrial_fleet.monitor import FleetMonitor, flags


def test_profiles_and_seeds():
    assert len({device_seed(d,42) for d in DEVICES}) == 4
    streams = fleet_streams()
    assert streams == fleet_streams()
    assert streams != fleet_streams(seed=43)
    for device in DEVICES:
        for row in streams[device.device_id]:
            assert all(type(v) in (int,float) and math.isfinite(v) for v in row.values())
            assert row["electrical_power_w"] == pytest.approx(row["supply_voltage_v"]*row["motor_current_a"],abs=.000006)
            assert not {"device_id","scenario","sample_index"} & row.keys()
    assert "flow_l_min" in streams["pump-01"][0]
    assert "discharge_temperature_c" in streams["compressor-01"][0]
    assert "torque_nm" in streams["conveyor-01"][0]
    assert len(list(envelopes(DEVICES,streams))) == 160


@pytest.mark.parametrize("device",DEVICES,ids=lambda d:d.device_id)
@pytest.mark.parametrize("scenario",SCENARIOS[1:])
@pytest.mark.parametrize("seed",[0,1,2])
def test_paired_fleet_isolation(device,scenario,seed):
    normal = fleet_streams(seed=seed)
    fault = fleet_streams(seed=seed,target=device.device_id,scenario=scenario)
    target = device.device_id
    assert normal[target] != fault[target]
    for d in DEVICES:
        if d.device_id != target:
            assert normal[d.device_id] == fault[d.device_id]
    if scenario != "missing_channel":
        assert normal[target][:10] == fault[target][:10]
        assert normal[target][18:] == fault[target][18:]
    # Score the exact same target and all three unaffected peers per prefix.
    # A single baseline replay per test deliberately checks every control.
    for streams,is_fault in ((normal,False),(fault,True)):
        monitor = FleetMonitor(DEVICES,seed)
        first = None
        final = None
        for event in envelopes(DEVICES,streams):
            name = event["device_id"]
            i = event["sample_index"]
            report = monitor.observe(name,event["features"],float(i),token=name)
            if report is None:
                continue
            assert report["device_id"] == name
            active = flags(report)
            if not is_fault or name != target:
                assert not any(active.values())
            elif active[scenario] and first is None:
                first = i
            if name == target:
                final = active[scenario]
        if is_fault:
            assert first is not None
            if scenario != "missing_channel":
                assert first >= 10
                assert final is False


def test_session_reset_is_device_local():
    fleet = FleetMonitor(DEVICES,0)
    streams = fleet_streams(seed=0)
    a,b = [d.device_id for d in DEVICES[:2]]
    for i in range(5):
        for name in (a,b):
            fleet.observe(name,streams[name][i],i,token=1)
    assert fleet.observe(a,None,5,token=2) is None
    assert fleet.observe(a,streams[a][5],5,token=2) is None
    report = fleet.observe(b,streams[b][5],5,token=1)
    assert report["accepted_since_reset"] == 6
    with pytest.raises(ValueError):
        fleet.observe("unknown",{},5)


@pytest.mark.parametrize("kwargs",[
    {"seed":-1},{"seed":True},{"target":"unknown","scenario":"stuck_at"},
    {"target":"motor-01"},{"scenario":"stuck_at"},{"scenario":"unknown"},
])
def test_invalid_plan(kwargs):
    with pytest.raises(ValueError):
        fleet_streams(**kwargs)


def test_invalid_identity_and_duplicates():
    with pytest.raises(ValueError):
        Device("a/b","motor")
    with pytest.raises(ValueError):
        Device("a","unknown")
    with pytest.raises(ValueError):
        fleet_streams([DEVICES[0],DEVICES[0]])
