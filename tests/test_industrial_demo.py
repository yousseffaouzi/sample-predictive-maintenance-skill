"""Focused demo entry point checks (training and real broker covered in CI)."""
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]),*sys.path]):
    from examples.industrial_demo import run as demo


def test_existing_output_rejected(tmp_path):
    with pytest.raises(FileExistsError):
        demo.check_output(tmp_path)


def test_missing_parent_rejected(tmp_path):
    with pytest.raises(ValueError,match="parent"):
        demo.check_output(tmp_path/"missing"/"out")


def test_missing_broker_rejected(tmp_path):
    with patch.object(demo.shutil,"which",return_value=None):
        with pytest.raises(RuntimeError,match="mosquitto"):
            demo.check_output(tmp_path/"out")


@pytest.mark.parametrize("limit",[0,601,True,10.5])
def test_invalid_training_limit(tmp_path,limit):
    with pytest.raises(ValueError,match="time limit"):
        demo.run(tmp_path/"out",limit)
    assert not (tmp_path/"out").exists()


@pytest.fixture
def bundle(tmp_path):
    (tmp_path/"report.json").write_text("{}")
    manifest={"schema_version":1,"origin":"synthetic",
              "files":{"report.json":hashlib.sha256(b"{}").hexdigest()}}
    (tmp_path/"demo-manifest.json").write_text(json.dumps(manifest))
    return tmp_path


def test_verify_inventory(bundle):
    assert demo.verify(bundle)==1


@pytest.mark.parametrize("mutation",["modified","removed","extra","symlink"])
def test_verify_rejects_mutation(bundle,mutation):
    path=bundle/"report.json"
    if mutation=="modified":
        path.write_text("changed")
    elif mutation=="removed":
        path.unlink()
    elif mutation=="extra":
        (bundle/"unexpected.txt").write_text("extra")
    else:
        (bundle/"linked.json").symlink_to(path)
    with pytest.raises(ValueError):
        demo.verify(bundle)
