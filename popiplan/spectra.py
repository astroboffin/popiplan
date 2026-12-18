"""Long-slit spectra: pipeline reduction of every chip frame, products and quick-look plots.

Recipes and parameters follow the workflow ESO ships with the pipeline
(fors_spec_wkf.py): fors_bias, fors_calib on the flats and the arc of the setup,
fors_science on the standard star for the response, fors_science on the science
frame with global sky subtraction.
"""
import json

import numpy as np
from astropy.io import fits

from . import quicklook
from .db import frames_of, now, processed, set_status
from .images import Headers, bias_job
from .pipeline import Job, detector_setup
from .tree import branches, files_of, static_file

STEP = "spectra"
# what fors_science takes over from fors_calib
CALIB_PRODUCTS = ("MASTER_NORM_FLAT_", "DISP_COEFF_", "SLIT_LOCATION_", "FLAT_SED_", "CURV_COEFF_")
SCIENCE_PARAMS = {"skyglobal": "TRUE", "skylocal": "FALSE"}
# (pipeline product, product kind, file suffix, compress)
EXPORTS = (
    ("MAPPED_ALL_SCI_LSS", "spectrum_2d", "2d", True),
    ("MAPPED_SCI_LSS", "spectrum_2d_skysub", "2d_skysub", True),
    ("MAPPED_FLUX_SCI_LSS", "spectrum_2d_flux", "2d_flux", True),
    ("REDUCED_SCI_LSS", "spectrum_1d", "1d", False),
    ("REDUCED_FLUX_SCI_LSS", "spectrum_1d_flux", "1d_flux", False),
)


def calibration(headers, node, mode, setup):
    """Bias job and input list of fors_calib for a lamp node, or a text saying what is missing."""
    bias = bias_job(headers, node, setup)
    if isinstance(bias, str):
        return bias
    flats = headers.matching(files_of(node, f"SCREEN_FLAT_{mode}"), setup)
    arcs = headers.matching(files_of(node, f"LAMP_{mode}"), setup)
    linecat, grism = static_file(node, "MASTER_LINECAT"), static_file(node, "GRISM_TABLE")
    if not flats or not arcs:
        return f"no flat or no arc ({mode}) of this detector setup was downloaded"
    if linecat not in headers.paths or grism not in headers.paths:
        return "line catalogue or grism table missing"
    inputs = [(p, f"SCREEN_FLAT_{mode}") for p in flats] + [(p, f"LAMP_{mode}") for p in arcs]
    inputs += [(headers.paths[linecat], "MASTER_LINECAT"), (headers.paths[grism], "GRISM_TABLE")]
    return {"bias": bias, "inputs": inputs}


def calib_job(done, cal, label):
    """fors_calib job once the master bias of its lamp frames exists."""
    if cal["bias"].key not in done:
        return None
    return Job("fors_calib", label, cal["inputs"] + [(done[cal["bias"].key]["MASTER_BIAS"], "MASTER_BIAS")])


def taken_over(products):
    return [(path, catg) for catg, path in products.items() if catg.startswith(CALIB_PRODUCTS)]


def standard_plan(headers, tree):
    """What the response needs: the first associated standard star whose files are all here."""
    for node in branches(tree, "STD_MOS") + branches(tree, "STD_LSS"):
        mode = "LSS" if node["category"].startswith("STD_LSS") else "MOS"
        names = files_of(node, f"STANDARD_{mode}")
        lamps = branches(node, "LAMP")
        statics = {c: static_file(node, c) for c in ("GRISM_TABLE", "EXTINCT_TABLE", "STD_FLUX_TABLE",
                                                     "TELLURIC_CONTAMINATION")}
        if not names or names[0] not in headers.paths or not lamps:
            continue
        if any(statics[c] not in headers.paths for c in ("GRISM_TABLE", "EXTINCT_TABLE", "STD_FLUX_TABLE")):
            continue
        setup = detector_setup(headers(names[0]))
        bias, cal = bias_job(headers, node, setup), calibration(headers, lamps[0], mode, setup)
        if isinstance(bias, str) or isinstance(cal, str):
            continue
        inputs = [(headers.paths[names[0]], f"STANDARD_{mode}")]
        inputs += [(headers.paths[f], c) for c, f in statics.items() if f in headers.paths]
        return {"name": names[0], "bias": bias, "cal": cal, "inputs": inputs}
    return None


