"""Static web site: an index of the nebulae and one page each, generated from the database."""
import json
import os
import shutil
import urllib.parse
from collections import defaultdict
from importlib import resources

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from jinja2 import Environment, PackageLoader, select_autoescape

from .colour import diameter
from .match import norm_ident

ARC_POOR = 1.5   # an arc fit with an rms above this many pixels is marked on the page
MASH_STATUS = {"T": "true PN (MASH)", "L": "likely PN (MASH)", "P": "possible PN (MASH)"}
SPECTRUM_FILES = (("spectrum_2d", "2D"), ("spectrum_2d_skysub", "2D sky-subtracted"),
                  ("spectrum_2d_flux", "2D flux-calibrated"), ("spectrum_1d", "1D"),
                  ("spectrum_1d_flux", "1D flux-calibrated"))
# The CDS and the mirror it names: a nebula page links to both, because either can be down.
SIMBAD_SITES = (("CDS", "https://simbad.cds.unistra.fr"), ("Harvard", "https://simbad.cfa.harvard.edu"))


def products_of(con, pn_id):
    out = defaultdict(list)
    for r in con.execute("SELECT * FROM product WHERE pn_id=? ORDER BY date_obs, label", (pn_id,)):
        out[r["kind"]].append(dict(r, meta=json.loads(r["meta"]) if r["meta"] else {}))
    return out


def catalogued_diameter(pn):
    return diameter(pn) if (pn["mash_maj_arcsec"] or pn["hash_radius_arcsec"] or pn["simbad_maj_arcmin"]) else None


def sexagesimal(pn, precision):
    """Right ascension and declination as h:m:s and d:m:s."""
    coord = SkyCoord(pn["ra"] * u.deg, pn["dec"] * u.deg)
    # astropy's formatter trips numpy's invalid-value flag on valid input
    with np.errstate(invalid="ignore"):
        return (coord.ra.to_string(u.hourangle, sep=":", precision=precision, pad=True),
                coord.dec.to_string(sep=":", precision=precision, alwayssign=True, pad=True))


def facts_of(pn, idents):
    rows = [
        ("Position (ICRS)", " ".join(sexagesimal(pn, 1)) + f"  ({pn['ra']:.5f}, {pn['dec']:+.5f}; "
         f"from {pn['coord_source']})"),
        ("Galactic", f"l = {pn['glon']:.3f}°, b = {pn['glat']:+.3f}°"),
    ]
    others = [i for i in idents if i not in (pn["name"], "PN " + pn["png"])]
    if others:
        rows.append(("Other names", ", ".join(others[:12]) + (" …" if len(others) > 12 else "")))
    status = [MASH_STATUS.get(pn["mash_status"]), f"SIMBAD type {pn['otype']}" if pn["otype"] else None,
              f"HASH status {pn['hash_status']}" if pn["hash_status"] else None]
    if any(status):
        rows.append(("Classification", "; ".join(s for s in status if s)))
    size = []
    if pn["mash_maj_arcsec"]:
        size.append(f"{pn['mash_maj_arcsec']:.0f}″ × {pn['mash_min_arcsec'] or pn['mash_maj_arcsec']:.0f}″ (MASH)")
    if pn["hash_radius_arcsec"]:
        size.append(f"radius {pn['hash_radius_arcsec']:.1f}″ (HASH)")
    if pn["simbad_maj_arcmin"]:
        size.append(f"{pn['simbad_maj_arcmin'] * 60:.0f}″ (SIMBAD)")
    if size:
        rows.append(("Size", "; ".join(size)))
    if pn["mash_morph"]:
        rows.append(("Morphology", f"{pn['mash_morph']} (MASH class)"))
    if pn["gaia_id"]:
        star = f"Gaia DR3 {pn['gaia_id']}"
        if pn["gaia_g"]:
            star += f", G = {pn['gaia_g']:.2f}"
        if pn["gaia_bp_rp"] is not None:
            star += f", BP−RP = {pn['gaia_bp_rp']:.2f}"
        if pn["gaia_reliability"] is not None:
            star += f"; identification reliability {pn['gaia_reliability']:.2f}"
        rows.append(("Central star", star))
        if pn["gaia_plx"] is not None:
            rows.append(("Parallax", f"{pn['gaia_plx']:.3f} ± {pn['gaia_plx_err']:.3f} mas"))
    if pn["dist_pc"]:
        rows.append(("Distance", f"{pn['dist_pc']:.0f} pc ({pn['dist_lo_pc']:.0f}–{pn['dist_hi_pc']:.0f}; "
                                 "Chornay & Walton 2021)"))
    if pn["sp_type"] or pn["mash_cs"]:
        rows.append(("Spectral type", pn["sp_type"] or pn["mash_cs"]))
    if pn["rv"] is not None:
        rows.append(("Radial velocity", f"{pn['rv']:.1f} km/s (SIMBAD)"))
    return rows


