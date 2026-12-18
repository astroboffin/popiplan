"""Astrometric solution of reduced chip images against Gaia DR3.

The stars come from the Gaia archive of ESA and are moved to the epoch of the
exposure. The header WCS of FORS can be off by several arcsec, so the offset is
found first by voting over all pairs of detected and catalogued stars, and the
WCS is then fitted to the matched pairs.
"""
import csv

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from scipy.spatial import cKDTree

from .net import tap_query

FIELD_RADIUS = 5.5        # arcmin: a FORS chip corner seen from the pointing, with margin
GAIA_EPOCH = 2016.0
VOTE_RANGE, VOTE_BIN = 120.0, 3.0   # pixels
SATURATED = 50000.0       # ADU peak height above which a star is not used
SIP_MIN_STARS = 60        # below this the fit is linear: FORS distortion reaches about 0.7" in the corners
MAX_RMS = 1.0             # arcsec


def gaia_stars(cfg, pn, radius_arcmin):
    """Gaia DR3 stars around a PN, brightest first, cached in the data directory."""
    path = cfg.cache / "gaia" / f"{pn['slug']}_{radius_arcmin:.0f}.csv"
    if not path.exists():
        # the synchronous service returns at most 2000 rows; stars brighter than G = 12 saturate
        rows = tap_query(cfg.catalogues["gaia_tap"], (
            "SELECT TOP 2000 source_id, ra, dec, pmra, pmdec, phot_g_mean_mag FROM gaiadr3.gaia_source "
            f"WHERE 1=CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {pn['ra']}, {pn['dec']}, {radius_arcmin / 60.0})) "
            "AND phot_g_mean_mag BETWEEN 12 AND 20.5 ORDER BY phot_g_mean_mag"))
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=["source_id", "ra", "dec", "pmra", "pmdec", "phot_g_mean_mag"])
            writer.writeheader()
            writer.writerows(rows)
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))

    def column(name):
        return np.array([float(r[name]) if r[name] not in ("", "null") else 0.0 for r in rows])
    return column("ra"), column("dec"), column("pmra"), column("pmdec")


def at_epoch(stars, year):
    """Right ascension and declination in degrees at the given epoch."""
    ra, dec, pmra, pmdec = stars
    dt = year - GAIA_EPOCH
    return ra + pmra * dt / 3.6e6 / np.cos(np.radians(dec)), dec + pmdec * dt / 3.6e6


def detected_stars(table_path):
    """Pixel positions (0-based) of usable stars of a pipeline source list, brightest first."""
    with fits.open(table_path) as hdul:
        t = hdul[1].data
        good = (t["Classification"] != 0) & (t["Peak_height"] < SATURATED) & (t["Ellipticity"] < 0.5)
        order = np.argsort(-t["Aper_flux_3"][good])
        return (t["X_coordinate"][good][order] - 1.0).astype(float), (t["Y_coordinate"][good][order] - 1.0).astype(float)


def vote_offset(x, y, gx, gy):
    """Most common offset between catalogue and detected positions, and the number of pairs that share it."""
    dx = (gx[None, :] - x[:, None]).ravel()
    dy = (gy[None, :] - y[:, None]).ravel()
    near = (np.abs(dx) < VOTE_RANGE) & (np.abs(dy) < VOTE_RANGE)
    edges = np.arange(-VOTE_RANGE, VOTE_RANGE + VOTE_BIN, VOTE_BIN)
    hist, _, _ = np.histogram2d(dx[near], dy[near], bins=(edges, edges))
    i, j = np.unravel_index(np.argmax(hist), hist.shape)
    peak = (np.abs(dx - edges[i] - VOTE_BIN / 2) < VOTE_BIN) & (np.abs(dy - edges[j] - VOTE_BIN / 2) < VOTE_BIN)
    return float(np.median(dx[peak])), float(np.median(dy[peak])), int(hist[i, j])


