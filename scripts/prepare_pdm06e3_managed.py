"""Stage local deployment artifacts without modifying qualified product sources."""
import argparse
import json
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import yaml
from examples.greengrass_preflight.prepare import sha256


def stage(fixture):
    for kind in ("anomaly_detection","multilabel"):
        directory=fixture.resolve()/kind
        package=directory/"package"
        manifest=json.loads((package/"manifest.json").read_text())
        archive=package/"pdm-inference.zip"
        assert sha256(archive)==manifest["archive_sha256"]
        assert sha256(package/"recipe.yaml")==manifest["recipe_sha256"]
        recipe=yaml.safe_load((package/"recipe.yaml").read_text())
        name="com.example.PdmManagedFixture"
        version="1.0.0"
        recipe.update(ComponentName=name,ComponentVersion=version,ComponentPublisher="Local qualification fixture")
        defaults=recipe["ComponentConfiguration"]["DefaultConfiguration"]
        config=json.loads((directory/"kernel-config.json").read_text())["services"]["ServiceName"]["configuration"]
        defaults.update(config)
        defaults["InferenceIntervalSeconds"]="0.25"
        manifest_recipe=recipe["Manifests"][0]
        manifest_recipe["Platform"]["os"]="linux"
        manifest_recipe["Artifacts"][0]["Uri"]=f"s3://pdm-local-fixture/{name}/{version}/pdm-inference.zip"
        # Only the fixture-specific venv location changes in lifecycle scripts.
        # Nucleus must resolve artifact and configuration placeholders itself.
        for step in ("install","run"):
            script=manifest_recipe["Lifecycle"][step]["Script"]
            script=script.replace("/home/ggc_user/.venv",str(directory/"venv"))
            assert "{artifacts:decompressedPath}" in script
            manifest_recipe["Lifecycle"][step]["Script"]=script
        assert "{configuration:/SensorSource}" in manifest_recipe["Lifecycle"]["run"]["Script"]
        assert "{configuration:/InferenceIntervalSeconds}" in manifest_recipe["Lifecycle"]["run"]["Script"]
        recipes=directory/"local-store"/"recipes"
        artifacts=directory/"local-store"/"artifacts"/name/version
        recipes.mkdir(parents=True,exist_ok=False)
        artifacts.mkdir(parents=True,exist_ok=False)
        # Use the actual local archive; do not extract it for Nucleus.
        shutil.copyfile(archive,artifacts/archive.name)
        (recipes/f"{name}-{version}.yaml").write_text(yaml.safe_dump(recipe,sort_keys=False))
        print(f"Local deployment ready: {kind} {manifest['archive_sha256']}",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--fixture",type=Path,required=True)
    stage(p.parse_args().fixture)
