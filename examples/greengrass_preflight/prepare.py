"""Build a disposable edge archive without calling AWS, CDK, GDK or deployment scripts."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from pdm.deployment.requirements import extras_for, export_requirements, model_formulation

ROOT=Path(__file__).resolve().parents[2]


def sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def copy_tree(source,dest):
    """Reject symlinks rather than copying content outside the supplied tree."""
    source=Path(source)
    if not source.is_dir() or source.is_symlink():
        raise ValueError("expected ordinary directory")
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError("symlink not allowed in edge package")
        if not path.is_dir() and not path.is_file():
            raise ValueError("special file not allowed in edge package")
    shutil.copytree(source,dest,ignore=shutil.ignore_patterns("__pycache__","*.pyc","*.pyo"))


def build(model_dir,csv_path,output,root=ROOT):
    """Create a new output directory containing a local ZIP and provenance.

    This reproduces the expected artifact layout, not a GDK publish operation.
    Use only locally trained/trusted models; no model deserialization occurs here.
    """
    root,model_dir,csv_path,output=map(lambda p:Path(p).resolve(),
                                      (root,model_dir,csv_path,output))
    if not csv_path.is_file() or not (model_dir/"metadata.json").is_file():
        raise ValueError("model metadata and CSV input required")
    formulation=model_formulation(model_dir)
    extras=extras_for("edge",formulation)
    if output.exists():
        raise FileExistsError("output must not already exist")
    if output==model_dir or model_dir in output.parents or output==root/"edge_component":
        raise ValueError("output must be separate from model and component")
    output.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="pdm-edge-stage-") as directory:
        stage=Path(directory)
        shutil.copyfile(root/"edge_component/main.py",stage/"main.py")
        copy_tree(root/"edge_component/sensor_sources",stage/"sensor_sources")
        copy_tree(root/"pdm",stage/"pdm")
        copy_tree(model_dir,stage/"model")
        (stage/"data").mkdir()
        shutil.copyfile(csv_path,stage/"data/device_sensors.csv")
        shutil.copyfile(root/".python-version",stage/"python-version.txt")
        export_requirements(extras,stage/"requirements.txt",project_dir=root)
        files=sorted(p for p in stage.rglob("*") if p.is_file())
        hashes={p.relative_to(stage).as_posix():sha256(p) for p in files}
        archive=output/"pdm-inference.zip"
        with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p,p.relative_to(stage).as_posix())
        shutil.copyfile(root/"edge_component/recipe.yaml",output/"recipe.yaml")
        manifest={"schema_version":1,"purpose":"local_preflight_not_deployment",
                  "formulation":formulation,"extras":extras,
                  "python_version":(stage/"python-version.txt").read_text().strip(),
                  "archive_sha256":sha256(archive),"recipe_sha256":sha256(output/"recipe.yaml"),
                  "files":hashes}
        (output/"manifest.json").write_text(json.dumps(manifest,indent=2,sort_keys=True))
    return manifest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model-dir",type=Path,required=True)
    p.add_argument("--csv",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    manifest=build(a.model_dir,a.csv,a.output)
    print(json.dumps({k:v for k,v in manifest.items() if k!="files"},indent=2))


if __name__=="__main__":
    main()
