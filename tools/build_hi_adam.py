"""Build Hi Adam speech assets for the VAD-enabled Saga test app. No USB writes."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

from robot_ota import asset_files

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"
sys.path.insert(0, str(FIRMWARE / "xiaozhi-esp32/scripts"))
from build_default_assets import pack_assets_simple, pack_models

OUTPUT = FIRMWARE / "build/hi-adam-assets.bin"
# ESP-SR 2.4.7 as pinned by firmware/dependencies.lock. Check the archive before extracting.
PACKAGE = "espressif/esp-sr/2.4.7/espressif__esp-sr-v2.4.7.zip"
SHA256 = "c29cc79024be00e34e5c6648a60f6c130d737dd32ffce465240211b020d9e520"


def english_model(work, cache):
    archive = cache / Path(PACKAGE).name
    source = archive
    if not archive.exists():
        print(f"Downloading {archive.name}", flush=True)
        source = work / archive.name
        with urlopen(f"https://components-file.espressif.com/components/{PACKAGE}", timeout=90) as src:
            with source.open("wb") as dest:
                shutil.copyfileobj(src, dest)
    with source.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA256:
            raise ValueError(f"Checksum mismatch for {source}")
    if source != archive:
        source.replace(archive)
    with ZipFile(archive) as package:
        for name in ("mn5q8_data", "mn5q8_index", "_MODEL_INFO_"):
            package.extract(f"model/multinet_model/mn5q8_en/{name}", work)
    models = work / "model/multinet_model"
    pack_models(models)
    return (models / "srmodels.bin").read_bytes()


def build(base_assets, threshold, output=OUTPUT):
    if not 1 <= threshold <= 99:
        raise ValueError("Threshold must be between 1 and 99")
    if base_assets.resolve() == output.resolve():
        raise ValueError("Preserve the original backup separately")
    files = asset_files(base_assets.read_bytes())
    index = json.loads(files["index.json"])
    # ESP-SR MultiNet5 requires case-sensitive phonemes for HH AY1 / AE1 D AH0 M.
    index["multinet_model"] = {
        "language": "en", "duration": 3000, "threshold": threshold / 100,
        "commands": [{"command": "hi aDcM", "text": "Hi Adam", "action": "wake"}],
    }
    files["index.json"] = json.dumps(index, indent=4).encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        files["srmodels.bin"] = english_model(work, output.parent)
        assets = work / "assets"
        assets.mkdir()
        for name, contents in files.items():
            if Path(name).name != name or name in ("", ".", ".."):
                raise ValueError("Invalid filename in assets backup")
            (assets / name).write_bytes(contents)
        image = work / "assets.bin"
        pack_assets_simple(str(assets), str(work / "include"), str(image), "assets")
        if asset_files(image.read_bytes()) != files:
            raise ValueError("Asset verification failed")
        image.replace(output)
    print(f"SHA-256  {hashlib.sha256(output.read_bytes()).hexdigest()}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threshold", type=int, default=20, help="1–99, lower is more sensitive (default 20)")
    parser.add_argument("--base-assets", type=Path, required=True, help="original StackChan assets.bin backup")
    args = parser.parse_args()
    try:
        build(args.base_assets, args.threshold)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Build failed. {error}\n")
