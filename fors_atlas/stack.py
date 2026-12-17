"""Stack the reduced chip images of a PN: one image per filter, all on the same grid.

Each exposure is put on a north-up tangent-plane grid centred on the PN, with the
two chips brought to a common scale, a constant sky removed and the result divided
by the exposure time. Exposures of the same filter are then averaged with cosmic-ray
rejection.
"""
import json
import warnings
from collections import defaultdict

import astroscrappy
import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from scipy.ndimage import binary_erosion, map_coordinates

from .db import now

CNF_MIN = 50.0          # confidence (flat field in percent) below which a pixel is not used
EDGE_TRIM = 4           # pixels removed along the rim of the usable field
MAX_GRID = 6000         # pixels per side
SKY_BLOCK = 64          # pixels
SKY_PERCENTILE = 25.0
CR_SIGMA, CR_FRACTION = 5.0, 1.0
# single exposures: detection threshold, and contrast needed against the smoothed image.
# The contrast is higher than the default 5 because stars are undersampled in good seeing.
LACOSMIC_SIGMA, LACOSMIC_OBJLIM = 5.0, 8.0


def load_chip(plan):
    """Image and variance in electrons per second, with unusable pixels set to NaN."""
    with fits.open(plan["reduced"]) as hdul:
        head = hdul[0].header
        data = hdul[1].data.astype(np.float32)
        err = hdul[2].data.astype(np.float32)
        bad = (hdul[3].data > 0) | ~np.isfinite(data)
        # the rim of the illuminated field is partly vignetted and leaves dark lines in a stack
        bad |= ~binary_erosion(hdul[4].data >= CNF_MIN, iterations=EDGE_TRIM)
    flat = fits.getheader(plan["flat_product"], 0)
    quality = fits.getheader(plan["quality"], 0)
    data[bad] = np.nan
    factor = head["ESO DET OUT1 CONAD"] / head["EXPTIME"]
    # the error of a dead pixel can exceed the float range when squared; such pixels are masked anyway
    with np.errstate(over="ignore", invalid="ignore"):
        variance = (err * factor) ** 2
    return {
        "plan": plan, "data": data * factor, "var": variance, "exptime": float(head["EXPTIME"]),
        # the upper chip of the mosaic ("chip 1") is the reference for the common scale
        "is_reference": head.get("ESO DET CHIP1 Y", 1) == 2 or head.get("ESO DET CHIPS", 1) == 1,
        "flat_level": flat.get("ESO QC SKYFLAT FLUX MAX"), "conad": head["ESO DET OUT1 CONAD"],
        "fwhm": quality.get("ESO QC IMGQU"), "detector": head.get("ESO DET CHIP1 ID", ""),
        "collimator": head.get("ESO INS COLL NAME", ""), "binning": head.get("ESO DET WIN1 BINX", 1),
        "mjd": float(head["MJD-OBS"]),
    }


def equalise(chips):
    """Bring the chips of one exposure to the response of the reference chip.

    The sky flat of each chip is normalised on its own, which leaves the ratio of
    the two chips' sensitivities in the data. That ratio is the ratio of the flat
    levels, both chips having seen the same twilight sky.
    """
    ref = next((c for c in chips if c["is_reference"]), chips[0])
    for c in chips:
        if c is not ref and c["flat_level"] and ref["flat_level"]:
            # the data are in electrons, the flat levels in ADU
            scale = (ref["flat_level"] * ref["conad"]) / (c["flat_level"] * c["conad"])
            c["data"] *= scale
            c["var"] *= scale ** 2


def clean_single(chip):
    """Replace cosmic-ray hits in a chip image by the median of their neighbours (L.A.Cosmic).

    Used where a filter has one exposure only, so that no comparison between
    exposures can find them.
    """
    valid = np.isfinite(chip["data"])
    hits, cleaned = astroscrappy.detect_cosmics(
        np.where(valid, chip["data"], 0.0), inmask=~valid, invar=np.where(valid, chip["var"], 0.0),
        sigclip=LACOSMIC_SIGMA, objlim=LACOSMIC_OBJLIM, gain=1.0, satlevel=np.inf, cleantype="medmask")
    chip["data"] = np.where(valid, cleaned, np.nan).astype(np.float32)
    return int(hits.sum())


