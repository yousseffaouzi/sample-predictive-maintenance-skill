# PDM-04C qualification branch

Combines exact PDM-04A 7da4d3e1d25efaad6b45f3b42c25c0ff594d046e and PDM-04B 45738293eb10a1e7947258f76ea4f5ab8a13f4f7 with test-only scripts. Both original candidates remain independent. Runs nine fault scenarios against three deterministic seeds with separate paired normal controls through a real loopback Mosquitto broker. All six diagnostics run per prefix. A 16-sample rolling window permits historical fault evidence to age out. A missing-channel schema fault has no temporal latency or recovery score.

The publisher waits for the test consumer before the next sample; this is not a throughput or QoS reliability benchmark. Exact payload and receipt-count checks reject silent loss or reordering. Independent direct monitor replay verifies transported diagnostic equality. The existing edge component's predict method is exercised with a deterministic stub model to verify feature and output parity; no trained-model accuracy claim. All results are synthetic, not physical or AWS deployment validation.

Acceptance: 27 detected fault cases, zero target or any-diagnostic control alerts, zero premature target alerts, 24 temporal recoveries, and 2160 exact readings and stub-prediction parity checks. Actual measured results are in the CI report, not asserted here.
