"""Imaging: pipeline reduction of every chip image, then astrometry, stacks and colour images.

Pipeline recipes do the detector work: fors_bias, fors_img_sky_flat and
fors_img_basic_science (bias, flat field, trimming), and fors_img_wcs for the source
list and the image quality. The astrometric fit, the stacking and the colour
images are done here (modules astrometry, stack and colour): fors_img_wcs fetches
Gaia from the CDS, which may be out of reach, and it subtracts a background mesh
of 16 arcsec that would remove the nebulae.
"""
import json
from collections import defaultdict

from . import astrometry, colour, stack
from .db import frames_of, processed, set_status
from .pipeline import Job, detector_setup, read_header
from .tree import branches, files_of

STEP = "images"


class Headers:
    """Primary headers of downloaded files, read once."""

    def __init__(self, cfg, con):
        self.paths = {r["file_id"]: cfg.data / r["path"]
                      for r in con.execute("SELECT file_id, path FROM file WHERE status='ok'")}
        self.cache = {}

    def __call__(self, file_id):
        if file_id not in self.cache:
            self.cache[file_id] = read_header(self.paths[file_id])
        return self.cache[file_id]

    def matching(self, names, setup):
        """Paths of the files that are here and share the detector setup."""
        return [self.paths[n] for n in names if n in self.paths and detector_setup(self(n)) == setup]


def bias_job(headers, node, setup):
    """Job for the master bias of a tree node, or a text saying why there is none."""
    nodes = branches(node, "BIAS")
    if not nodes:
        return "no bias frames associated"
    files = headers.matching(files_of(nodes[0], "BIAS"), setup)
    if not files:
        return "no bias frame of this detector setup was downloaded"
    return Job("fors_bias", "master bias", [(p, "BIAS") for p in files])


def run(cfg, con, pipe, guard, pn_ids, retry):
    headers = Headers(cfg, con)
    frames = frames_of(cfg, con, pn_ids, "IMG")
    if not retry:
        # A stack needs all frames of its PN, so a PN is redone as a whole or not at all.
        seen = processed(con, STEP)
        unfinished = {f["pn_id"] for f in frames if f["dp_id"] not in seen}
        frames = [f for f in frames if f["pn_id"] in unfinished]
    print(f"imaging: {len(frames)} chip images of {len({f['pn_id'] for f in frames})} PNe to reduce")
    if not frames:
        return

    # what each frame needs
    plans = {}
    for f in frames:
        row = con.execute("SELECT tree FROM assoc WHERE dp_id=? AND error IS NULL", (f["dp_id"],)).fetchone()
        if f["dp_id"] not in headers.paths:
            set_status(con, f["dp_id"], STEP, "waiting", "science frame not downloaded")
        elif not row:
            set_status(con, f["dp_id"], STEP, "waiting", "no calibration association yet")
        else:
            tree = json.loads(row["tree"])
            setup = detector_setup(headers(f["dp_id"]))
            flats = branches(tree, "FLAT_SKY")
            bias = bias_job(headers, tree, setup)
            if not flats:
                set_status(con, f["dp_id"], STEP, "skipped", "the archive associates no sky flat")
            elif isinstance(bias, str):
                set_status(con, f["dp_id"], STEP, "skipped", bias)
            else:
                flat_files = headers.matching(files_of(flats[0], "SKY_FLAT_IMG"), setup)
                flat_bias = bias_job(headers, flats[0], setup)
                if not flat_files or isinstance(flat_bias, str):
                    set_status(con, f["dp_id"], STEP, "skipped", "sky flats or their bias frames are missing")
                else:
                    plans[f["dp_id"]] = {"frame": f, "bias": bias, "flat_bias": flat_bias, "flat_files": flat_files}
    con.commit()

    # master calibrations, each made once
    done = pipe.run([p[k] for p in plans.values() for k in ("bias", "flat_bias")])
    for p in plans.values():
        if p["flat_bias"].key in done:
            p["flat"] = Job("fors_img_sky_flat", "master sky flat",
                            [(path, "SKY_FLAT_IMG") for path in p["flat_files"]]
                            + [(done[p["flat_bias"].key]["MASTER_BIAS"], "MASTER_BIAS")])
    flats = pipe.run([p["flat"] for p in plans.values() if "flat" in p])

    # science frames
    for dp_id, p in plans.items():
        if p["bias"].key in done and "flat" in p and p["flat"].key in flats:
            p["flat_product"] = flats[p["flat"].key]["MASTER_SKY_FLAT_IMG"]
            p["basic"] = Job("fors_img_basic_science", dp_id, [
                (headers.paths[dp_id], "SCIENCE_IMG"),
                (done[p["bias"].key]["MASTER_BIAS"], "MASTER_BIAS"),
                (p["flat_product"], "MASTER_SKY_FLAT_IMG")])
        else:
            reasons = [f"{p[k].recipe}: {pipe.failed[p[k].key]}" for k in ("bias", "flat_bias", "flat")
                       if k in p and p[k].key in pipe.failed]
            set_status(con, dp_id, STEP, "failed", "; ".join(reasons))
    basic = pipe.run([p["basic"] for p in plans.values() if "basic" in p])
    for dp_id, p in plans.items():
        if "basic" in p and p["basic"].key in basic:
            p["reduced"] = basic[p["basic"].key]["SCIENCE_REDUCED_IMG"]
            # without a catalogue the recipe only extracts the sources and measures the image quality
            p["sources"] = Job("fors_img_wcs", dp_id, [(p["reduced"], "SCIENCE_REDUCED_IMG")],
                               {"cdssearch_astrom": "none"})
        elif "basic" in p:
            set_status(con, dp_id, STEP, "failed", "fors_img_basic_science: " + pipe.failed[p["basic"].key])
    sources = pipe.run([p["sources"] for p in plans.values() if "sources" in p])

    # astrometry, stacks and colour images, one PN at a time
    by_pn = defaultdict(list)
    for dp_id, p in plans.items():
        if "sources" in p and p["sources"].key in sources:
            p["source_table"] = sources[p["sources"].key]["SOURCES_SCI_IMG_WCS"]
            p["quality"] = sources[p["sources"].key]["SCIENCE_REDUCED_IMG_WCS"]
            by_pn[p["frame"]["pn_id"]].append(p)
        elif "sources" in p:
            set_status(con, dp_id, STEP, "failed", "fors_img_wcs: " + pipe.failed[p["sources"].key])
    con.commit()
    for pn_id, chips in by_pn.items():
        pn = con.execute("SELECT * FROM pn WHERE pn_id=?", (pn_id,)).fetchone()
        print(f"  {pn['name']}: {len(chips)} chip images")
        # the image products of a PN lie directly in its folder, the spectra in a folder below it
        with guard.unit(pn["name"], [p["frame"]["dp_id"] for p in chips], cfg.products / pn["slug"], pn["slug"] + "_*"):
            solved = astrometry.solve(cfg, pn, chips)
            for p in chips:
                if p["frame"]["dp_id"] in solved:
                    set_status(con, p["frame"]["dp_id"], STEP, "ok", solved[p["frame"]["dp_id"]])
                else:
                    set_status(con, p["frame"]["dp_id"], STEP, "failed", "no astrometric solution")
            stacks = stack.run(cfg, con, pn, [p for p in chips if p["frame"]["dp_id"] in solved])
            colour.run(cfg, con, pn, stacks)
