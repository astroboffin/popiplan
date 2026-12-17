"""Colour composites and grey previews from the stacked images of a PN.

All stacks of a PN share one grid centred on it, so a cut-out is a slice of the
arrays. With H-alpha and [O III] the composite has H-alpha in red and [O III] in
green and blue; otherwise the filters are assigned by wavelength.
"""
import json

import numpy as np
from PIL import Image
from scipy.ndimage import grey_dilation, label

from .db import now

# central wavelengths in nm, to order the filters; the names are those of the archive
WAVELENGTH = {
    "u_HIGH": 361, "U_BESS": 366, "U_SPECIAL": 362, "OII": 372, "B_BESS": 429, "b_HIGH": 440, "HeII": 469,
    "g_HIGH": 470, "OIII": 501, "FILT_500_5": 500, "V_BESS": 554, "v_HIGH": 557, "R_BESS": 657, "R_SPECIAL": 655,
    "H_Alpha": 656, "SII": 672, "I_BESS": 768, "z_GUNN": 910, "z_SPECIAL": 916, "SIII": 953,
}
DEFAULT_DIAMETER = 60.0                  # arcsec, when no catalogue gives a size
CUTOUT_FACTOR, CUTOUT_MIN, CUTOUT_MAX = 3.0, 60.0, 420.0   # cut-out side in diameters and arcsec
THUMB, SHOW_MIN, SHOW_MAX, FIELD_MAX = 240, 600, 1200, 1500   # pixels
HOLE_FILL, HOLE_MAX = 9, 400             # pixels: neighbourhood searched, largest hole filled


def diameter(pn):
    """Largest catalogued diameter of the PN in arcsec."""
    sizes = [pn["mash_maj_arcsec"], 2 * pn["hash_radius_arcsec"] if pn["hash_radius_arcsec"] else None,
             60 * pn["simbad_maj_arcmin"] if pn["simbad_maj_arcmin"] else None]
    sizes = [s for s in sizes if s]
    return max(sizes) if sizes else DEFAULT_DIAMETER


def wavelength(filter_name):
    return WAVELENGTH.get(filter_name.split("/")[0])


def crop(image, wcs, half):
    """Square of 2*half+1 pixels centred on the PN, padded with NaN outside the image."""
    cx, cy = int(round(wcs.wcs.crpix[0] - 1)), int(round(wcs.wcs.crpix[1] - 1))
    out = np.full((2 * half + 1, 2 * half + 1), np.nan, np.float32)
    y0, y1, x0, x1 = cy - half, cy + half + 1, cx - half, cx + half + 1
    sy0, sx0 = max(y0, 0), max(x0, 0)
    sy1, sx1 = min(y1, image.shape[0]), min(x1, image.shape[1])
    if sy1 > sy0 and sx1 > sx0:
        out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = image[sy0:sy1, sx0:sx1]
    return out


def stretch(image, nebula):
    """Map an image to 0..1: asinh, black just below the background, white at the bright end of the nebula region."""
    finite = np.isfinite(image)
    if finite.sum() < 100:
        return np.zeros(image.shape, np.float32)
    outside = image[finite & ~nebula] if (finite & ~nebula).sum() > 100 else image[finite]
    background = np.median(outside)
    sigma = 1.4826 * np.median(np.abs(outside - background)) or 1e-6
    inside = image[finite & nebula] if (finite & nebula).sum() > 100 else image[finite]
    white = max(np.percentile(inside, 99.5) - background, 10 * sigma)
    soft = max(white / (3 * sigma), 1.0)   # linear up to about 3 sigma, logarithmic above
    out = np.clip(np.arcsinh(soft * (image - background + sigma) / white) / np.arcsinh(soft), 0, 1)
    # Saturated star cores have no data. A hole takes the brightest value around it:
    # white inside a star, dark in the gap between the chips.
    out = np.where(finite, out, 0.0).astype(np.float32)
    regions, count = label(~finite)
    if count:
        small = np.isin(regions, np.nonzero(np.bincount(regions.ravel()) <= HOLE_MAX)[0]) & ~finite
        out[small] = grey_dilation(out, size=HOLE_FILL)[small]
    return out


