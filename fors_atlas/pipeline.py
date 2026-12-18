"""Run recipes of the FORS pipeline through EsoRex and keep their products.

Every run is identified by a hash of the recipe, its inputs and its parameters.
The products stay in data/reduced/<recipe>/<hash>, so a master calibration shared
by many science frames is made once, and a second run of a step skips what is done.
"""
import hashlib
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from astropy.io import fits

from .db import now

HEADER_BLOCK = 2880


def read_header(path):
    """Primary header of a FITS file that may be compressed with compress (.Z)."""
    if path.suffix != ".Z":
        return fits.getheader(path, 0)
    # the header is in the first kilobytes: stop gzip once END is seen
    proc = subprocess.Popen(["gzip", "-dc", str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    data = b""
    try:
        while block := proc.stdout.read(HEADER_BLOCK):
            data += block
            if any(block[i:i + 8] == b"END     " for i in range(0, len(block), 80)):
                break
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()
    return fits.Header.fromstring(data.decode("ascii", "replace"))


def detector_setup(header):
    """What a calibration frame must share with a science frame to be usable for it."""
    return (header.get("ESO DET CHIP1 ID"), header.get("ESO DET WIN1 BINX"), header.get("ESO DET WIN1 BINY"),
            header.get("ESO DET READ CLOCK"), header.get("NAXIS1"), header.get("NAXIS2"))


@dataclass
class Job:
    recipe: str
    label: str
    inputs: list                      # (path, DO category); paths may be .fits.Z
    params: dict = field(default_factory=dict)
    threads: int = 1

    @property
    def key(self):
        # A raw file is known by its date folder and name, a product by the folder of
        # the job that made it: the key does not change when the data directory moves.
        text = json.dumps([self.recipe, sorted(("/".join(Path(p).parts[-2:]), tag) for p, tag in self.inputs),
                           sorted(self.params.items())])
        return hashlib.sha1(text.encode()).hexdigest()[:20]


def locate(prefix):
    """esorex, the folder of the FORS recipes and the environment to run them in; None if the prefix lacks them."""
    esorex = prefix / "bin" / "esorex"
    plugins = sorted(prefix.glob("lib*/esopipes-plugins/fors-*"))
    if not esorex.exists() or not plugins:
        return None
    libs = ":".join(str(p) for p in prefix.glob("lib*") if p.is_dir())
    env = dict(os.environ)
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        env[var] = libs + (":" + os.environ[var] if os.environ.get(var) else "")
    return esorex, plugins[-1], env


class Pipeline:
    def __init__(self, cfg, con, retry):
        self.cfg, self.con, self.retry = cfg, con, retry
        self.failed = {}   # job key -> error message
        self.used = set()  # output folders of the jobs of this session
        found = locate(cfg.pipeline)
        if not found:
            raise SystemExit(f"no FORS pipeline in {cfg.pipeline}: run install/install_fors_kit.sh")
        self.esorex, self.recipe_dir, self.env = found
        # the folder of the recipes is named fors-<version>
        con.execute("INSERT OR REPLACE INTO run_info(key, value) VALUES ('pipeline', ?)",
                    (self.recipe_dir.name.split("-", 1)[1],))
        con.commit()

    def outdir(self, job):
        return self.cfg.reduced / job.recipe / job.key

    def _execute(self, job):
        out = self.outdir(job)
        state = out / "job.json"
        if state.exists():
            info = json.loads(state.read_text())
            # products of a finished job may have been removed by cleanup(): then it runs again
            complete = info["status"] == "ok" and all((out / name).exists() for name in info["products"].values())
            if complete or (info["status"] != "ok" and not self.retry):
                return job, info
            shutil.rmtree(out)
        work = self.cfg.work / job.key
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        out.mkdir(parents=True, exist_ok=True)
        started = time.time()
        info = {"recipe": job.recipe, "label": job.label, "status": "failed", "message": "", "products": {}}
        try:
            lines = []
            for path, tag in job.inputs:
                path = Path(path)
                if path.suffix == ".Z":
                    plain = work / path.name[:-2]
                    with open(plain, "wb") as fh:
                        subprocess.run(["gzip", "-dc", str(path)], stdout=fh, check=True)
                    path = plain
                lines.append(f"{path} {tag}\n")
            (out / "input.sof").write_text("".join(lines))
            cmd = [str(self.esorex), f"--recipe-dir={self.recipe_dir}", f"--output-dir={out}",
                   f"--log-dir={out}", "--log-file=esorex.log", "--suppress-prefix=TRUE", job.recipe]
            cmd += [f"--{k}={v}" for k, v in sorted(job.params.items())] + [str(out / "input.sof")]
            env = dict(self.env, OMP_NUM_THREADS=str(job.threads))
            # recipes write scratch files (catalogue cache, SExtractor tables) into the current directory
            run = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=3600)
            (out / "esorex.out").write_text(run.stdout + run.stderr)
            for path in sorted(out.glob("*.fits")):
                catg = fits.getheader(path, 0).get("ESO PRO CATG")
                if catg:
                    info["products"][catg] = path.name
            if run.returncode == 0 and info["products"]:
                info["status"] = "ok"
            else:
                # the first error of the recipe says more than the summary line of esorex that follows
                errors = [ln.split("]", 1)[-1].strip() for ln in (run.stdout + run.stderr).splitlines()
                          if "[ ERROR" in ln and "esorex:" not in ln]
                info["message"] = (errors[0] if errors else f"esorex exit code {run.returncode}, no products")[:300]
        except (subprocess.SubprocessError, OSError) as exc:
            info["message"] = str(exc)[:500]
        finally:
            shutil.rmtree(work, ignore_errors=True)
        info["seconds"] = round(time.time() - started, 1)
        state.write_text(json.dumps(info, indent=1))
        return job, info

    def cleanup(self):
        """Delete the FITS products of the jobs of this session; logs and job records stay."""
        for out in self.used:
            for path in out.glob("*.fits"):
                path.unlink()
        self.used.clear()

    def run(self, jobs):
        """Run the jobs in parallel. Returns {job key: {PRO.CATG: path}} for those that succeeded."""
        unique = {job.key: job for job in jobs}
        self.used.update(self.outdir(job) for job in unique.values())
        done = {}
        with ThreadPoolExecutor(self.cfg.jobs) as pool:
            for job, info in pool.map(self._execute, unique.values()):
                message = self.cfg.below_data(info["message"])
                self.con.execute(
                    "INSERT OR REPLACE INTO job(key, recipe, label, status, message, outdir, seconds, updated) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (job.key, job.recipe, job.label, info["status"], message,
                     str(self.outdir(job).relative_to(self.cfg.data)), info.get("seconds"), now()))
                if info["status"] == "ok":
                    done[job.key] = {catg: self.outdir(job) / name for catg, name in info["products"].items()}
                else:
                    self.failed[job.key] = message
        self.con.commit()
        n_bad = len(unique) - len(done)
        if unique:
            recipe = next(iter(unique.values())).recipe
            print(f"  {recipe}: {len(done)} ok" + (f", {n_bad} failed" if n_bad else ""))
        return done
