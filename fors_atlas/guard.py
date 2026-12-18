"""Keeps an error in one part of a reduction step from ending the step."""
import traceback
from contextlib import contextmanager

from .db import now, set_status

# Errors in a row after which the step stops: by then the cause is taken to lie outside the data of one
# PN (disk full, pipeline gone), and going on would only spread the status "error".
IN_A_ROW = 20


class Guard:
    """Records an error of the tool's own code in a part of a step and lets the step go on.

    A unit is the work on one frame or one PN after the recipes. Its database changes are undone, the
    files it added are removed, and its frames get the status "error", which the next call of the step
    takes up again. A batch is the planning and the recipes for several PNe: after an error there, the
    frames it had not finished keep the status they had and are taken up again likewise.
    """

    def __init__(self, cfg, con, step):
        self.cfg, self.con, self.step = cfg, con, step
        self.log = cfg.data / "errors.log"
        self.errors = 0
        self.in_a_row = 0

    def _record(self, label, dp_ids, exc):
        text = f"{type(exc).__name__}: {exc}"
        for dp_id in dp_ids:
            set_status(self.con, dp_id, self.step, "error", f"{label}: {self.cfg.below_data(text)}")
        self.con.commit()
        with open(self.log, "a") as log:
            log.write(f"{now()} {self.step}: {label}\n{''.join(traceback.format_exception(exc))}\n")
        print(f"  ERROR in {label}: {text[:300]}")
        self.errors += 1
        self.in_a_row += 1
        if self.in_a_row >= IN_A_ROW:
            raise SystemExit(f"{self.step} stopped after {IN_A_ROW} errors in a row, the last in {label}: {text[:300]}")

    @contextmanager
    def unit(self, label, dp_ids, folder, pattern):
        """The files the unit writes are those in folder that match pattern."""
        # what the step did before this unit must survive the undoing of the unit
        self.con.commit()
        before = set(folder.glob(pattern))
        try:
            yield
        except Exception as exc:
            self.con.rollback()
            for path in set(folder.glob(pattern)) - before:
                path.unlink()
            self._record(label, dp_ids, exc)
        else:
            self.con.commit()
            self.in_a_row = 0

    @contextmanager
    def batch(self, label):
        try:
            yield
        except Exception as exc:
            self.con.rollback()
            self._record(label, [], exc)
