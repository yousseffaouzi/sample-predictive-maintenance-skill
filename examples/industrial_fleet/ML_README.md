# PDM-06C: Native trained-model demonstrator

This example uses the existing AWS sample Isolation Forest and AutoGluon
FailureClassifier implementations. The classifier uses a single
label_synthetic_stress target via the native multilabel interface so that
its outputs cannot be mistaken for real machine failure probabilities.

The label describes **present simulated overload/thermal stress**, not
future failure, lifetime, or a broken sensor. Current, temperature and speed
are perturbed coherently; electrical power is recomputed as V*I. ADC and
current-loop measurements are not corrupted. This is an illustrative
synthetic dataset, not physical evidence.

Training uses 12 synthetic identities and three seeds (2,880 rows);
held-out evaluation uses four different identities and two different seeds
(640 rows). The four live fixture identities and seed are distinct from
both. Only five numeric common features enter the models. Identity,
equipment, seed and sample position remain in a separate manifest.
Exact feature-row overlap across train/test is prohibited.

The Isolation Forest threshold derives from normal training scores only;
AutoGluon uses its default fixed decision threshold (calibration disabled),
with internal validation on training data. Held-out scores are reported
without tuning or cherry-picking. No physical accuracy or prognostic claim.

Run from the repository root in the locked environment:

```bash
uv run --frozen --extra serve python -m examples.industrial_fleet.train_models --output ./pdm06c-models --time-limit 60
```

The output directory must not already exist. The command creates actual
native model artifacts and a JSON report with confusion matrices, precision,
recall, F1, false-positive rate, ROC-AUC, average precision, per-equipment
breakdown and save/reload prediction parity. Only load trusted local
artifacts (joblib/pickle-based model formats). Model artifacts are not
committed. A separate CI fixture qualifies real MQTT inference via
EdgeInferenceComponent.run, with local output capture and device identity
assigned by the fixture. No AWS services or remote connectivity are used.