def sky_level(chips):
    """Sky of one exposure: a low percentile of block medians, so that a nebula covering part of the field does not raise it."""
    medians = []
    for c in chips:
        d = c["data"]
        ny, nx = (s // SKY_BLOCK * SKY_BLOCK for s in d.shape)
        blocks = d[:ny, :nx].reshape(ny // SKY_BLOCK, SKY_BLOCK, nx // SKY_BLOCK, SKY_BLOCK).swapaxes(1, 2)
        blocks = blocks.reshape(-1, SKY_BLOCK * SKY_BLOCK)
        filled = np.isfinite(blocks).mean(axis=1) > 0.8
        if filled.any():
            medians.append(np.nanmedian(blocks[filled], axis=1))
    if not medians:
        return 0.0
    return float(np.percentile(np.concatenate(medians), SKY_PERCENTILE))


def make_grid(pn, chips):
    """North-up TAN grid centred on the PN that holds all chips. Returns (WCS, shape)."""
    scale = float(np.median([c["plan"]["solution"].scale for c in chips])) / 3600.0
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [pn["ra"], pn["dec"]]
    wcs.wcs.cdelt = [-scale, scale]
    wcs.wcs.crpix = [1.0, 1.0]
    xs, ys = [], []
    for c in chips:
        valid = np.isfinite(c["data"])
        rows, cols = np.nonzero(valid.any(axis=1))[0], np.nonzero(valid.any(axis=0))[0]
        if len(rows) == 0:
            continue
        ex, ey = np.meshgrid(np.linspace(cols[0], cols[-1], 8), np.linspace(rows[0], rows[-1], 8))
        gx, gy = wcs.all_world2pix(*c["plan"]["solution"].sky(ex.ravel(), ey.ravel()), 0)
        xs.append(gx)
        ys.append(gy)
    xs, ys = np.concatenate(xs), np.concatenate(ys)
    # keep the PN inside when exposures far from it would make the grid too large
    x0, x1 = max(xs.min(), -MAX_GRID / 2), min(xs.max(), MAX_GRID / 2)
    y0, y1 = max(ys.min(), -MAX_GRID / 2), min(ys.max(), MAX_GRID / 2)
    wcs.wcs.crpix = [1.0 - np.floor(x0), 1.0 - np.floor(y0)]
    return wcs, (int(np.ceil(y1 - y0)) + 1, int(np.ceil(x1 - x0)) + 1)


def resample(chip, sky, wcs, shape):
    """The chip's sky-subtracted image and its variance on the grid (bilinear), NaN outside the chip."""
    solution = chip["plan"]["solution"]
    ny, nx = chip["data"].shape
    # only the part of the grid that the chip covers is computed
    ex, ey = np.meshgrid(np.linspace(0, nx - 1, 8), np.linspace(0, ny - 1, 8))
    gx, gy = wcs.all_world2pix(*solution.sky(ex.ravel(), ey.ravel()), 0)
    x0, x1 = max(int(np.floor(gx.min())) - 2, 0), min(int(np.ceil(gx.max())) + 3, shape[1])
    y0, y1 = max(int(np.floor(gy.min())) - 2, 0), min(int(np.ceil(gy.max())) + 3, shape[0])
    data = np.full(shape, np.nan, np.float32)
    var = np.full(shape, np.nan, np.float32)
    if x1 <= x0 or y1 <= y0:
        return data, var
    yy, xx = np.mgrid[y0:y1, x0:x1]
    ra, dec = wcs.all_pix2world(xx.ravel(), yy.ravel(), 0)
    px, py = solution.pixel(ra, dec)
    coords = np.array([py.reshape(yy.shape), px.reshape(yy.shape)])
    data[y0:y1, x0:x1] = map_coordinates(chip["data"] - sky, coords, order=1, mode="constant", cval=np.nan,
                                         prefilter=False)
    var[y0:y1, x0:x1] = map_coordinates(chip["var"], coords, order=1, mode="constant", cval=np.nan, prefilter=False)
    return data, var


def combine(planes, variances, exptimes):
    """Exposure-time weighted mean with cosmic-ray rejection. Returns (image, exposure map)."""
    data, var = np.array(planes), np.array(variances)
    weight = np.array(exptimes, dtype=np.float32)[:, None, None] * np.isfinite(data)
    if len(planes) > 1:
        # Two exposures have no median to speak of: the lower value is the reference,
        # and the tolerance of 100 % keeps star cores when the seeing changed.
        with warnings.catch_warnings():
            # pixels that no exposure covers are NaN in all planes, which numpy reports
            warnings.simplefilter("ignore", RuntimeWarning)
            ref = np.nanmedian(data, axis=0) if len(planes) > 2 else np.nanmin(data, axis=0)
        with np.errstate(invalid="ignore"):
            hit = data - ref > CR_SIGMA * np.sqrt(var) + CR_FRACTION * np.abs(ref)
        weight[hit] = 0.0
    total = weight.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        image = np.nansum(np.where(weight > 0, data, 0.0) * weight, axis=0) / total
    image[total == 0] = np.nan
    return image.astype(np.float32), total.astype(np.float32)


def write_stack(path, image, expmap, wcs, cards):
    header = wcs.to_header()
    for key, value, comment in cards:
        header[key] = (value, comment)
    # Rice compression with the noise sampled 16 times per sigma; the exposure map is lossless
    hdus = [fits.PrimaryHDU(),
            fits.CompImageHDU(image, header, name="SCI", compression_type="RICE_1", quantize_level=16.0),
            fits.CompImageHDU(expmap, wcs.to_header(), name="EXPTIME", compression_type="GZIP_1",
                              quantize_level=0.0)]
    hdus[0].header["ORIGIN"] = "fors-atlas"
    for key, value, comment in cards[:8]:
        hdus[0].header[key] = (value, comment)
    path.parent.mkdir(parents=True, exist_ok=True)
    fits.HDUList(hdus).writeto(path, overwrite=True)


def run(cfg, con, pn, plans):
    """Write the stacks of one PN and register them. Returns a list of {label, filter, image, wcs, ...}."""
    if not plans:
        return []
    chips = [load_chip(p) for p in plans]
    wcs, shape = make_grid(pn, chips)
    exposures = defaultdict(list)
    for c in chips:
        exposures[c["plan"]["frame"]["date_obs"][:19]].append(c)
    groups = defaultdict(list)
    for date, members in sorted(exposures.items()):
        f, ref = members[0]["plan"]["frame"], next((c for c in members if c["is_reference"]), members[0])
        key = (f["instrument"], f["filter"], ref["detector"], ref["collimator"], ref["binning"])
        groups[key].append({"date": date, "chips": members})
    for members in groups.values():
        for m in members:
            m["cr_cleaned"] = sum(clean_single(c) for c in m["chips"]) if len(members) == 1 else None
            equalise(m["chips"])
            m["sky"] = sky_level(m["chips"])
            m["plane"] = np.full(shape, np.nan, np.float32)
            m["var"] = np.full(shape, np.nan, np.float32)
            for c in m["chips"]:
                data, var = resample(c, m["sky"], wcs, shape)
                filled = np.isfinite(data)
                m["plane"][filled], m["var"][filled] = data[filled], var[filled]

    # a filter observed with two detectors or collimators gives two stacks: their fluxes are not on one scale
    per_filter = defaultdict(int)
    for key in groups:
        per_filter[key[:2]] += 1
    stacks = []
    for key, members in sorted(groups.items()):
        instrument, filt, detector, collimator, binning = key
        label = f"{instrument}_{filt.replace('/', '-')}"
        if per_filter[key[:2]] > 1:
            label += "_" + "".join(ch for ch in f"{detector}{collimator[-2:]}{binning}" if ch.isalnum())
        image, expmap = combine([m["plane"] for m in members], [m["var"] for m in members],
                                [m["chips"][0]["exptime"] for m in members])
        all_chips = [c for m in members for c in m["chips"]]
        frames = [c["plan"]["frame"] for c in all_chips]
        fwhm = [c["fwhm"] for c in all_chips if c["fwhm"]]
        header_only = sum(c["plan"]["astrometry"] == "header" for c in all_chips)
        total = float(sum(m["chips"][0]["exptime"] for m in members))
        cards = [
            ("OBJECT", pn["name"], "planetary nebula"),
            ("INSTRUME", instrument, ""),
            ("FILTER", filt, ""),
            ("BUNIT", "electron/s", "sky-subtracted count rate per pixel"),
            ("EXPTIME", total, "[s] sum of the exposure times"),
            ("NCOMBINE", len(members), "number of exposures"),
            ("DATE-OBS", members[0]["date"], "start of the first exposure"),
            ("MJD-OBS", min(c["mjd"] for c in all_chips), "start of the first exposure"),
            ("MJD-END", max(c["mjd"] for c in all_chips), "start of the last exposure"),
            ("DETECTOR", detector, "reference chip"),
            ("FWHM", round(float(np.median(fwhm)), 2) if fwhm else None, "[arcsec] median image quality (pipeline)"),
            ("ASTRHDR", header_only, "chip images placed with the header WCS only"),
            ("CRCLEAN", "exposures compared" if len(members) > 1 else "L.A.Cosmic, single exposure",
             "cosmic-ray rejection"),
            ("PROGID", ",".join(sorted({f["prog_id"] for f in frames}))[:68], "ESO programmes"),
        ]
        cards += [(f"SKY{i}", round(m["sky"], 4), f"[e-/s] sky removed from {m['date']}")
                  for i, m in enumerate(members[:99], 1)]
        cards += [(f"PROV{i}", f["dp_id"], "raw frame") for i, f in enumerate(frames[:999], 1)]
        path = cfg.products / pn["slug"] / f"{pn['slug']}_{label}.fits.fz"
        write_stack(path, image, expmap, wcs, cards)
        meta = {"fwhm": round(float(np.median(fwhm)), 2) if fwhm else None, "astrometry_header_only": header_only, "n_chip_images": len(all_chips),
                "pixel_scale": round(abs(wcs.wcs.cdelt[0]) * 3600, 4), "shape": list(shape),
                "detector": detector, "collimator": collimator, "binning": binning}
        con.execute(
            "INSERT OR REPLACE INTO product(pn_id, kind, label, path, instrument, setup, chip, exptime, n_frames, "
            "date_obs, prog_ids, dp_ids, meta, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pn["pn_id"], "image", label, str(path.relative_to(cfg.products)), instrument, filt, detector, total,
             len(members), members[0]["date"], ",".join(sorted({f["prog_id"] for f in frames})),
             ",".join(f["dp_id"] for f in frames),
             json.dumps(meta), now()))
        stacks.append({"label": label, "filter": filt, "instrument": instrument, "image": image, "wcs": wcs,
                       "exptime": total, "path": path})
    return stacks
