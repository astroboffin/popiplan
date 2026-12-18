"""Quick-look plot of a reduced long-slit frame: the 2D spectrum and one extracted spectrum."""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits

# One series on a white surface; text and grid stay in neutral inks.
SERIES, TEXT, TEXT_SECONDARY, GRID = "#257de0", "#191919", "#666666", "#e6e6e6"
NEAR_TARGET = 5.0   # arcsec: an extracted object this close to the PN position is taken as its central star
# emission lines in air, strongest first: a label is dropped when it would collide with one placed before
LINES = [
    (5006.8, "[O III]"), (6562.8, "Hα"), (4861.3, "Hβ"), (6583.5, "[N II]"), (4685.7, "He II"),
    (3727.4, "[O II]"), (4958.9, "[O III]"), (5875.6, "He I"), (4340.5, "Hγ"), (3868.8, "[Ne III]"),
    (6548.1, "[N II]"), (6716.4, "[S II]"), (6730.8, "[S II]"), (4363.2, "[O III]"), (7135.8, "[Ar III]"),
    (9068.6, "[S III]"), (9531.1, "[S III]"), (4101.7, "Hδ"), (6300.3, "[O I]"), (7065.2, "He I"),
]


def extracted_object(pn, products, flux):
    """(spectrum, text describing it, row on the 2D image) of the extraction nearest to the PN, else the brightest."""
    name = "REDUCED_FLUX_SCI_LSS" if flux else "REDUCED_SCI_LSS"
    if name not in products or "OBJECT_TABLE_SCI_LSS" not in products:
        return None
    spectra = np.atleast_2d(fits.getdata(products[name]))
    table = fits.getdata(products["OBJECT_TABLE_SCI_LSS"], 1)
    found = []
    target = SkyCoord((pn["gaia_ra"] or pn["ra"]) * u.deg, (pn["gaia_dec"] or pn["dec"]) * u.deg)
    for i in range(1, 100):
        if f"object_{i}" not in table.names:
            break
        row, position = int(table[f"row_{i}"][0]), float(table[f"object_{i}"][0])
        if row < 0 or row >= len(spectra) or position <= 0:
            continue
        ra, dec = float(table[f"ra_{i}"][0]), float(table[f"dec_{i}"][0])
        # the recipe converts with the WCS of the raw frame, and some raw frames carry pixel axes instead of
        # the sky: then these columns hold pixel numbers
        on_sky = 0 <= ra <= 360 and -90 <= dec <= 90
        sep = target.separation(SkyCoord(ra * u.deg, dec * u.deg)).arcsec if on_sky else None
        found.append((sep, float(np.nanmedian(spectra[row])), spectra[row], position))
    if not found:
        return None
    located = [o for o in found if o[0] is not None]
    if located:
        nearest = min(located, key=lambda o: o[0])
        if nearest[0] <= NEAR_TARGET:
            return nearest[2], f"extracted object {nearest[0]:.1f}″ from the catalogue position", nearest[3]
    brightest = max(found, key=lambda o: o[1])
    if brightest[0] is None:
        return brightest[2], "brightest extracted object; the frame gives no position on the sky for it", brightest[3]
    return brightest[2], f"brightest extracted object, {brightest[0]:.0f}″ from the catalogue position", brightest[3]


def plot(pn, frame, products, info, path):
    with fits.open(products["MAPPED_ALL_SCI_LSS"]) as hdul:
        image, head = hdul[0].data, hdul[0].header
    wave = head["CRVAL1"] + head["CD1_1"] * (np.arange(image.shape[1]) + 1 - head["CRPIX1"])
    # pixel scale along the slit: unbinned scale times the binning
    arcsec = head.get("ESO INS PIXSCALE", 0.126) * head.get("ESO DET WIN1 BINY", 2)
    flux = info["flux_calibration"] is not None
    chosen = extracted_object(pn, products, flux)

    fig, (top, bottom) = plt.subplots(2, 1, figsize=(10, 6.4), dpi=110, sharex=True,
                                      gridspec_kw={"height_ratios": [1, 1.25], "hspace": 0.17})
    fig.patch.set_facecolor("white")
    finite = image[np.isfinite(image)]
    low, high = np.percentile(finite, [20, 99.6]) if finite.size else (0, 1)
    top.imshow(image, origin="lower", aspect="auto", cmap="gray_r", vmin=low, vmax=high,
               extent=[wave[0], wave[-1], 0, image.shape[0] * arcsec], interpolation="nearest")
    top.set_ylabel("Along the slit (arcsec)", color=TEXT)
    setup = " · ".join(x for x in (frame["grism"], frame["filter"], frame["slit"]) if x)
    top.set_title(f"{pn['name']} — {frame['instrument']} {setup}, {frame['date_obs'][:19]} UT, "
                  f"{frame['exposure']:.0f} s, chip {frame['chip']}", color=TEXT, fontsize=10, loc="left")

    if chosen:
        spectrum, text, position = chosen
        top.plot([wave[0], wave[0] + 0.012 * (wave[-1] - wave[0])], [position * arcsec] * 2, color=SERIES, lw=2)
    else:
        with fits.open(products["MAPPED_SCI_LSS"]) as hdul:
            spectrum = np.nanmean(hdul[0].data, axis=0)
        text = "no object extracted: mean of the sky-subtracted slit"
    bottom.plot(wave, spectrum, color=SERIES, lw=1.0)
    # the rectified frame is padded with zeros beyond the wavelengths the detector recorded
    covered = np.nonzero(np.isfinite(spectrum) & (spectrum != 0))[0]
    if covered.size:
        lo, hi = np.percentile(spectrum[covered], [1, 99.8])
        bottom.set_ylim(min(lo, 0) - 0.05 * (hi - lo), hi + 0.45 * (hi - lo))
        bottom.set_xlim(wave[covered[0]], wave[covered[-1]])
    # the pipeline's flux unit (header BUNIT) is 1e-16 erg cm-2 s-1 A-1
    unit = "Flux (10⁻¹⁶ erg cm⁻² s⁻¹ Å⁻¹)" if flux else "Count rate (ADU/s per pixel)"
    bottom.set_ylabel(unit, color=TEXT)
    bottom.set_xlabel("Wavelength (Å)", color=TEXT)
    bottom.set_title(text[0].upper() + text[1:], loc="left", color=TEXT_SECONDARY, fontsize=9)

    placed = []
    x0, x1 = bottom.get_xlim()
    gap = 0.035 * (x1 - x0)
    ymax = bottom.get_ylim()[1]
    for line, label in LINES:
        if x0 + gap / 2 < line < x1 - gap / 2 and all(abs(line - other) > gap for other in placed):
            placed.append(line)
            bottom.axvline(line, color=TEXT_SECONDARY, lw=1.0, ls=(0, (6, 4)), alpha=0.5, zorder=0)
            bottom.text(line, ymax, f"{label} {line:.0f}", rotation=90, ha="right", va="top", color=TEXT_SECONDARY,
                        fontsize=8)
    for ax in (top, bottom):
        ax.tick_params(colors=TEXT_SECONDARY, labelsize=9)
        for side in ax.spines.values():
            side.set_color(GRID)
    bottom.grid(True, color=GRID, lw=1.0)
    bottom.set_axisbelow(True)
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