def to_plane(ra, dec, ra0, dec0):
    """Gnomonic projection about (ra0, dec0): tangent-plane coordinates in degrees."""
    a, d, d0 = np.radians(np.asarray(ra) - ra0), np.radians(dec), np.radians(dec0)
    cosc = np.sin(d0) * np.sin(d) + np.cos(d0) * np.cos(d) * np.cos(a)
    xi = np.cos(d) * np.sin(a) / cosc
    eta = (np.cos(d0) * np.sin(d) - np.sin(d0) * np.cos(d) * np.cos(a)) / cosc
    return np.degrees(xi), np.degrees(eta)


def from_plane(xi, eta, ra0, dec0):
    x, y, d0 = np.radians(xi), np.radians(eta), np.radians(dec0)
    rho = np.cos(d0) - y * np.sin(d0)
    ra = ra0 + np.degrees(np.arctan2(x, rho))
    dec = np.degrees(np.arctan2((np.sin(d0) + y * np.cos(d0)) * np.cos(np.arctan2(x, rho)), rho))
    return ra, dec


def terms(a, b, degree):
    """Design matrix of the two-dimensional polynomial of the given degree."""
    return np.column_stack([a ** p * b ** (n - p) for n in range(degree + 1) for p in range(n, -1, -1)])


def evaluate(coefficients, a, b, degree):
    """The polynomial of terms() for given coefficients, without building the design matrix."""
    out = np.zeros(np.shape(a))
    k = 0
    for n in range(degree + 1):
        for p in range(n, -1, -1):
            out += coefficients[k] * a ** p * b ** (n - p)
            k += 1
    return out


class Solution:
    """Polynomial map between the pixels of one chip and the sky.

    The tangent point is the header's reference position and stays fixed. On the
    lower FORS chip it lies outside the image, which astropy's fit_wcs_from_points
    does not allow (it keeps CRPIX inside the data), hence the fit made here.
    """
    PIXEL_SCALE, PLANE_SCALE = 1000.0, 0.1   # keep the polynomial arguments of order one

    def __init__(self, ra0, dec0, shape, x, y, ra, dec, degree):
        self.ra0, self.dec0, self.degree = ra0, dec0, degree
        self.xc, self.yc = shape[1] / 2.0, shape[0] / 2.0
        xi, eta = to_plane(ra, dec, ra0, dec0)
        design = terms((x - self.xc) / self.PIXEL_SCALE, (y - self.yc) / self.PIXEL_SCALE, degree)
        self.forward = [np.linalg.lstsq(design, v, rcond=None)[0] for v in (xi, eta)]
        # The inverse is fitted to the forward map on a grid that overlaps the chip
        # edges; two more orders make it exact to well below a millipixel.
        gy, gx = np.mgrid[-0.15:1.15:40j, -0.15:1.15:40j]
        gx, gy = (gx * shape[1]).ravel(), (gy * shape[0]).ravel()
        gxi, geta = self.plane(gx, gy)
        self.inverse_degree = degree + 2 if degree > 1 else 1
        design = terms(gxi / self.PLANE_SCALE, geta / self.PLANE_SCALE, self.inverse_degree)
        self.inverse = [np.linalg.lstsq(design, v, rcond=None)[0] for v in (gx, gy)]

    def plane(self, x, y):
        a, b = (np.asarray(x) - self.xc) / self.PIXEL_SCALE, (np.asarray(y) - self.yc) / self.PIXEL_SCALE
        return evaluate(self.forward[0], a, b, self.degree), evaluate(self.forward[1], a, b, self.degree)

    def sky(self, x, y):
        return from_plane(*self.plane(x, y), self.ra0, self.dec0)

    def pixel(self, ra, dec):
        xi, eta = to_plane(ra, dec, self.ra0, self.dec0)
        a, b = xi / self.PLANE_SCALE, eta / self.PLANE_SCALE
        return (evaluate(self.inverse[0], a, b, self.inverse_degree),
                evaluate(self.inverse[1], a, b, self.inverse_degree))

    def residuals(self, x, y, ra, dec):
        """Distance in arcsec between catalogue positions and the mapped pixel positions."""
        xi, eta = to_plane(ra, dec, self.ra0, self.dec0)
        pxi, peta = self.plane(x, y)
        return np.hypot(xi - pxi, eta - peta) * 3600.0

    @property
    def scale(self):
        """Pixel scale in arcsec, from the linear terms."""
        (_, a1, a2, *_), (_, b1, b2, *_) = self.forward
        return float(np.sqrt(abs(a1 * b2 - a2 * b1))) / self.PIXEL_SCALE * 3600.0