# the codes of the list of binary central stars, as its key explains them
BINARY_CODES = {
    "Irr": "irradiation effect", "Ecl": "eclipsing", "Ell": "ellipsoidal modulation", "DB": "Doppler beaming",
    "SB1": "single-lined spectroscopic binary", "SB2": "double-lined spectroscopic binary", "C": "composite spectrum",
}
BINARY_FLAGS = {"*": "variability not conclusively due to a binary",
                "**": "published as a binary, since listed as uncertain"}


def spelled_out(codes):
    """'Ecl?, Irr' as 'eclipsing?, irradiation effect'; a code the key does not explain stays as it is."""
    words = []
    for code in codes.split(","):
        code = code.strip()
        doubt = "?" if code.endswith("?") else ""
        words.append(BINARY_CODES.get(code.rstrip("?"), code.rstrip("?")) + doubt)
    return ", ".join(words)


def binary_facts(pn, binaries):
    """One line of the facts table for each entry of the list of binary central stars."""
    rows = []
    for b in binaries:
        parts = [b["kind"]]
        if b["period"]:
            parts.append(f"period {b['period']} d")
        parts += [spelled_out(b[column]) for column in ("phot_type", "spectroscopy") if b[column]]
        if b["note"]:
            parts.append(b["note"])
        if b["flag"]:
            parts.append(BINARY_FLAGS.get(b["flag"], "marked " + b["flag"]))
        text = "; ".join(parts)
        # the list and SIMBAD write names differently: "NGC246" and "NGC   246", "PNG283.7-05.1" and "PN G283.7-05.1"
        if norm_ident(b["name"]) not in (norm_ident(pn["name"]), "PN" + norm_ident(pn["name"])):
            text += f" (listed as {b['name']})"
        if b["refs"]:
            text += f". {b['refs']}"
        rows.append(("Binary central star" if b["certain"] else "Binary candidate", text))
    return rows


def simbad_links(pn):
    """The page of the nebula at each SIMBAD site; none for a nebula that SIMBAD does not have."""
    if not pn["simbad_id"]:
        return []
    ident = urllib.parse.quote(pn["simbad_id"])
    return [(site, f"{address}/simbad/sim-id?Ident={ident}") for site, address in SIMBAD_SITES]


def links_of(pn):
    position = urllib.parse.quote(f"{pn['ra']:.5f} {pn['dec']:+.5f}")
    return [("Aladin Lite", f"https://aladin.cds.unistra.fr/AladinLite/?target={position}&fov=0.12"),
            ("ESO archive", f"https://archive.eso.org/scienceportal/home?pos={pn['ra']:.5f},{pn['dec']:.5f}&r=0.05")]


def number_new(con):
    """Give a catalogue number to each nebula that is on the pages for the first time.

    A number is never changed or given again, because it is quoted outside the catalogue.
    The nebulae that are new in one call follow the highest number so far, among
    themselves in the order of right ascension.
    """
    last = con.execute("SELECT coalesce(max(number), 0) FROM pn_number").fetchone()[0]
    new = con.execute(
        "SELECT slug FROM pn WHERE pn_id IN (SELECT pn_id FROM product) "
        "AND slug NOT IN (SELECT slug FROM pn_number) ORDER BY ra, dec, name").fetchall()
    con.executemany("INSERT INTO pn_number(slug, number) VALUES (?,?)",
                    [(r["slug"], number) for number, r in enumerate(new, start=last + 1)])
    con.commit()
    if new:
        print(f"site: {len(new)} nebulae numbered {last + 1} to {last + len(new)}")


