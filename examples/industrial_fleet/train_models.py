"""Train, save, reload and score existing native models on synthetic stress data."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score)

from pdm.base import PDMModel
from pdm.anomaly_detection.model import AnomalyDetector
from pdm.fault_prediction.model import FailureClassifier
from examples.industrial_fleet.stress_data import FEATURES,LABEL,splits


def metrics(y, predicted, scores):
    tn,fp,fn,tp = confusion_matrix(y,predicted,labels=[0,1]).ravel()
    return {"samples":len(y),"tp":int(tp),"tn":int(tn),"fp":int(fp),"fn":int(fn),
            "precision":float(precision_score(y,predicted,zero_division=0)),
            "recall":float(recall_score(y,predicted,zero_division=0)),
            "f1":float(f1_score(y,predicted,zero_division=0)),
            "false_positive_rate":float(fp/(fp+tn)) if fp+tn else None,
            "roc_auc":float(roc_auc_score(y,scores)),
            "average_precision":float(average_precision_score(y,scores))}


def evaluate(model, kind, test, meta):
    result = model.predict(test[list(FEATURES)]).predictions
    score, pred = ("anomaly_score","is_anomaly") if kind=="anomaly_detection" else (
        LABEL+"_proba",LABEL+"_pred")
    if set(result.columns) != {score,pred} or len(result)!=len(test):
        raise AssertionError("unexpected native prediction schema")
    if not np.isfinite(result[score]).all() or not set(result[pred]).issubset({0,1}):
        raise AssertionError("invalid native predictions")
    groups = {}
    for name in sorted(meta.equipment.unique()):
        mask = meta.equipment==name
        groups[name] = metrics(test.loc[mask,LABEL],result.loc[mask,pred],result.loc[mask,score])
    return result,{"overall":metrics(test[LABEL],result[pred],result[score]),"by_equipment":groups}


def train_models(output, time_limit=60):
    output = Path(output)
    output.mkdir(parents=True,exist_ok=False)
    train,test,train_meta,test_meta=splits()
    X_train=train[list(FEATURES)+[LABEL]]
    X_test=test[list(FEATURES)+[LABEL]]
    results={}
    for kind,model in (("anomaly_detection",AnomalyDetector(contamination=.05,n_estimators=100)),
                       ("multilabel",FailureClassifier())):
        model_dir=output/kind
        if kind=="anomaly_detection":
            # Existing wrapper selects normal-only training using label_*.
            result=model.train(X_train,X_test)
        else:
            # Single synthetic label on the existing multilabel API, no held-out tuning.
            result=model.train(X_train,X_test,output=model_dir,time_limit=time_limit,
                               presets="medium_quality",use_smote=False,
                               optimize_threshold=False)
        model.save(model_dir)
        before,stats=evaluate(model,kind,test,test_meta)
        loaded=PDMModel.get_model_class(kind).load(model_dir)
        if tuple(loaded.feature_names)!=FEATURES:
            raise AssertionError("unexpected model features")
        after,after_stats=evaluate(loaded,kind,test,test_meta)
        pd.testing.assert_frame_equal(before,after,check_exact=False,rtol=1e-10,atol=1e-12)
        if stats!=after_stats:
            raise AssertionError("reload changed evaluation")
        results[kind]={"metrics":stats,"native_training_metrics":result.metrics,
                       "reload_parity_samples":len(test),
                       "features":list(loaded.feature_names),
                       "threshold":float(loaded.threshold if kind=="anomaly_detection"
                                         else loaded.thresholds[LABEL])}
    report={"schema_version":1,"origin":"synthetic","label":LABEL,
            "label_meaning":"present simulated overload/thermal stress, not future failure",
            "split":{"train_samples":len(train),"test_samples":len(test),
                     "train_positive":int(train[LABEL].sum()),"test_positive":int(test[LABEL].sum()),
                     "train_devices":sorted(train_meta.device_id.unique()),
                     "test_devices":sorted(test_meta.device_id.unique()),
                     "train_seeds":sorted(map(int,train_meta.seed.unique())),
                     "test_seeds":sorted(map(int,test_meta.seed.unique())),
                     "device_and_seed_disjoint":True,"exact_feature_overlap":0},
            "models":results}
    # Serialize measured metrics before gating; do not hide weak performance.
    (output/"training-report.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True,help="new directory; never overwrite")
    parser.add_argument("--time-limit",type=int,default=60)
    args=parser.parse_args()
    if not 10<=args.time_limit<=600:
        parser.error("time limit must be 10 to 600 seconds")
    report=train_models(args.output,args.time_limit)
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
