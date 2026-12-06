# PDM-06C qualification gates (predeclared)
Candidate: 772f7630253488c57c920a2b9fe98997b511cfdc. Native model files, source modules, diagnostics and locks
unchanged. Full regression on draft PR; separate actual training and live test.
Held-out 640 rows per model, exact train/test row overlap zero, disjoint
identities/seeds, 1,280 save/reload comparisons. Synthetic sanity targets:
classifier F1 >= 0.70 and anomaly ROC-AUC >= 0.75, both measured on held-out
data. These modest demonstration targets are not physical validation or
production readiness criteria. Report all metrics even if targets fail.
Eight model/device live runs, 128 exact MQTT readings and prediction parity
checks, 96 native monitoring reports. Actual EdgeInferenceComponent.run
and native model load/predict; only local sink and receipt instrumentation
are replaced. Local identity assigned by fixture, not production routing.
Report live scores without tuning. No AWS calls or real failure forecasts.
