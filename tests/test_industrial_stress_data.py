import math

import pandas as pd
import pytest

from examples.industrial_fleet.stress_data import (
    FEATURES,LABEL,TRAIN_DEVICES,TEST_DEVICES,LIVE_DEVICES,TRAIN_SEEDS,TEST_SEEDS,
    LIVE_SEED,stress_stream,splits,
)


def test_disjoint_splits_and_feature_schema():
    train,test,tm,em=splits()
    assert train.shape==(2880,6)
    assert test.shape==(640,6)
    assert list(train.columns)==[*FEATURES,LABEL]
    assert set(tm.device_id).isdisjoint(em.device_id)
    assert set(tm.seed).isdisjoint(em.seed)
    assert {d.device_id for d in LIVE_DEVICES}.isdisjoint(set(tm.device_id)|set(em.device_id))
    assert LIVE_SEED not in set(tm.seed)|set(em.seed)
    assert set(train[LABEL])==set(test[LABEL])=={0,1}
    assert not set(map(tuple,train[list(FEATURES)].itertuples(index=False,name=None))) & set(
        map(tuple,test[list(FEATURES)].itertuples(index=False,name=None)))
    a,b,_,_=splits()
    pd.testing.assert_frame_equal(train,a)
    pd.testing.assert_frame_equal(test,b)


@pytest.mark.parametrize("device",LIVE_DEVICES,ids=lambda d:d.device_id)
def test_stress_labels_and_coherence(device):
    rows,labels=stress_stream(device,LIVE_SEED,40,10,8)
    normal,other=stress_stream(device,LIVE_SEED,40,20,8)
    assert labels==[0]*10+[1]*8+[0]*22
    assert rows[:10]==normal[:10]
    assert rows[28:]==normal[28:]
    assert all(row["motor_current_a"]>normal[i]["motor_current_a"] for i,row in enumerate(rows) if 10<=i<18)
    for row in rows:
        assert LABEL not in row and "device_id" not in row
        assert all(math.isfinite(x) for x in row.values())
        assert row["electrical_power_w"]==pytest.approx(row["supply_voltage_v"]*row["motor_current_a"],abs=.000006)
    assert [r["adc_code"] for r in rows]==[r["adc_code"] for r in normal]
    assert [r["transmitter_current_ma"] for r in rows]==[r["transmitter_current_ma"] for r in normal]


@pytest.mark.parametrize("samples,onset,length",[(40,0,8),(40,10,30),(40,10,0),(40,True,8)])
def test_invalid_stress_interval(samples,onset,length):
    with pytest.raises(ValueError):
        stress_stream(LIVE_DEVICES[0],LIVE_SEED,samples,onset,length)