def run(cfg, con):
    env = Environment(loader=PackageLoader("popiplan"), autoescape=select_autoescape())
    pipeline = con.execute("SELECT value FROM run_info WHERE key='pipeline'").fetchone()
    if not pipeline:
        raise SystemExit("the database does not say which pipeline version reduced the data: "
                         "run 'popiplan spectra' once where the pipeline is installed")
    site = cfg.site
    pages = cfg.pages
    (site / "pn").mkdir(parents=True, exist_ok=True)
    static = site / "static"
    static.mkdir(exist_ok=True)
    for name in ("style.css", "index.js"):
        shutil.copyfile(resources.files("popiplan") / "static" / name, static / name)
    elsewhere = pages["products_url"].rstrip("/")
    link = site / "products"
    if elsewhere:
        # pages that are published apart from the products must not carry the link along
        if link.is_symlink():
            link.unlink()
    elif not link.exists():
        # the product tree is linked, not copied
        link.symlink_to(os.path.relpath(cfg.products, site), target_is_directory=True)

    def products_address(root):
        """Address of the product tree for a page from which root leads to the top of the site."""
        return f"{elsewhere}/" if elsewhere else f"{root}products/"

    # the date of the newest product, not of this run: pages made again from the same database come out the same
    newest = con.execute("SELECT max(updated) FROM product").fetchone()[0]
    common = {"title": pages["title"], "credit": pages["credit"], "binaries_url": cfg.catalogues.get("binaries"),
              "data_date": newest[:10] if newest else "", "pipeline": pipeline[0]}
    cards = []
    n_images = n_spectra = 0
    number_new(con)
    # the catalogue runs in right ascension; the numbers do too, except for nebulae added later
    pns = con.execute(
        "SELECT pn.*, pn_number.number FROM pn JOIN pn_number USING (slug) "
        "WHERE pn_id IN (SELECT pn_id FROM product) ORDER BY ra, dec, name").fetchall()
    for pn in pns:
        number = pn["number"]
        products = products_of(con, pn["pn_id"])
        idents = [r["ident"] for r in con.execute("SELECT ident FROM pn_ident WHERE pn_id=? ORDER BY ident",
                                                  (pn["pn_id"],))]
        previews = {p["label"]: p["path"] for p in products["preview"]}
        images = [dict(im, preview=previews.get(im["label"])) for im in products["image"]]
        by_frame = defaultdict(dict)
        for kind, _ in SPECTRUM_FILES + (("spectrum_plot", ""),):
            for p in products[kind]:
                by_frame[p["label"]][kind] = p
        phase3 = defaultdict(list)
        for p in sorted(products["eso_phase3"], key=lambda p: p["meta"]["separation_arcsec"]):
            phase3[p["dp_ids"]].append(p)
        spectra = []
        for dp_id, kinds in sorted(by_frame.items()):
            first = next(iter(kinds.values()))
            rms, step = first["meta"].get("arc_rms_angstrom"), first["meta"].get("dispersion")
            spectra.append(dict(first, plot=kinds["spectrum_plot"]["path"] if "spectrum_plot" in kinds else None,
                                arc_poor=bool(rms and step and rms > ARC_POOR * step),
                                files=[(text, kinds[k]["path"]) for k, text in SPECTRUM_FILES if k in kinds],
                                phase3=phase3.get(dp_id, [])))
        frames = []
        for f in con.execute(
                "SELECT f.*, s.status, s.message FROM frame f LEFT JOIN frame_status s "
                "ON s.dp_id = f.dp_id AND s.step = CASE f.ins_mode WHEN 'IMG' THEN 'images' ELSE 'spectra' END "
                "WHERE f.pn_id=? ORDER BY f.date_obs, f.dp_id", (pn["pn_id"],)):
            frames.append(dict(f, setup=" ".join(x for x in (f["filter"], f["grism"], f["slit"]) if x)))
        programmes = con.execute(
            "SELECT * FROM programme WHERE prog_id IN (SELECT DISTINCT prog_id FROM frame WHERE pn_id=?) "
            "ORDER BY prog_id", (pn["pn_id"],)).fetchall()
        binaries = con.execute(
            "SELECT * FROM pn_binary WHERE pn_id=? ORDER BY certain DESC, name", (pn["pn_id"],)).fetchall()
        page = env.get_template("pn.html").render(
            root="../", products=products_address("../"), pn=pn, number=number,
            facts=facts_of(pn, idents) + binary_facts(pn, binaries), simbad=simbad_links(pn), links=links_of(pn),
            binary_list=binaries[0]["updated"] if binaries else None, images=images, spectra=spectra,
            colour=products["colour"][0] if products["colour"] else None,
            field=products["field"][0] if products["field"] else None, frames=frames,
            n_failed=sum(1 for f in frames if f["status"] != "ok"), programmes=programmes, **common)
        (site / "pn" / f"{pn['slug']}.html").write_text(page)
        n_images += len(images)
        n_spectra += len(spectra)
        ra_text, dec_text = sexagesimal(pn, 0)
        # UT dates of the frames behind the products; none if only spectra reduced by ESO are listed
        observed = sorted(f["date_obs"][:10] for f in frames if f["status"] == "ok")
        cards.append({
            "number": number, "slug": pn["slug"], "name": pn["name"], "png": pn["png"], "ra": pn["ra"],
            "ra_text": ra_text, "dec_text": dec_text,
            "first": observed[0] if observed else "", "last": observed[-1] if observed else "",
            "diameter": catalogued_diameter(pn), "status": MASH_STATUS.get(pn["mash_status"], ""),
            "filters": sorted({im["setup"] for im in images}), "n_spectra": len(spectra),
            "thumb": products["thumb"][0]["path"] if products["thumb"] else None, "in_popiplan": pn["in_popiplan"],
            # a candidate alone gets the question mark
            "binary": ("binary" if any(b["certain"] for b in binaries) else "binary?") if binaries else "",
            # Each name loses its inner spaces, so that "eso330-9" finds "ESO 330-9".
            # index.js looks for every typed word in this text, and a word has no spaces.
            "search": " ".join("".join(name.split()) for name in [pn["name"], pn["png"]] + idents).lower(),
        })
    index = env.get_template("index.html").render(
        root="", products=products_address(""), pns=cards,
        n_images=n_images, n_spectra=n_spectra,
        n_selected=con.execute("SELECT count(*) FROM pn").fetchone()[0], **common)
    (site / "index.html").write_text(index)
    print(f"site: {len(cards)} nebulae, {n_images} images, {n_spectra} spectra in {site}")
