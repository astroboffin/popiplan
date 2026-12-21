# popiplan: FORS archive data of planetary nebulae

Tools that take the FORS1 and FORS2 data of planetary nebulae (PNe) in the ESO archive
from a list of raw frames to a web site: select, download, reduce, catalogue, publish.
The POPIPlaN survey (programmes 088.D-0514, 089.D-0357, 090.D-0449) is the core of it.

State of 2026-12-17: written and run on ten test PNe on one Ubuntu 22.04 machine, the
second time from a fresh clone. The full run over all PNe has not been made. See "What
was tested" and "Known limits".

## Documentation

| | `README.md`, this file | `DEVELOPER.md` |
|---|---|---|
| For | someone who meets the tool for the first time, or runs it | whoever maintains it later |
| Answers | what it does, how to install and run it, what comes out | what to do when there is new information, or when something breaks |
| Installation | the steps, with the notes for macOS | what goes wrong in a build, and how to upgrade |
| Running | the commands in order | which commands to repeat in which situation |
| Method | how frames are selected and reduced, what the products are | where in the code each of those is decided |
| Results | what was tested, and the known limits | how to test a change, and the numbers to expect |
| Problems | | messages with cause and remedy, and where the logs are |

Both are in `docs/` as PDF, with the overview diagram below as their second page.
`PUBLISHING.md` says how the POPIPlaN catalogue is published and who updates which part.

![What each step needs from outside, what a call of it does, and where it stores](docs/architecture.svg)

## Install

    git clone https://github.com/astroboffin/popiplan.git
    cd popiplan
    install/check.sh               # what is missing: compilers, tools, headers
    install/install_fors_kit.sh    # the FORS pipeline, into sw/fors
    uv sync                        # Python environment in .venv
    install/check.sh               # now also checks the pipeline and the Python libraries

**Check.** `install/check.sh` lists every requirement as `ok` or `MISSING` and names the
packages to install on Ubuntu and on macOS. Once the Python part is installed it also
runs `popiplan check`: esorex, the FORS recipes, and the versions of the Python
libraries against the tested ones (`differs` is a note, not an error).

**Pipeline.** `install/install_fors_kit.sh` downloads the FORS kit 5.8.7-6 from
`ftp.eso.org` and builds CPL, EsoRex and the recipes into `sw/fors` (4 minutes on 24
cores, 4 GB with the sources, no root). It needs a C, C++ and Fortran compiler and the
development files of curl; `install/check.sh` names what is missing. Nothing is written
outside this directory, also not `~/.esorex`.

**Python.** Python 3.12 or later. `uv sync` installs the library versions recorded in
`uv.lock`, the ones the tools were tested with, and Python itself if it is missing.
Without uv, `python3.12 -m venv .venv && .venv/bin/pip install -e .` installs the newest
versions instead; the check shows where they differ.

