"""Tie science frames to planetary nebulae and fill the pn and frame tables.

dbo.raw gives the telescope pointing. A long-slit target can sit arcminutes off it,
and a galaxy field contains many catalogued PNe, so position alone does not decide
whether a PN was the target. Classes, first that applies:

  popiplan       frame of a POPIPlaN programme
  named          a name of a PN within NAME_R is in OBJECT, TARGET or the OB name
  crowded        more than CROWD PNe within POS_R (galaxy fields)
  pn_programme   a PN within POS_R and the programme title mentions planetary nebulae
  position_only  a PN within POS_R
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from .archive import load_frames, read_csv
from .db import connect

NAME_R, POS_R, CROWD = 8.0, 4.0, 3  # arcmin, arcmin, objects
POPIPLAN_R = 2.0  # arcmin: a POPIPlaN pointing is on its target
BINARY_R = 10.0  # arcsec: a binary central star without a matching name belongs to the PN this close
PNG_RE = re.compile(r"G\s?(\d{3}\.\d)\s?([+-])\s?(\d{2}\.\d)")
TITLE_RE = re.compile(r"PLANETARY|\bPNE?\b", re.I)


def norm(text):
    # Observers write spaces, hyphens and underscores inconsistently. '+' is kept:
    # it carries the sign of PN G latitudes.
    return re.sub(r"[^A-Z0-9+]", "", text.upper()).replace("HEN", "HE")


def norm_ident(text):
    return norm(re.sub(r"^(NAME|PN)\s+", "", text.strip(), flags=re.I))


def contains(hay, needle):
    # the match must not run on into more digits: IC 255 is not IC 2553
    for m in re.finditer(re.escape(needle), hay):
        if m.end() == len(hay) or not hay[m.end()].isdigit():
            return True
    return False


def png_of(text):
    m = PNG_RE.search(text.replace("_", " ").replace("PN-G", "PN G"))
    return f"G{m.group(1)}{m.group(2)}{m.group(3)}" if m else ""


def png_from_galactic(glon, glat):
    # PN G numbers truncate the coordinates to 0.1 deg, they do not round them
    sign = "+" if glat >= 0 else "-"
    lon = np.floor(glon * 10 + 1e-9) / 10
    lat = np.floor(abs(glat) * 10 + 1e-9) / 10
    return f"G{lon:05.1f}{sign}{lat:04.1f}"


def slug_of(name):
    text = name.lower().replace("+", "p")
    return re.sub(r"[^a-z0-9.-]+", "-", text).strip("-")


def unit_vectors(ra_deg, dec_deg):
    ra, dec = np.radians(ra_deg), np.radians(dec_deg)
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], axis=1)


def night_of(date_obs):
    # Paranal night: the local date at the start of the night
    return (datetime.fromisoformat(date_obs[:19]) - timedelta(hours=12)).date().isoformat()


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


class Catalogue:
    """SIMBAD objects of type PN and PN? with their identifiers."""

    def __init__(self, cfg):
        self.objects = [r for r in read_csv(cfg.cache / "simbad_pn.csv") if r["ra"] and r["dec"]]
        self.idents = defaultdict(set)   # main_id -> normalised identifiers
        self.names = defaultdict(list)   # main_id -> identifiers as written
        for r in read_csv(cfg.cache / "simbad_pn_ident.csv"):
            self.names[r["main_id"]].append(r["id"])
            n = norm_ident(r["id"])
            if len(n) >= 4 and not n.isdigit():
                self.idents[r["main_id"]].add(n)
        for obj in self.objects:
            self.idents[obj["main_id"]].add(norm_ident(obj["main_id"]))
        self.xyz = unit_vectors(np.array([float(r["ra"]) for r in self.objects]),
                                np.array([float(r["dec"]) for r in self.objects]))

    def near(self, ra, dec, radius_arcmin):
        """For each position, the (separation in arcmin, object index) pairs within the radius, nearest first."""
        pts = unit_vectors(np.asarray(ra, float), np.asarray(dec, float))
        cos_r = np.cos(np.radians(radius_arcmin / 60.0))
        out = [[] for _ in range(len(pts))]
        for start in range(0, len(pts), 1500):
            dots = pts[start:start + 1500] @ self.xyz.T
            for j, k in zip(*np.nonzero(dots >= cos_r)):
                out[start + j].append((float(np.degrees(np.arccos(min(1.0, dots[j, k]))) * 60.0), int(k)))
        for hits in out:
            hits.sort()
        return out


def classify(cfg, frames, cat, titles):
    """Return {dp_id: (class, catalogue index or None, separation)} for frames tied to a PN."""
    popiplan = set(cfg.scope["popiplan"])
    pointings = defaultdict(list)
    for i, f in enumerate(frames):
        if f["ra"] and f["dec"]:
            pointings[(round(float(f["ra"]), 5), round(float(f["dec"]), 5))].append(i)
    keys = list(pointings)
    near = cat.near([k[0] for k in keys], [k[1] for k in keys], NAME_R)
    out = {}
    for key, hits in zip(keys, near):
        in_pos = [h for h in hits if h[0] <= POS_R]
        for i in pointings[key]:
            f = frames[i]
            names = norm(" ".join([f["object"], f["target"], f["ob_name"]]))
            named = [h for h in hits if any(contains(names, n) for n in cat.idents[cat.objects[h[1]]["main_id"]])]
            if f["prog_id"] in popiplan:
                best = named[0] if named else (hits[0] if hits and hits[0][0] <= POPIPLAN_R else None)
                out[f["dp_id"]] = ("popiplan", best[1] if best else None, best[0] if best else None)
            elif named:
                out[f["dp_id"]] = ("named", named[0][1], named[0][0])
            elif not in_pos:
                continue
            elif len(in_pos) > CROWD:
                out[f["dp_id"]] = ("crowded", in_pos[0][1], in_pos[0][0])
            elif TITLE_RE.search(titles.get(f["prog_id"], "")):
                out[f["dp_id"]] = ("pn_programme", in_pos[0][1], in_pos[0][0])
            else:
                out[f["dp_id"]] = ("position_only", in_pos[0][1], in_pos[0][0])
    return out


def nearest(rows, ra_key, dec_key, coord, limit_arcsec):
    """Row of a catalogue nearest to coord within the limit, or None."""
    pos = [(r, number(r[ra_key]), number(r[dec_key])) for r in rows]
    pos = [p for p in pos if p[1] is not None and p[2] is not None]
    if not pos:
        return None
    other = SkyCoord([p[1] for p in pos] * u.deg, [p[2] for p in pos] * u.deg)
    sep = coord.separation(other).arcsec
    k = int(np.argmin(sep))
    return pos[k][0] if sep[k] <= limit_arcsec else None


def assign_binaries(cfg, con):
    """Fill pn_binary with the entries of the list of binary central stars that belong to a PN.

    An entry belongs to a PN that carries its name, or to the PN within BINARY_R of it.
    The name comes first: the list gives the position of the star, which in a large
    nebula can lie well away from the catalogued position of the nebula.
    """
    con.execute("DELETE FROM pn_binary")
    path = cfg.cache / "bcspn.csv"
    if not path.exists():
        print("binary central stars: no list yet, 'fors-atlas catalogues' fetches it")
        return
    pns = con.execute("SELECT pn_id, name, png, ra, dec, gaia_ra, gaia_dec FROM pn").fetchall()
    if not pns:
        return
    by_name = {}
    for p in pns:
        by_name[norm_ident(p["name"])] = by_name[norm(p["png"])] = p["pn_id"]
    for r in con.execute("SELECT pn_id, ident FROM pn_ident"):
        by_name.setdefault(norm_ident(r["ident"]), r["pn_id"])
    place = {p["pn_id"]: SkyCoord(p["ra"] * u.deg, p["dec"] * u.deg) for p in pns}
    # the catalogued position and, where known, the Gaia central star
    spots = [(p["pn_id"], p["ra"], p["dec"]) for p in pns]
    spots += [(p["pn_id"], p["gaia_ra"], p["gaia_dec"]) for p in pns if p["gaia_ra"] is not None]
    sky = SkyCoord([s[1] for s in spots] * u.deg, [s[2] for s in spots] * u.deg)
    n = 0
    for e in read_csv(path):
        star = SkyCoord(float(e["ra"]) * u.deg, float(e["dec"]) * u.deg)
        # "BE UMa / LTNF 1" gives two names; SIMBAD writes Abell nebulae as A66
        names = [re.sub(r"^Abell\s*", "A66 ", part.strip()) for part in e["name"].split("/")]
        keys = [norm_ident(name) for name in names] + [norm(png_of(name)) for name in names if png_of(name)]
        pn_id = next((by_name[k] for k in keys if k in by_name), None)
        if pn_id is not None and star.separation(place[pn_id]).arcmin > NAME_R:
            pn_id = None  # the same name far away is another object
        if pn_id is None:
            sep = star.separation(sky).arcsec
            nearest = int(np.argmin(sep))
            if sep[nearest] > BINARY_R:
                continue
            pn_id = spots[nearest][0]
        con.execute(
            "INSERT INTO pn_binary VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (pn_id, e["name"], e["kind"], int(e["certain"]), e["flag"], e["period"], e["phot_type"],
             e["spectroscopy"], e["note"], e["refs"], e["updated"], float(star.separation(place[pn_id]).arcsec)))
        n += 1
    n_pn = con.execute("SELECT count(DISTINCT pn_id) FROM pn_binary").fetchone()[0]
    print(f"binary central stars: {n} entries of the list belong to {n_pn} PNe")


def run(cfg):
    frames = load_frames(cfg)
    programmes = read_csv(cfg.cache / "programmes.csv")
    titles = {p["prog_id"]: p["prog_title"] for p in programmes}
    cat = Catalogue(cfg)
    mash = read_csv(cfg.cache / "mash1.csv") + read_csv(cfg.cache / "mash2.csv")
    for row in mash:
        c = SkyCoord(row["RAJ2000"], row["DEJ2000"], unit=(u.hourangle, u.deg))
        row["ra_deg"], row["dec_deg"] = c.ra.deg, c.dec.deg
    mash_by_png = {r["PNG"].strip(): r for r in mash}
    chornay = read_csv(cfg.cache / "chornay2021.csv")
    chornay_by_png = {"G" + r["PNG"].strip(): r for r in chornay}

    classes = classify(cfg, frames, cat, titles)
    # All POPIPlaN frames of one target belong to one PN, also the frames whose
    # pointing or OB name did not lead to the catalogue object on their own.
    by_target = defaultdict(list)
    for f in frames:
        if classes.get(f["dp_id"], ("",))[0] == "popiplan":
            by_target[png_of(f["target"]) or f["target"]].append(f["dp_id"])
    for ids in by_target.values():
        votes = Counter(classes[i][1] for i in ids if classes[i][1] is not None)
        best = votes.most_common(1)[0][0] if votes else None
        for i in ids:
            classes[i] = ("popiplan", best, None)
    wanted = set(cfg.scope["classes"])
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

    # one PN per SIMBAD object; a POPIPlaN target unknown to SIMBAD is keyed by its PN G number
    groups = defaultdict(list)
    counts = defaultdict(int)
    for f in frames:
        hit = classes.get(f["dp_id"])
        # a few archive records have no observing date and cannot be placed in a night
        if not hit or not f["date_obs"]:
            continue
        counts[hit[0]] += 1
        if hit[0] not in wanted:
            continue
        key = ("simbad", hit[1]) if hit[1] is not None else ("png", png_of(f["target"]) or png_of(f["object"]))
        groups[key].append((f, hit))
    print("frames near a catalogued PN:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))

    con = connect(cfg)
    con.executemany("INSERT OR REPLACE INTO programme(prog_id, title, pi_coi) VALUES (?,?,?)",
                    [(p["prog_id"], p["prog_title"], p["pi_coi"]) for p in programmes])
    con.execute("DELETE FROM frame")
    n_frames = 0
    for key, members in sorted(groups.items(), key=lambda kv: str(kv[0])):
        popi = any(h[0] == "popiplan" for _, h in members)
        if key[0] == "simbad":
            obj = cat.objects[key[1]]
            name = re.sub(r"^NAME\s+", "", obj["main_id"])
            ra, dec, source = float(obj["ra"]), float(obj["dec"]), "SIMBAD"
            idents = sorted(set(cat.names[obj["main_id"]]))
            png = next((png_of(i) for i in idents if i.startswith("PN G")), "")
        else:
            if not key[1]:
                print(f"skipped {len(members)} POPIPlaN frames without a PN G target name "
                      f"({members[0][0]['target']})")
                continue
            obj, png, name, idents = None, key[1], "PN " + key[1], []
            ra = float(np.median([float(f["ra"]) for f, _ in members]))
            dec = float(np.median([float(f["dec"]) for f, _ in members]))
            source = "telescope pointing"
        coord = SkyCoord(ra * u.deg, dec * u.deg)
        if not png:
            for f, _ in members:
                png = png or png_of(f["target"])
        m = mash_by_png.get(png) or nearest(mash, "ra_deg", "dec_deg", coord, 20.0)
        if m and obj is None:
            ra, dec, source = m["ra_deg"], m["dec_deg"], "MASH"
            coord = SkyCoord(ra * u.deg, dec * u.deg)
        png = png or (m["PNG"].strip() if m else png_from_galactic(coord.galactic.l.deg, coord.galactic.b.deg))
        c = chornay_by_png.get(png) or nearest(chornay, "pnRAdeg", "pnDEdeg", coord, 10.0)
        row = {
            "slug": slug_of(name), "name": name, "png": png, "ra": ra, "dec": dec,
            "glon": coord.galactic.l.deg, "glat": coord.galactic.b.deg, "coord_source": source,
            "simbad_id": obj["main_id"] if obj else None, "otype": obj["otype"] if obj else None,
            "sp_type": (obj["sp_type"] or None) if obj else None,
            "rv": number(obj["rvz_radvel"]) if obj else None,
            "simbad_maj_arcmin": number(obj["galdim_majaxis"]) if obj else None,
            "simbad_min_arcmin": number(obj["galdim_minaxis"]) if obj else None,
            "mash_status": m["n_PNG"] if m else None, "mash_name": m["Name"] if m else None,
            "mash_maj_arcsec": number(m["MajDiam"]) if m else None,
            "mash_min_arcsec": number(m["MinDiam"]) if m else None,
            "mash_morph": (m["Morph"] or None) if m else None, "mash_cs": (m["CS"] or None) if m else None,
            "mash_comments": (m["Comments"] or None) if m else None,
            "hash_status": c["pnStat"] if c else None, "hash_radius_arcsec": number(c["pnRad"]) if c else None,
            "gaia_id": c["GaiaEDR3"] if c else None, "gaia_ra": number(c["RA_ICRS"]) if c else None,
            "gaia_dec": number(c["DE_ICRS"]) if c else None, "gaia_g": number(c["Gmag"]) if c else None,
            "gaia_bp_rp": number(c["BP-RP"]) if c else None, "gaia_plx": number(c["plx"]) if c else None,
            "gaia_plx_err": number(c["e_plx"]) if c else None, "gaia_reliability": number(c["Rel"]) if c else None,
            "dist_pc": number(c["rcomb"]) if c else None, "dist_lo_pc": number(c["b_rcomb"]) if c else None,
            "dist_hi_pc": number(c["B_rcomb"]) if c else None, "in_popiplan": int(popi),
        }
        cols = list(row)
        con.execute(
            f"INSERT INTO pn({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT(slug) DO UPDATE SET {','.join(c + '=excluded.' + c for c in cols if c != 'slug')}",
            [row[c] for c in cols])
        pn_id = con.execute("SELECT pn_id FROM pn WHERE slug=?", (row["slug"],)).fetchone()[0]
        con.execute("DELETE FROM pn_ident WHERE pn_id=?", (pn_id,))
        if m and m["Name"]:
            idents.append(m["Name"].strip())
        con.executemany("INSERT OR IGNORE INTO pn_ident(pn_id, ident) VALUES (?,?)",
                        [(pn_id, i) for i in sorted(set(idents + ["PN " + png]))])
        for f, (cls, _, sep) in members:
            if sep is None:
                sep = coord.separation(SkyCoord(float(f["ra"]) * u.deg, float(f["dec"]) * u.deg)).arcmin
            con.execute(
                "INSERT INTO frame VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f["dp_id"], pn_id, cls, float(sep), f["instrument"], f["ins_mode"], f["dp_tech"], f["dp_type"],
                 f["object"], f["target"], f["ob_name"], float(f["ra"]), float(f["dec"]), f["date_obs"],
                 night_of(f["date_obs"]), number(f["exposure"]), f["filter_path"], f["gris_path"], f["slit_path"],
                 f["det_chip1id"], f["tpl_id"], f["prog_id"], f["release_date"],
                 int(f["release_date"][:19] <= now), number(f["access_estsize"])))
            n_frames += 1
    # PNe left without frames by a narrower scope are kept only if they have products
    con.execute("DELETE FROM pn_ident WHERE pn_id NOT IN (SELECT pn_id FROM frame) "
                "AND pn_id NOT IN (SELECT pn_id FROM product)")
    con.execute("DELETE FROM pn WHERE pn_id NOT IN (SELECT pn_id FROM frame) "
                "AND pn_id NOT IN (SELECT pn_id FROM product)")
    assign_binaries(cfg, con)
    con.commit()
    n_pn = con.execute("SELECT count(*) FROM pn").fetchone()[0]
    n_priv = con.execute("SELECT count(*) FROM frame WHERE public=0").fetchone()[0]
    print(f"selected {n_frames} frames of {n_pn} PNe ({n_priv} frames not yet public)")
