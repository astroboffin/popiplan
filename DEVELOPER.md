# popiplan: maintenance and troubleshooting

For whoever keeps the tool running after the first version. The `README.md` says what the
tool does and how to install and run it; this file says how to update it when there is new
information, where to change things, and what to do when a step fails. The table
"Documentation" in the README sets the two side by side.

## How it hangs together

`popiplan <step>` runs one step. The steps share two things: the files under `data/`
and the database `data/popiplan.sqlite`. Every step records what it has done there, so
each can be run again at any time.

The diagram and the table say the same thing. The diagram adds where each step stores
its results and what an outage of each outside service stops.

![What each step needs from outside, what a call of it does, and where it stores](docs/architecture.svg)

| Step | Needs from outside | Does again on every call | Remembers |
|---|---|---|---|
| `frames` | ESO archive | fetches all frame lists | nothing |
| `catalogues` | SIMBAD, VizieR, the binary list | fetches all tables | nothing |
| `match` | nothing | ties frames and binary entries to PNe | reduction results |
| `assoc` | ESO archive | only frames without a calibration list | the list per frame |
| `download` | ESO archive | only files not stored intact | every file |
| `images` | Gaia archive, the pipeline | only PNe with an unhandled frame | per PN |
| `spectra` | the pipeline | only unhandled frames | per frame |
| `phase3` | ESO archive, once | matches ESO's spectra to the frames | ESO's list |
| `site` | nothing | writes all pages | nothing |

Four rules follow from this and make maintenance safe:

- **A step never redoes finished work unasked.** `--retry` makes `images` and `spectra`
  reduce again, including what failed or was skipped. Without it they take up the frames
  that are not handled yet, `waiting` or in `error`. `--pn NAME` limits the steps from
  `assoc` on to one PN.
- **An error in the tool's own code costs one frame or one PN, not the step.** The frames
  concerned get the status `error`, the traceback goes to `data/errors.log`, the step goes
  on and ends with exit code 1. After 20 such errors in a row it stops.
- **`match` can always be run again.** It rewrites the tables of PNe, frames and binary
  entries from the stored lists and leaves the outcome of the reduction and the products
  alone.
- **A table from outside is replaced only when it arrived complete.** If a service is
  down, the earlier table stays and the step says so in one line.

## Updating when there is new information

Run the commands in the project directory. `F` stands for `.venv/bin/popiplan`.

**New observations are in the archive, or frames have become public**

    F frames && F match && F assoc && F download && F images && F spectra && F site

Only the new frames are downloaded and reduced. A PN with a new image is stacked again as
a whole. To refresh the links to spectra reduced by ESO as well, delete
`data/cache/phase3_spectra.csv` first and add `F phase3` before `F site`.

**A nebula is missing because SIMBAD does not type it as PN**

Add its SIMBAD identifier to `extra_objects` in `config.toml`, for example
`extra_objects = ["V* V4334 Sgr"]`, then

    F catalogues && F match

and continue with `assoc`, `download` and the reduction as above.

**Frames of your own programme that are not public yet**

Add the programme to `own_programmes` in `config.toml`. `F status` then lists the files
and the folder under `data/raw` where each belongs. Download them with your own archive
login, put them there, and run `F assoc`, `F download` and the reduction. The tool uses
no login.

**SIMBAD, MASH, the central-star table or the binary list has changed**

    F catalogues && F match && F site

No reduction is needed: these only change what the pages say and, for the binary list,
the tag and the filter on the index.

**Frames where a PN is in the field but was not the target**

They are found but left out. Add `"position_only"` (and `"crowded"` for galaxy fields) to
`classes` in `config.toml`, then `F match` and the steps after it. Expect many frames
that have nothing to do with the nebula.

**One nebula needs to be reduced again**

    F images --pn "NGC 6302" --retry
    F spectra --pn "NGC 6302" --retry
    F site

Any SIMBAD name or the PN G number works for `--pn`.

**The Gaia reference stars of a nebula should be fetched again**

Delete `data/cache/gaia/<name of the PN page>_*.csv` and reduce its images again with
`--retry`.

**Putting the site on a web server**

The pages take a few MB and the products tens of GB, so they are published in different
places. `products_url` under `[pages]` in `config.toml` is the address of the products, and
the pages point there. Publish `site/` as the pages and `data/products/` at that address,
and update both after a new reduction, because the pages link to the product files by
name. `PUBLISHING.md` has the places and the commands for POPIPlaN.

