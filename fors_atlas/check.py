"""Report whether the pipeline, the tools and the Python libraries the steps need are in place."""
import re
import shutil
import subprocess
import sys
import tomllib
from importlib import metadata

from .pipeline import locate

# the pipeline the steps were written and tested with, and the recipes they call
PIPELINE_VERSION = "5.8.7"
RECIPES = ("fors_bias", "fors_img_sky_flat", "fors_img_basic_science", "fors_img_wcs", "fors_calib", "fors_science")
# the letter A packed with compress: the archive delivers raw frames in this format
COMPRESSED_A = b"\x1f\x9d\x90\x41\x00"


def locked_versions(cfg):
    """The versions of each library in the lock file. It can hold several of one library, for different Python versions."""
    lock = cfg.root / "uv.lock"
    versions = {}
    if lock.exists():
        with open(lock, "rb") as fh:
            for package in tomllib.load(fh)["package"]:
                versions.setdefault(package["name"], set()).add(package["version"])
    return versions


def run(cfg):
    missing = 0

    def report(state, what, note):
        print(f"  {state:8s}{what}" + (f"  ({note})" if note else ""))

    print("Python")
    version = ".".join(str(n) for n in sys.version_info[:3])
    if sys.version_info >= (3, 12):
        report("ok", f"Python {version}", "")
    else:
        report("MISSING", f"Python {version}", "3.12 or later is needed")
        missing += 1
    locked = locked_versions(cfg)
    for requirement in metadata.requires("fors-atlas"):
        name = re.split(r"[ ;<>=!~\[]", requirement, maxsplit=1)[0]
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            report("MISSING", name, "")
            missing += 1
            continue
        if name not in locked or installed in locked[name]:
            report("ok", f"{name} {installed}", "")
        else:
            report("differs", f"{name} {installed}", f"the lock file has {', '.join(sorted(locked[name]))}")

    print("Tools")
    if not shutil.which("gzip"):
        report("MISSING", "gzip", "unpacks the raw frames")
        missing += 1
    elif subprocess.run(["gzip", "-dc"], input=COMPRESSED_A, capture_output=True).stdout == b"A":
        report("ok", "gzip reads frames packed with compress", "")
    else:
        report("MISSING", "gzip that reads the compress format (.Z)", "the archive delivers raw frames in it")
        missing += 1

    print(f"Pipeline in {cfg.pipeline}")
    found = locate(cfg.pipeline)
    if not found:
        report("MISSING", "esorex and the FORS recipes", "run install/install_fors_kit.sh, or set 'pipeline' in config.toml")
        return 1
    esorex, recipe_dir, env = found
    answer = subprocess.run([str(esorex), "--version"], capture_output=True, text=True, env=env)
    if answer.returncode:
        report("MISSING", "esorex does not start", (answer.stderr.strip().splitlines() or ["no message"])[-1][:120])
        return 1
    version = re.search(r"version\s+([\w.]+)", answer.stdout)
    report("ok", f"esorex {version.group(1)}" if version else "esorex", "")
    listed = subprocess.run([str(esorex), f"--recipe-dir={recipe_dir}", "--recipes"],
                            capture_output=True, text=True, env=env).stdout
    # one recipe per line, "name : description", the longest name without the space
    absent = [r for r in RECIPES if not re.search(rf"^\s*{r}\s*:", listed, re.M)]
    recipes = recipe_dir.name.split("-", 1)[1]
    if absent:
        report("MISSING", "recipes " + ", ".join(absent), f"in {recipe_dir}")
        missing += 1
    elif recipes.startswith(PIPELINE_VERSION):
        report("ok", f"FORS recipes {recipes}", "")
    else:
        report("differs", f"FORS recipes {recipes}", f"tested with {PIPELINE_VERSION}")
    return 1 if missing else 0