def from_header(wcs, shape):
    """The header WCS as a Solution, for frames that cannot be tied to Gaia."""
    gy, gx = np.mgrid[0:1:6j, 0:1:6j]
    gx, gy = (gx * shape[1]).ravel(), (gy * shape[0]).ravel()
    ra, dec = wcs.all_pix2world(gx, gy, 0)
    return Solution(wcs.wcs.crval[0], wcs.wcs.crval[1], shape, gx, gy, ra, dec, 1)


def pair(px, py, x, y, tolerance):
    """Indices of detected and catalogue stars paired one to one within the tolerance (pixels)."""
    dist, idx = cKDTree(np.column_stack([px, py])).query(np.column_stack([x, y]), distance_upper_bound=tolerance)
    det = np.nonzero(np.isfinite(dist))[0]
    cat = idx[det]
    # a catalogue star claimed by two detections is ambiguous: keep the nearer
    order = np.argsort(dist[det])
    _, first = np.unique(cat[order], return_index=True)
    return det[order][first], cat[order][first]


def fit_chip(wcs0, shape, x, y, ra, dec):
    """Fit one chip to the catalogue. Returns (Solution, number of stars, rms in arcsec) or None."""
    gx, gy = wcs0.all_world2pix(ra, dec, 0)
    dx, dy, votes = vote_offset(x[:300], y[:300], gx, gy)
    if votes < 5:
        return None
    ra0, dec0 = wcs0.wcs.crval
    px, py = gx - dx, gy - dy
    solution, det, cat = None, [], []
    for tolerance in (5.0, 3.0, 2.0, 2.0):
        det, cat = pair(px, py, x, y, tolerance)
        if len(det) < 6:
            return None
        degree = 3 if len(det) >= SIP_MIN_STARS else 1
        solution = Solution(ra0, dec0, shape, x[det], y[det], ra[cat], dec[cat], degree)
        res = solution.residuals(x[det], y[det], ra[cat], dec[cat])
        keep = res < max(3 * np.median(res), 0.1)
        if keep.sum() >= 6 and not keep.all():
            det, cat = det[keep], cat[keep]
            solution = Solution(ra0, dec0, shape, x[det], y[det], ra[cat], dec[cat], degree)
        px, py = solution.pixel(ra, dec)
    res = solution.residuals(x[det], y[det], ra[cat], dec[cat])
    return solution, len(det), float(np.sqrt(np.mean(res ** 2)))


def solve(cfg, pn, chips):
    """Give each chip plan its 'solution'. Returns {dp_id: text for the status table}."""
    centre = SkyCoord(pn["ra"] * u.deg, pn["dec"] * u.deg)
    offsets = [centre.separation(SkyCoord(p["frame"]["ra"] * u.deg, p["frame"]["dec"] * u.deg)).arcmin for p in chips]
    stars = gaia_stars(cfg, pn, np.ceil(max(offsets) + FIELD_RADIUS))
    out = {}
    for p in chips:
        with fits.open(p["reduced"]) as hdul:
            wcs0, shape = WCS(hdul[1].header), hdul[1].data.shape
            year = 2000.0 + (hdul[0].header["MJD-OBS"] - 51544.5) / 365.25
        x, y = detected_stars(p["source_table"])
        ra, dec = at_epoch(stars, year)
        fit = fit_chip(wcs0, shape, x, y, ra, dec) if len(x) >= 6 and len(ra) >= 6 else None
        if fit and fit[2] <= MAX_RMS:
            p["solution"], p["astrometry"] = fit[0], "gaia"
            out[p["frame"]["dp_id"]] = f"astrometry: {fit[1]} Gaia stars, rms {fit[2]:.2f} arcsec"
        else:
            # the frame is still stacked, with the telescope's own coordinates
            p["solution"], p["astrometry"] = from_header(wcs0, shape), "header"
            out[p["frame"]["dp_id"]] = "astrometry from the header only: too few stars matched Gaia"
    return out