**macOS.** Not tried by us. ESO states that the kit builds on macOS 12, 14 and 15, on
Intel and Apple Silicon ([FORS pipeline page](https://www.eso.org/sci/software/pipelines/fors/fors-pipe-recipes.html),
read 2026-12-17). The build needs the Xcode command line tools (`xcode-select --install`)
and gfortran and pkg-config, for example from `brew install gcc pkg-config`. The other
way is ESO's own [Homebrew packages](https://www.eso.org/sci/software/pipe_aem_brew.html):
`brew tap eso/pipelines`, `brew trust --tap eso/pipelines`, `brew install esopipe-fors`,
and then `pipeline` in `config.toml` set to the output of `brew --prefix`. Whether the
tools find esorex and the recipes there is what `popiplan check` reports.

`gzip` must be on the path: the archive delivers raw frames compressed with `compress`.

## Run

All commands are run in this directory and read `config.toml`.

    .venv/bin/popiplan frames        # all FORS science frames of the configured modes (4 queries, 90 MB)
    .venv/bin/popiplan catalogues    # SIMBAD PNe, MASH, Gaia central stars, binary central stars
    .venv/bin/popiplan match         # which frame belongs to which PN: fills the database
    .venv/bin/popiplan assoc         # calibrations each frame needs (archive service calSelector)
    .venv/bin/popiplan status        # what would be downloaded, what is incomplete
    .venv/bin/popiplan download
    .venv/bin/popiplan images        # reduce, astrometry, stacks, colour images
    .venv/bin/popiplan spectra       # reduce long-slit frames, quick-look plots
    .venv/bin/popiplan phase3        # links to the spectra ESO has reduced itself
    .venv/bin/popiplan site          # write site/
    python3 -m http.server --directory site 8000

Which PNe a command works on:

- no option: the list `targets` in `config.toml` (now the ten test PNe); an empty list means all;
- `--pn NAME` (repeatable): these PNe, by any SIMBAD name or PN G number;
- `--all`: every PN in scope.

Every step can be repeated. It skips what is done: association and download by file,
spectra by frame, imaging by PN. `--retry` reduces again, including what failed.

If the tool's own code fails on a frame or a PN, `images` and `spectra` go on with the
rest, give these frames the status `error` and end with exit code 1. The next call takes
them up again; `status` shows them and how many frames a step has not handled yet.

For the full run: empty `targets` (or use `--all`), then `assoc`, `status`, `download`,
`images`, `spectra`, `phase3`, `site`.

## Selection

`dbo.raw` gives the telescope pointing, not the target. A frame is tied to a PN in the
first of these ways that applies (`match.py`):

| Class | Rule | In scope by default |
|---|---|---|
| `popiplan` | frame of a POPIPlaN programme; the PN is found by the target name (PN G number), else within 2' | yes |
| `named` | a SIMBAD identifier of a PN within 8' occurs in OBJECT, TARGET or the OB name | yes |
| `crowded` | more than 3 PNe within 4' (galaxy fields) | no |
| `pn_programme` | a PN within 4' and the programme title mentions planetary nebulae | yes |
| `position_only` | a PN within 4' | no |

"PN" means SIMBAD type `PN` or `PN?`. A PN that SIMBAD types otherwise is missed unless
it is listed under `extra_objects` in `config.toml`.

**Binary central stars.** `popiplan catalogues` also reads the list of binary central
stars kept by David Jones (`binaries` in `config.toml`; the list asks to cite Jones &
Boffin 2017 and Boffin & Jones 2019). `popiplan match` gives an entry of the list to
the PN that carries its name or lies within 10" of it. The page of such a PN says what
kind of binary it is, with period, variability and references, and the index marks it
"binary", or "binary?" for candidates (infrared excess, composite spectrum, possible
triples, entries the list flags as uncertain), and can be filtered on it. The list has
no data file: its HTML tables are read, so a change of the page layout stops the update
and leaves the list fetched earlier in place.

**Frames that are not yet public.** Frames with a release date in the future are
recorded but not used, unless their programme is listed under `own_programmes` in
`config.toml`. The tools use no login. `popiplan status` lists where each of those files
belongs under `data/raw`: download them from the archive with your own login, put them
there and run `popiplan download`, which takes them over and fetches their calibrations
(the archive gives the calibration list and the calibrations without a login). After
its release date a frame is used like any other once `popiplan match` has been run again.

With the default scope (imaging and long-slit, both instruments) the selection of
2026-12-16 is 9,114 frames of 792 PNe, of which 4,572 frames of 551 PNe are POPIPlaN.

## Reduction

**Calibrations.** For each science frame the archive's calSelector service returns the
raw calibrations and static tables, as a tree that says which bias belongs to which flat.
The tools follow that tree. They do not search for calibrations themselves: where the
archive associates none, the frame is skipped and the reason recorded.

**Imaging** (`images.py`, `astrometry.py`, `stack.py`, `colour.py`):

1. Pipeline: `fors_bias`, `fors_img_sky_flat`, `fors_img_basic_science` per chip, then
   `fors_img_wcs` without a catalogue for the source list and the image quality.
2. Astrometry per chip against Gaia DR3 from the ESA archive, moved to the epoch of the
   exposure: offset by voting, then a polynomial fit (third order from 60 stars on).
3. Stack per filter on a north-up grid centred on the PN, the same grid for all filters
   of a PN. The two chips are brought to one scale with the ratio of their sky-flat
   levels. A constant sky per exposure is removed. Units are electrons per second.
   Cosmic rays: comparison between exposures, or L.A.Cosmic where a filter has one exposure.
4. Colour image: H-alpha red, [O III] green and blue; otherwise filters by wavelength.

The pipeline's own `fors_img_wcs` astrometry and `fors_img_stack` are not used:
`fors_img_wcs` fetches Gaia from the CDS, which answered "page unavailable" on
2026-12-16, and it subtracts a background mesh of 16" that would remove the nebulae.

**Long-slit spectra** (`spectra.py`, `quicklook.py`), with the recipes and parameters of
the workflow ESO ships with the pipeline (`fors_spec_wkf.py`): `fors_bias`, `fors_calib`,
`fors_science` on the standard star for the response, `fors_science` on the science frame
with global sky subtraction. Each chip is reduced on its own.

**Products** (`data/products/<pn>/`):

| File | Content |
|---|---|
| `<pn>_<instrument>_<filter>.fits.fz` | stack (extension `SCI`) and exposure-time map (`EXPTIME`), Rice-compressed |
| `<pn>_colour.jpg`, `_thumb.jpg`, `_field.jpg`, `<...>_<filter>.jpg` | previews |
| `spectra/<pn>_<frame>_2d.fits.fz` | rectified, wavelength-calibrated 2D spectrum with errors, sky not subtracted |
| `spectra/..._2d_skysub.fits.fz`, `..._2d_flux.fits.fz` | the same, sky-subtracted, and flux-calibrated |
| `spectra/..._1d.fits`, `..._1d_flux.fits` | spectra of the objects the pipeline extracted |
| `spectra/<pn>_<frame>.png` | quick-look plot |

`.fits.fz` files open in DS9 and astropy; `sw/fors/bin/funpack` unpacks them. The
compression of the images is lossy at 1/16 of the noise.

Intermediate pipeline products take about 5 GB per PN. They are deleted after each batch
of ten PNe (`[reduce]` in `config.toml`); the logs of every recipe run stay in
`data/reduced/<recipe>/<hash>/`.

## Database

`data/popiplan.sqlite`:

| Table | Content |
|---|---|
| `pn`, `pn_ident` | one row per PN: position, SIMBAD, MASH and Gaia data; all names |
| `pn_binary` | entries of the list of binary central stars that belong to a PN |
| `pn_number` | the catalogue number of each PN on the pages, given once and never changed |
| `frame` | selected raw science frames, one per chip, with class and PN |
| `programme` | titles and investigators |
| `assoc`, `assoc_file` | calibration tree of each frame, completeness |
| `file` | every file to download and its state |
| `job` | every recipe run and its outcome |
| `frame_status` | outcome of `images` and `spectra` for each frame, with the reason for a failure |
| `product` | what the site links to |
| `run_info` | the pipeline version of the last reduction, for the footer of the pages |

`popiplan status` prints a summary of these; `--all` gives it for the whole selection.

## Web site

`popiplan site` writes static HTML into `site/`: an index with a colour thumbnail per PN
(search, filter, sort) and one page per PN with the catalogue data, the images, the
spectra with their plots, and the list of raw frames with the outcome for each.
The page of a nebula names the catalogue in its browser tab as `title` under `[pages]` in
`config.toml`, and every page names the authors, `credit`, with the licence. The index has
the layout of Henri Boffin's site, where it is published: its menu bar, banner, heading and
footer are in `popiplan/templates/index.html`. The index lists the nebulae in order of right ascension, each
with its catalogue number; the page of a nebula shows the number too. A number is given
once and kept in the database (table `pn_number`). The nebulae of the first catalogue are
numbered in order of right ascension; a nebula added later gets the next free number, so
it stands in the list at its right ascension with a number from the end.

The pages hold no data. With `products_url` set, as it is in `config.toml`, every picture
and every file link is a full address under it, and `site/` is all there is to publish as
pages. With `products_url` empty, the pages reach the products through the link
`site/products`, for a site that is complete on one disk (`rsync -aL site/ host:path/`
copies it with the link followed). Outside Henri Boffin's site the index lacks its menu bar
and banner, which come from files of that site. `PUBLISHING.md` says where the pages and
the products of POPIPlaN are published and how to update them.

## What was tested

Ten PNe, chosen to cover both detector pairs, twelve filters, seven grisms, FORS1 and
FORS2, and POPIPlaN and other programmes: 324 chip frames, 3,339 files, 8.2 GB.

Run of 2026-12-16, from scratch, 8 recipes in parallel on a 24-core machine:

| Step | Result |
|---|---|
| `assoc` | 324 frames in about 4 minutes; 318 complete, 6 without a sky flat |
| `download` | 3,339 files, 8.2 GB, about 5 minutes |
| `images` | 4.4 minutes; 142 of 174 chip images reduced; 36 stacks and 9 colour images |
| `spectra` | 6.5 minutes; 150 of 150 chip frames reduced and flux-calibrated, 4 of them FORS1 |
| `phase3` | 178 spectra reduced by ESO belong to these frames |
| `site` | 9 PNe; 1.7 GB of products |

Checks made:

- **Astrometry.** All 142 chip images were tied to Gaia, with an rms of 0.01" to 0.07".
  Independently of the fit, centroids of Gaia stars (G = 15 to 18.5) measured in the 36
  finished stacks lie within 0.022" of their catalogue positions (median per stack), with a
  scatter of 0.01" to 0.05" per axis.
- **Chip scale.** In 14 of 17 sampled exposures the ratio of the sky levels of the two
  chips equals the ratio of their flat levels to within 2 %. The other three are fields
  with a nebula at the chip gap (NGC 6302, PM 1-23).
- **Images.** The nine colour images, three site pages and one quick-look plot were looked at.
- **Arc fits.** The rms of the pipeline's arc fit is 0.07 to 0.85 A for 145 frames. For five
  frames it is 2.1 to 2.7 A: all GRIS_1400V on the lower MIT chip in 2023. The site marks them.

Not checked: the flux calibration, the wavelength scale against sky lines or published
velocities, the quality of the extracted 1D spectra.

Failures: all 32 chip images of NGC 3132 (FORS1, engineering time, March 2007). The 142
chip images of the nine other PNe were all reduced.

- 13: the archive associates bias frames of the other chip only;
- 13: `fors_img_basic_science` stops, flat field and science frame differ in size;
- 6: the archive associates no sky flat.

So no FORS1 image has been reduced by these tools.

**Fresh clone, 2026-12-17.** A clone in a new directory, installed and run with the
commands under "Install" and "Run", gave the same outcome for every step, and its 967
product files have the same content as those of the first run (FITS data compared
numerically, pictures byte by byte). In that run the catalogue step failed: the CDS was
down and the Harvard SIMBAD mirror too busy, so its five tables were taken from the first
run. The step was then changed to ask the mirrors in turn and, run again, fetched the
same five tables.

**Dry run over the whole selection** (`popiplan assoc --all`, 2026-12-16, 23 minutes):
9,108 public frames; association complete for 8,962, incomplete for 141 (69 imaging
frames, 72 long-slit frames of 2017 to 2019), no answer for 5.
The full run needs 39,209 files, 109 GB compressed: 24 GB science frames and 85 GB
calibrations. Extrapolated from the test, not measured: about 40 GB of products and
about 5 hours of reduction.

## Known limits

- **Only imaging and long-slit are reduced.** Frames of MOS, MXU and PMOS are selected
  and downloaded when their mode is added to `modes`, and no more.
- **Images are not flux-calibrated.** POPIPlaN was observed in twilight and through cloud.
- **Sky subtraction.** The sky removed from an image is one number per exposure, a low
  percentile over the field. A nebula that fills the field biases it. In the spectra, the
  pipeline's global sky model takes nebular lines that fill the slit with it: use the 2D
  file without sky subtraction for those.
- **Flux calibration of spectra** uses the standard star the archive associates, taken on
  the upper chip; the lower chip gets the same response. Slit losses and clouds are not
  corrected.
- **Faint horizontal lines** in some images come from the raw frames (rows offset by a
  saturated star). They are not removed.
- **Cosmic rays** survive where only one of several exposures covers a pixel, and in all
  2D spectra (the pipeline does not clean long-slit frames).
- **Star cores** can lose flux in a stack of two exposures with very different seeing:
  the rejection tolerates a factor of two between them.
- **Frames not yet public** are used only for the programmes under `own_programmes`,
  from files downloaded by hand. This was tried with stand-in files, not with a real frame.
- **Platform.** Run on Ubuntu 22.04 only. The code avoids Linux-only calls, but macOS is untested.
- **Network.** `archive.eso.org`, `dataportal.eso.org` (frames), `ftp.eso.org` (kit),
  `gea.esac.esa.int` (Gaia), and SIMBAD and VizieR for the catalogues. For these two
  `config.toml` lists the CDS and its mirrors, and `popiplan catalogues` asks them in turn
  until one answers; a SIMBAD site that is too busy gets its queries as asynchronous jobs.
  On 2026-12-17 the CDS was down for the second day: SIMBAD came from `simbad.harvard.edu`,
  VizieR from `vizier.idia.ac.za`. If no site answers, the tables fetched earlier are kept.
  The addresses are in `config.toml`.

## Licence and credit

The code is under the MIT licence (`LICENSE`). The catalogue, that is the pages, the
database and the reduced images and spectra, is licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); credit it as Boffin, H.M.J. &
Vinther, J. The raw frames come from the ESO Science Archive Facility, and the footer of
the pages names the catalogues and lists that the tool draws on.
