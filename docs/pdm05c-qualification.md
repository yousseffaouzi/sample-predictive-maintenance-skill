# PDM-05C multi-protocol benchmark

Test-only branch combining the qualified MQTT integration dc45de1d7395b2618357827fac2d764f797aa8ec, Modbus module 7962f724d254028583b8d6ed65d65cd2d502bb1c, and OPC UA module 9de008af85edc45831ee075cb43eda97a33b3fb7. The existing MQTT CLI is preserved; Modbus and OPC UA are instantiated directly to avoid conflicting independent CLI changes. This is not a unified deployable CLI.

Six common numeric faults (stuck-at, lower/upper rail, low/high current alarm, power inconsistency) run across MQTT, Modbus TCP and OPC UA at seeds 0,1,2. Three missing-channel/dropout cases run on MQTT only; fixed Modbus blocks and OPC UA whole-snapshot rejection cannot express those as equivalent numeric readings. Separate qualified PDM-05A/B runtime gates cover transport rejection and recovery; exclusions are not detection failures.

All inputs share a quantized unsigned 16-bit register grid. The fixtures are consumer-paced and local only. Each poll has one fixture row, with exact received-vs-expected payload, continuity, direct monitor and deterministic stub prediction checks. Cross-protocol summary parity includes first alert positions, final flags and counts. The OPC UA fixture uses an external PreRead callback to advance the simulated row and internal server writes only; external client writes are rejected. The Modbus fixture checks FC04/address/count/unit per request.

Targets (not measured until CI succeeds): 63 paired fault/control cases, 126 streams, 5040 exact readings, 60 temporal recoveries, zero control or premature alerts, 36 cross-protocol comparisons. No throughput, physical accuracy, real trained model, remote security or deployed AWS claim.