def place(cfg, pn, frame):
    """Folder for the products of a frame, and what their file names start with."""
    return cfg.products / pn["slug"] / "spectra", f"{pn['slug']}_{frame['dp_id'].replace(':', '_')}"


def export(cfg, con, pn, frame, products, info):
    """Copy the products the site offers into the product tree and register them."""
    folder, stem = place(cfg, pn, frame)
    folder.mkdir(parents=True, exist_ok=True)
    setup = " ".join(x for x in (frame["grism"], frame["filter"], frame["slit"]) if x)
    written = {}
    for catg, kind, suffix, compress in EXPORTS:
        if catg not in products:
            continue
        path = folder / (f"{stem}_{suffix}.fits" + (".fz" if compress else ""))
        with fits.open(products[catg]) as hdul:
            if compress:
                out = [fits.PrimaryHDU(header=hdul[0].header)]
                out += [fits.CompImageHDU(h.data.astype(np.float32), h.header, name="SCI" if i == 0 else h.name,
                                          compression_type="RICE_1", quantize_level=16.0)
                        for i, h in enumerate(hdul)]
                fits.HDUList(out).writeto(path, overwrite=True)
            else:
                hdul.writeto(path, overwrite=True)
        written[kind] = path
        con.execute(
            "INSERT OR REPLACE INTO product(pn_id, kind, label, path, instrument, setup, chip, exptime, n_frames, "
            "date_obs, prog_ids, dp_ids, meta, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pn["pn_id"], kind, frame["dp_id"], str(path.relative_to(cfg.products)), frame["instrument"], setup,
             frame["chip"], frame["exposure"], 1, frame["date_obs"], frame["prog_id"], frame["dp_id"],
             json.dumps(info), now()))
    plot = folder / f"{stem}.png"
    quicklook.plot(pn, frame, products, info, plot)
    con.execute(
        "INSERT OR REPLACE INTO product(pn_id, kind, label, path, instrument, setup, chip, exptime, n_frames, "
        "date_obs, prog_ids, dp_ids, meta, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pn["pn_id"], "spectrum_plot", frame["dp_id"], str(plot.relative_to(cfg.products)), frame["instrument"],
         setup, frame["chip"], frame["exposure"], 1, frame["date_obs"], frame["prog_id"], frame["dp_id"],
         json.dumps(info), now()))