For a site that is complete on one disk, set `products_url` to an empty text. Then
`site/products` is a link to `data/products`; copy with the link followed
(`rsync -aL site/ host:path/`), or pack with `tar -chzf site.tar.gz site`.

## Where to change things

| To change | Look in |
|---|---|
| Which frames belong to which PN; the radii of 8', 4' and 2' | `match.py` (the rules are in its first lines) |
| Addresses of the services and their mirrors | `config.toml`, sections `archive` and `catalogues` |
| Name of the catalogue on the PN pages; authors named with the licence; address of the products | `config.toml`, section `pages` |
| Recipes and their parameters, images | `images.py` |
| Astrometry against Gaia | `astrometry.py` |
| Stacking, sky level, cosmic-ray rejection | `stack.py` |
| Colours, stretch, size of the cut-out | `colour.py` |
| Recipes and their parameters, spectra | `spectra.py`; the plot is in `quicklook.py` |
| What happens when the tool's own code fails on a frame or a PN | `guard.py` |
| What a PN page says | `website.py` (`facts_of`, `binary_facts`) and `templates/pn.html` |
| The index: heading, menu bar, banner and footer (those of Henri Boffin's site), columns, tags, filters, sort orders | `templates/index.html`, `static/index.js`, `static/style.css` |
| The binary list: which of its tables count, and as what | `binaries.py` (`SECTIONS`, `LEFT_OUT`) |

After a change to the reduction, reduce the affected PNe again with `--retry`; after a
change to pages or style, `F site` is enough.

**Adding a catalogue.** `binaries.py` is the model: a function that fetches the table and
writes it to `data/cache` as CSV, called from `fetch_catalogues` in `catalogues.py`; a
function in `match.py` that ties its rows to the PNe; a table of its own in `db.py`; and
the lines for the page in `website.py`.

**Changing the database.** The tables are created when they do not exist, so a new
*table* appears by itself in an existing database, but a new *column* in an existing
table does not. Either put new information into a table of its own, as `pn_binary` does,
or add the column to the existing database by hand with `ALTER TABLE`. Do not delete the
database: it holds the outcome of the reduction.

**When the binary list changes its layout.** The step stops with "no table found" and
keeps the earlier list. The page is read in `binaries.py`: the tables are told apart by
the bold title that stands before each, and the columns by their headings. If the author
provides a data file, replace `entries_of` by a reader of that file and keep the keys of
the dictionaries it returns.

## Upgrading

**A new version of the FORS pipeline**

1. Set the kit name in `install/install_fors_kit.sh` and `PIPELINE_VERSION` in `check.py`.
2. Remove `sw/fors`: ESO's installer refuses a folder that holds an earlier installation.
3. Run `install/install_fors_kit.sh`, then `install/check.sh`.
4. Reduce the ten test PNe again with `--retry` and compare `F status` with the numbers
   under "Testing a change". Recipe parameters and product names can change between
   versions.

**Newer Python libraries**

    uv lock --upgrade && uv sync

Then test as below and commit `uv.lock`. The lock file is what makes another
installation get the versions that were tested.

**Moving the installation.** `data/` can be moved or copied as it is; the database holds
no absolute paths. `.venv` and `sw/fors` remember the directory they were made in and
have to be made again in the new place.

## Troubleshooting

`F status` is the first thing to look at: it lists what is selected, what is missing and,
for each step, the reasons for failures with their counts.

**Where the details are**

- Every pipeline job has a folder `data/reduced/<recipe>/<key>/` with `esorex.log`, the
  input list `input.sof` and `job.json`. The folder of the job of a science frame:

      sqlite3 data/popiplan.sqlite "select recipe, status, outdir from job where label = 'FORS2.2011-10-29T07:12:10.123'"

- The outcome of every frame:

      sqlite3 data/popiplan.sqlite "select p.name, f.dp_id, s.step, s.status, s.message
        from frame_status s join frame f using(dp_id) join pn p using(pn_id) where s.status != 'ok'"

- To look at the images and tables a job made, set `keep_intermediate = true` in
  `config.toml` and reduce that PN again: otherwise they are deleted after each batch.

- Errors of the tool's own code, each with the frame or PN and the traceback, are in
  `data/errors.log`.

**Messages and what they mean**

| Message | Cause | What to do |
|---|---|---|
| `catalogues: SIMBAD: no site answered (...)` | SIMBAD is down or overloaded at every site | Nothing is lost: the earlier tables stay. Run the step again later. A new installation needs the tables once; they can be copied from another installation's `data/cache`. |
| `no table found at ...` | the binary list page has changed | see "When the binary list changes its layout" |
| `the database does not say which pipeline version reduced the data` | `site` was run on a database whose reduction steps ran with an earlier version of the tool | run `F spectra` once where the pipeline is installed; it records the version even when nothing is left to reduce |
| `no FORS pipeline in ...` | the pipeline is not built, or `pipeline` in `config.toml` points elsewhere | `install/install_fors_kit.sh`, then `install/check.sh` |
| `configure: error: No LIBCURL available` in the build | the curl development files are missing | install them (`libcurl-devel` on Red Hat and Fedora, `libcurl4-openssl-dev` on Ubuntu), remove `sw/fors`, build again |
| `CPL header files found ... Will not continue` in the build | an earlier build is in `sw/fors` | remove `sw/fors`, build again |
| `N files are not public` | frames of `own_programmes` that are not on disk | put the files where `F status` says |
| `N files failed; run the step again` | the archive did not deliver | `F download` again; it fetches only what is missing |
| frame status `waiting` | the frame or its calibration list is not there yet | `F assoc`, `F download`, then the reduction again |
| `skipped: the archive associates no sky flat` and similar | the archive's calibration list for the frame is incomplete | nothing in the tool; the frame cannot be reduced with what the archive associates |
| `fors_img_basic_science: Input data do not match` | flat field and science frame differ in size | the same: seen with FORS1 imaging of 2007 |
| `astrometry from the header only` | too few stars matched Gaia | the stack of that PN may be offset; look at the image |
| `database is locked` | two steps wrote at the same moment for too long | run the step again; do not run `images` and `spectra` at the same time |
| frame status `error`, and `N error(s) of the tool itself` at the end of a step | the tool's own code failed on that frame or PN, for example on a header value it did not expect | read the traceback in `data/errors.log`; once the cause is corrected, the step run again takes these frames up without `--retry` |
| frame status `error` that names `gea.esac.esa.int` | the Gaia archive did not answer | run `F images` again later; these PNe are taken up again |
| `stopped after 20 errors in a row` | the cause is probably not in the data: disk full, the Gaia archive down, the pipeline gone | remove the cause and run the step again |
| `not yet handled N` in `F status` | the step has not reached these frames: it has not run, was interrupted, or met an error while planning their PNe | run the step again |
| `differs` in `install/check.sh` | a library version is not the tested one | usually harmless; `uv sync` restores the tested versions |

**Python version.** `uv sync` takes the newest Python it is allowed, which may be newer
than the tested 3.12. `uv sync --python 3.12` gives the tested one.

## Testing a change

The list `targets` in `config.toml` holds ten test PNe that cover both detector pairs,
twelve filters, seven grisms, FORS1 and FORS2. With an empty `data/` they take about half
an hour and 20 GB. After `F images --retry` and `F spectra --retry` on them, `F status`
should give:

    images: failed 13, ok 142, skipped 19
    spectra: ok 150
    products: colour 9, eso_phase3 178, field 9, image 36, preview 36, spectrum_1d 134,
              spectrum_1d_flux 134, spectrum_2d 150, spectrum_2d_flux 150,
              spectrum_2d_skysub 150, spectrum_plot 150, thumb 9

The 32 images that fail or are skipped are all of NGC 3132. A reduction with the same
versions gives products with identical content, so a change that should not alter the
data can be checked by comparing the FITS arrays before and after.

`uvx pyflakes popiplan` finds unused and undefined names. There are no automatic tests
in the repository: the pages were tested by driving them in a browser by hand-written
scripts that are not part of it.

## Weak points to know about

- **FORS1 imaging has not worked yet.** The only FORS1 imaging target of the test set
  fails entirely, for reasons in the archive's calibration lists.
- **When the Gaia archive is down, the PNe of the image step end in `error`.** After 20
  in a row the step stops. A later call takes them up again.
- **The list of spectra reduced by ESO is fetched once.** Delete
  `data/cache/phase3_spectra.csv` to refresh it.
- **SIMBAD objects without coordinates have no identifiers in the table.** There were 65
  in December 2026. They cannot be tied to frames anyway.
- **A PN that SIMBAD renames gets a new page.** Pages are named after the SIMBAD name. If
  it changes, `match` creates a new PN, while the products stay with the old one. This has
  not happened yet and was not tried; reducing the PN again with `--retry` under its new
  name should move it.
- **The install script cannot be run twice.** After a failed build `sw/fors` has to be
  removed by hand.
- **macOS has not been tried.**
