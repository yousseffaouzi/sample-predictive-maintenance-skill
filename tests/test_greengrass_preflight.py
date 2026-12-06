"""Local package and original recipe lifecycle contract tests."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
import zipfile

import pytest
import yaml

ROOT=Path(__file__).resolve().parents[1]
with patch.object(sys,"path",[str(ROOT),*sys.path]):
    from examples.greengrass_preflight import prepare


def fixture(tmp_path):
    root=tmp_path/"repo"
    (root/"edge_component/sensor_sources").mkdir(parents=True)
    (root/"pdm").mkdir()
    (root/"edge_component/main.py").write_text("# main")
    (root/"edge_component/sensor_sources/base.py").write_text("# source")
    (root/"pdm/base.py").write_text("# pdm")
    (root/".python-version").write_text("3.12\n")
    (root/"edge_component/recipe.yaml").write_text("recipe")
    model=tmp_path/"model"
    model.mkdir()
    (model/"metadata.json").write_text(json.dumps({"formulation":"anomaly_detection"}))
    (model/"model.joblib").write_bytes(b"fixture, not a real model")
    csv=tmp_path/"data.csv"
    csv.write_text("voltage\n24\n")
    return root,model,csv


def test_archive_layout_and_manifest(tmp_path):
    root,model,csv=fixture(tmp_path)
    output=tmp_path/"package"
    def export(extras,output,project_dir):
        assert extras==["edge"] and project_dir==root
        output.write_text("fixture requirements")
    with patch.object(prepare,"export_requirements",export):
        manifest=prepare.build(model,csv,output,root)
    archive=output/"pdm-inference.zip"
    assert manifest["archive_sha256"]==prepare.sha256(archive)
    assert manifest["recipe_sha256"]==prepare.sha256(output/"recipe.yaml")
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist())==set(manifest["files"])
        assert {"main.py","pdm/base.py","sensor_sources/base.py","model/metadata.json",
                "data/device_sensors.csv","requirements.txt","python-version.txt"}<=set(z.namelist())
        for name in z.namelist():
            import hashlib
            assert hashlib.sha256(z.read(name)).hexdigest()==manifest["files"][name]
    with pytest.raises(FileExistsError):
        prepare.build(model,csv,output,root)


def test_reject_model_symlink(tmp_path):
    root,model,csv=fixture(tmp_path)
    (model/"outside").symlink_to(csv)
    with pytest.raises(ValueError,match="symlink"):
        prepare.build(model,csv,tmp_path/"package",root)


def test_recipe_keeps_csv_and_ipc_topic():
    r=yaml.safe_load((ROOT/"edge_component/recipe.yaml").read_text())
    config=r["ComponentConfiguration"]["DefaultConfiguration"]
    assert config["SensorSource"]=="csv" and config["SensorMonitoring"]=={}
    assert config["PredictionTopic"]=="things/{iot:thingName}/pdm/predictions"
    run=r["Manifests"][0]["Lifecycle"]["run"]["Script"]
    assert "--local" not in run
    assert 'exec /home/ggc_user/.venv/bin/python' in run


def test_python_mismatch_does_not_reach_pip(tmp_path):
    r=yaml.safe_load((ROOT/"edge_component/recipe.yaml").read_text())
    script=r["Manifests"][0]["Lifecycle"]["install"]["Script"]
    venv=tmp_path/"venv"
    (venv/"bin").mkdir(parents=True)
    (venv/"bin/python").symlink_to(sys.executable)
    pip=venv/"bin/pip"
    marker=tmp_path/"pip-called"
    pip.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    pip.chmod(0o755)
    artifact=tmp_path/"artifacts"/"pdm-inference"
    artifact.mkdir(parents=True)
    (artifact/"python-version.txt").write_text("0.0\n")
    rendered=script.replace("/home/ggc_user/.venv",str(venv)).replace(
        "{artifacts:decompressedPath}",str(artifact.parent))
    result=subprocess.run(["sh","-c",rendered],capture_output=True,text=True,timeout=10)
    assert result.returncode!=0
    assert "!= training Python" in result.stderr
    assert not marker.exists()