def channels(stacks):
    """Stacks for red, green and blue."""
    best = {}
    for s in stacks:
        if wavelength(s["filter"]) and (s["filter"] not in best or s["exptime"] > best[s["filter"]]["exptime"]):
            best[s["filter"]] = s
    if "H_Alpha" in best and "OIII" in best:
        return best["H_Alpha"], best["OIII"], best["OIII"]
    ordered = sorted(best.values(), key=lambda s: wavelength(s["filter"]))
    if not ordered:
        return None
    if len(ordered) <= 2:
        return ordered[-1], ordered[0], ordered[0]
    mean = (wavelength(ordered[0]["filter"]) + wavelength(ordered[-1]["filter"])) / 2
    middle = min(ordered[1:-1], key=lambda s: abs(wavelength(s["filter"]) - mean))
    return ordered[-1], middle, ordered[0]


def save(array, path, side):
    """Write a 0..1 array (grey or RGB, row 0 at the south) as a JPEG of the given side, north up."""
    pixels = (np.flipud(array) * 255).astype(np.uint8)
    image = Image.fromarray(pixels)
    if image.size[0] != side:
        image = image.resize((side, side), Image.LANCZOS if image.size[0] > side else Image.NEAREST)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=90)


def display_side(pixels):
    """Side in pixels at which a cut-out is saved: small ones are enlarged by a whole factor."""
    if pixels >= SHOW_MIN:
        return min(pixels, SHOW_MAX)
    return pixels * int(np.ceil(SHOW_MIN / pixels))


def register(cfg, con, pn, kind, label, path, meta):
    con.execute(
        "INSERT OR REPLACE INTO product(pn_id, kind, label, path, meta, updated) VALUES (?,?,?,?,?,?)",
        (pn["pn_id"], kind, label, str(path.relative_to(cfg.products)), json.dumps(meta), now()))


def run(cfg, con, pn, stacks):
    if not stacks:
        return
    wcs = stacks[0]["wcs"]
    scale = abs(wcs.wcs.cdelt[0]) * 3600.0
    size = float(np.clip(CUTOUT_FACTOR * diameter(pn), CUTOUT_MIN, CUTOUT_MAX))
    half = int(round(size / scale / 2))
    yy, xx = np.mgrid[-half:half + 1, -half:half + 1]
    nebula = np.hypot(xx, yy) * scale < 0.6 * diameter(pn)
    folder = cfg.products / pn["slug"]
    meta = {"size_arcsec": round((2 * half + 1) * scale, 1)}
    side = display_side(2 * half + 1)

    stretched = {}
    for s in stacks:
        stretched[s["label"]] = stretch(crop(s["image"], wcs, half), nebula)
        path = folder / f"{pn['slug']}_{s['label']}.jpg"
        save(stretched[s["label"]], path, side)
        register(cfg, con, pn, "preview", s["label"], path, meta)

    rgb = channels(stacks)
    if not rgb:
        return
    cut = np.dstack([stretched[s["label"]] for s in rgb])
    meta = dict(meta, red=rgb[0]["filter"], green=rgb[1]["filter"], blue=rgb[2]["filter"])
    for kind, pixels in (("colour", side), ("thumb", THUMB)):
        path = folder / f"{pn['slug']}_{kind}.jpg"
        save(cut, path, pixels)
        register(cfg, con, pn, kind, "", path, meta)

    # the whole field, with the stretch set on the nebula as in the cut-out
    ny, nx = rgb[0]["image"].shape
    fy, fx = np.mgrid[0:ny, 0:nx]
    on_nebula = np.hypot(fx - (wcs.wcs.crpix[0] - 1), fy - (wcs.wcs.crpix[1] - 1)) * scale < 0.6 * diameter(pn)
    field = np.dstack([stretch(s["image"], on_nebula) for s in rgb])
    shrink = min(1.0, FIELD_MAX / max(ny, nx))
    image = Image.fromarray((np.flipud(field) * 255).astype(np.uint8))
    image = image.resize((max(int(nx * shrink), 1), max(int(ny * shrink), 1)), Image.LANCZOS)
    path = folder / f"{pn['slug']}_field.jpg"
    image.save(path, quality=88)
    register(cfg, con, pn, "field", "", path,
             dict(meta, size_arcsec=[round(nx * scale, 1), round(ny * scale, 1)]))