def run(cfg, con, pipe, guard, pn_ids, retry):
    headers = Headers(cfg, con)
    frames = frames_of(cfg, con, pn_ids, "LSS")
    if not retry:
        seen = processed(con, STEP)
        frames = [f for f in frames if f["dp_id"] not in seen]
    print(f"long-slit spectra: {len(frames)} chip frames to reduce")
    if not frames:
        return

    plans = {}
    for f in frames:
        row = con.execute("SELECT tree FROM assoc WHERE dp_id=? AND error IS NULL", (f["dp_id"],)).fetchone()
        if f["dp_id"] not in headers.paths:
            set_status(con, f["dp_id"], STEP, "waiting", "science frame not downloaded")
            continue
        if not row:
            set_status(con, f["dp_id"], STEP, "waiting", "no calibration association yet")
            continue
        tree = json.loads(row["tree"])
        setup = detector_setup(headers(f["dp_id"]))
        lamps = branches(tree, "LAMP_LSS")
        bias = bias_job(headers, tree, setup)
        cal = calibration(headers, lamps[0], "LSS", setup) if lamps else "the archive associates no flats and arc"
        grism = static_file(tree, "GRISM_TABLE")
        problem = next((x for x in (bias, cal) if isinstance(x, str)), None)
        if problem or grism not in headers.paths:
            set_status(con, f["dp_id"], STEP, "skipped", problem or "grism table missing")
            continue
        plans[f["dp_id"]] = {
            "frame": f, "bias": bias, "cal": cal, "grism": headers.paths[grism], "std": standard_plan(headers, tree),
            "extinction": headers.paths.get(static_file(tree, "EXTINCT_TABLE")),
            "master_response": headers.paths.get(static_file(tree, "MASTER_SPECPHOT_TABLE")),
        }
    con.commit()

    jobs = [p["bias"] for p in plans.values()] + [p["cal"]["bias"] for p in plans.values()]
    for p in plans.values():
        if p["std"]:
            jobs += [p["std"]["bias"], p["std"]["cal"]["bias"]]
    done = pipe.run(jobs)

    for dp_id, p in plans.items():
        p["calib"] = calib_job(done, p["cal"], "flats and arc")
        if p["std"]:
            p["std"]["calib"] = calib_job(done, p["std"]["cal"], "flats and arc of the standard star")
    calibs = pipe.run([p["calib"] for p in plans.values() if p["calib"]]
                      + [p["std"]["calib"] for p in plans.values() if p["std"] and p["std"]["calib"]])

    # response curves from the standard stars
    for p in plans.values():
        std = p["std"]
        if std and std["calib"] and std["calib"].key in calibs and std["bias"].key in done:
            std["science"] = Job("fors_science", std["name"], std["inputs"] + taken_over(calibs[std["calib"].key])
                                 + [(done[std["bias"].key]["MASTER_BIAS"], "MASTER_BIAS")])
    responses = pipe.run([p["std"]["science"] for p in plans.values() if p["std"] and "science" in p["std"]])

    for dp_id, p in plans.items():
        if p["bias"].key not in done or not p["calib"] or p["calib"].key not in calibs:
            reasons = [f"{j.recipe}: {pipe.failed[j.key]}" for j in (p["bias"], p["cal"]["bias"], p["calib"])
                       if j and j.key in pipe.failed]
            set_status(con, dp_id, STEP, "failed", "; ".join(reasons) or "calibration could not be made")
            continue
        inputs = [(headers.paths[dp_id], "SCIENCE_LSS"), (done[p["bias"].key]["MASTER_BIAS"], "MASTER_BIAS"),
                  (p["grism"], "GRISM_TABLE")] + taken_over(calibs[p["calib"].key])
        std = p["std"]
        response = responses.get(std["science"].key, {}).get("SPECPHOT_TABLE") if std and "science" in std else None
        p["flux"] = None
        if p["extinction"] and response:
            inputs += [(p["extinction"], "EXTINCT_TABLE"), (response, "SPECPHOT_TABLE")]
            p["flux"] = f"standard star {std['name']}"
        elif p["extinction"] and p["master_response"]:
            inputs += [(p["extinction"], "EXTINCT_TABLE"), (p["master_response"], "MASTER_SPECPHOT_TABLE")]
            p["flux"] = "master response curve of the archive"
        p["science"] = Job("fors_science", dp_id, inputs, SCIENCE_PARAMS)
        p["wave"] = fits.getheader(calibs[p["calib"].key]["DISP_COEFF_LSS"], 0)
    science = pipe.run([p["science"] for p in plans.values() if "science" in p])

    for dp_id, p in plans.items():
        if "science" not in p:
            continue
        if p["science"].key not in science:
            set_status(con, dp_id, STEP, "failed", "fors_science: " + pipe.failed[p["science"].key])
            continue
        products = science[p["science"].key]
        pn = con.execute("SELECT * FROM pn WHERE pn_id=?", (p["frame"]["pn_id"],)).fetchone()
        folder, stem = place(cfg, pn, p["frame"])
        # the guard commits frame by frame: a long transaction would lock out a step running at the same time
        with guard.unit(dp_id, [dp_id], folder, stem + "*"):
            with fits.open(products["MAPPED_ALL_SCI_LSS"]) as hdul:
                head = hdul[0].header
                # the rectified frame is padded with zeros beyond the wavelengths the detector recorded
                covered = np.nonzero(np.any(hdul[0].data != 0, axis=0))[0]
            first, last = (covered[0], covered[-1]) if covered.size else (0, head["NAXIS1"] - 1)
            flux = p["flux"] if "MAPPED_FLUX_SCI_LSS" in products else None
            info = {
                "wave_min": round(head["CRVAL1"] + head["CD1_1"] * float(first), 1),
                "wave_max": round(head["CRVAL1"] + head["CD1_1"] * float(last), 1),
                # the pipeline gives the rms of the arc fit in nm
                "dispersion": head["CD1_1"],
                "arc_rms_angstrom": round(10 * p["wave"].get("ESO QC SLIT0 LAMRMS", np.nan), 3),
                "arc_lines": p["wave"].get("ESO QC N_LIN_AV"), "flux_calibration": flux,
                "image_quality": head.get("ESO QC IQ"),
            }
            export(cfg, con, pn, p["frame"], products, info)
            note = f"flux calibration: {flux}" if flux else "not flux-calibrated"
            set_status(con, dp_id, STEP, "ok", f"{note}; arc fit rms {info['arc_rms_angstrom']} A")
    con.commit()
