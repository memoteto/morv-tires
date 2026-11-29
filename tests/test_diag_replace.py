"""Temporary diagnostic: how os.replace behaves under overlap on this platform; never merged."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path


class ReplaceDiag(unittest.TestCase):
    def test_diag(self):
        d = Path(tempfile.mkdtemp())
        target = d / "t.csv"
        target.write_bytes(b"old")
        out = {}
        # A: two threads released together replace distinct files onto one target
        errs = []
        for rnd in range(300):
            bar = threading.Barrier(2)
            parts = [d / f"p{rnd}-{i}" for i in range(2)]
            for p in parts:
                p.write_bytes(b"x" * 1000)

            def go(p):
                bar.wait()
                try:
                    os.replace(p, target)
                except OSError as e:
                    errs.append(type(e).__name__)
            ts = [threading.Thread(target=go, args=(p,)) for p in parts]
            [t.start() for t in ts]
            [t.join() for t in ts]
            for p in parts:
                p.unlink(missing_ok=True)
        out["A_simultaneous_replace_errors_of_600"] = len(errs)
        # B: sequential replaces, no overlap
        errs = 0
        for rnd in range(300):
            p = d / f"s{rnd}"
            p.write_bytes(b"y" * 1000)
            try:
                os.replace(p, target)
            except OSError:
                errs += 1
        out["B_sequential_errors_of_300"] = errs
        # C: target held open for reading by another handle (default Python open)
        p = d / "c"
        p.write_bytes(b"z")
        with open(target, "rb"):
            try:
                os.replace(p, target)
                out["C_open_reader"] = "replaced"
            except OSError as e:
                out["C_open_reader"] = type(e).__name__
        print("DIAG", sys.platform, out, flush=True)
