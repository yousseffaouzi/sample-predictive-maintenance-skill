"""Device-isolated synthetic fleet diagnostic configuration and report routing."""
from dataclasses import asdict
import pandas as pd

from examples.industrial_fleet.simulate import readings
from pdm.monitoring import EdgeSensorMonitor, CurrentLoopConfig, capture_baseline


def config(device, seed):
    reference = pd.DataFrame(readings(device, (seed+1000003) % 2**32, 120))
    return {
        "window_samples":16,"warmup_samples":5,"report_every":1,"max_gap_seconds":10,
        "min_samples":5,
        "baselines":[asdict(x) for x in capture_baseline(reference,["motor_temperature_c"])],
        "flatlines":{"adc_code":{"tolerance":0,"min_consecutive_samples":4}},
        "saturation":{"adc_code":{"lower_limit":0,"upper_limit":4095,"min_consecutive_samples":4}},
        "current_loops":{"transmitter_current_ma":asdict(CurrentLoopConfig.ne43_example(4))},
        "dropouts":{"motor_current_a":{"min_recovered_episodes":3,"sustained_run_samples":4}},
        "plausibility":{"power":{"relation":"dc_power","measured":"electrical_power_w",
                                "inputs":["supply_voltage_v","motor_current_a"],
                                "absolute_tolerance":1,"relative_tolerance":.05,
                                "min_consecutive_samples":4}},
    }


def flags(report):
    d = report["diagnostics"]
    return {
        "missing_channel":d["availability"][0]["status"] == "missing_column",
        "stuck_at":d["flatlines"][0]["status"] == "suspected_flatline",
        "lower_rail":d["saturation"][0]["lower"]["longest_run"] >= 4,
        "upper_rail":d["saturation"][0]["upper"]["longest_run"] >= 4,
        "loop_low_alarm":d["current_loops"][0]["low_alarm_suspected"],
        "loop_high_alarm":d["current_loops"][0]["high_alarm_suspected"],
        "intermittent_dropout":d["dropouts"][0]["intermittent_suspected"],
        "sustained_dropout":d["dropouts"][0]["sustained_suspected"],
        "power_inconsistency":d["plausibility"][0]["status"] == "suspected_inconsistency",
    }


class FleetMonitor:
    """Separate existing EdgeSensorMonitor per configured identity; no pooling."""
    def __init__(self, devices, seed):
        devices = tuple(devices)
        if not 1 <= len(devices) <= 16 or len({d.device_id for d in devices}) != len(devices):
            raise ValueError("invalid fleet device identities")
        self.monitors = {d.device_id:EdgeSensorMonitor(config(d,seed)) for d in devices}
        self.tokens = {}

    def observe(self, device_id, reading, receipt_time, token=None):
        if device_id not in self.monitors:
            raise ValueError("unknown device identity")
        monitor = self.monitors[device_id]
        if device_id not in self.tokens or self.tokens[device_id] != token:
            monitor.reset()
            self.tokens[device_id] = token
        if reading is None:
            monitor.reset()
            return None
        report = monitor.observe(reading, receipt_time)
        if report is not None:
            return {"device_id":device_id, **report}
        return None
