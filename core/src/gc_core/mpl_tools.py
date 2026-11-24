import copy
import importlib
import itertools
import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import matplotlib
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np
import ROOT as r
from matplotlib import rcParams
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D
from matplotlib.offsetbox import AnnotationBbox, TextArea, VPacker
from scipy.interpolate import interp1d
from scipy.stats import chi2
from tabulate import tabulate

if TYPE_CHECKING:
    import pandas as pd

# Negative Delta chi2 values down to -NEGATIVE_DCHI2_TOL are considered numerical noise around the minimum (finite
# precision of the minimum FCN and of the float scan histogram) and clipped to zero in 2D plots, rather than being
# treated as points where the scan failed to converge
NEGATIVE_DCHI2_TOL = 1e-3


def load_interval(fname):
    if not os.path.exists(fname):
        raise RuntimeError("No such file", fname)
    # print('Loading configuration from file', fname)
    spec = importlib.util.spec_from_file_location("module", fname)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if hasattr(module, "intervals"):
        return module.intervals
    return None


def print_interval(fname, nsigma=1, floatfmt=[]):
    intervals = load_interval(fname)
    print_rows = []
    for cl, cfgs in intervals.items():
        ns = 0
        conf = 0
        if cl == "0.68":
            ns = 1
        elif cl == "0.95":
            ns = 2
        elif cl == "1.00":
            ns = 3
        else:
            continue

        if ns > nsigma:
            continue

        conf = f"{chi2.cdf(ns**2, 1):4.1%}"

        for sol in cfgs:
            print_rows.append(
                [
                    ns,
                    conf,
                    sol["central"],
                    sol["neg"],
                    sol["pos"],
                    sol["min"],
                    sol["max"],
                ]
            )

    print(
        tabulate(
            print_rows,
            headers=["nSig", "cl", "val", "-err", "+err", "min", "max"],
            floatfmt=floatfmt,
        )
    )


def read1dscan(
    h: r.TH1, bf: list[float], minnll: float
) -> tuple[np.ndarray, np.ndarray, None, list[float]]:
    """
    Convert a 1D GammaCombo chi2 scan histogram into a p-value curve

    Parameters
    ----------
    h
        Histogram of the minimum chi2 (hChi2min) at each scan point, evaluated at the bin centres
    bf
        Best-fit value of the scanned parameter (one entry)
    minnll
        Global minimum chi2, subtracted to obtain the Delta chi2

    Returns
    -------
    x, y, None, bf
        Where x are the scan points and y the corresponding p-values. The scan points are the bin
        centres, extended to the limits of the scan range (see `_extend_grid_to_edges`), with the best-fit point
        inserted at p = 1
    """
    assert len(bf) == 1

    x = np.array([h.GetBinCenter(b) for b in range(1, h.GetNbinsX() + 1)])
    y = np.array([h.GetBinContent(b) for b in range(1, h.GetNbinsX() + 1)])

    # extend the scan points (at the bin centres) to the limits of the scan range
    x, y = _extend_grid_to_edges(
        x, y, h.GetXaxis().GetXmin(), h.GetXaxis().GetXmax(), 0, minnll
    )

    # get chi2 as DeltaChi2
    y -= minnll
    # convert to p-value
    y = chi2.sf(y, 1)

    # insert the best fit
    assert len(x) == len(y)
    index = np.argmax(x > bf)
    x = np.insert(x, index, bf)
    y = np.insert(y, index, 1.0)

    return x, y, None, bf


def read2dscan(
    h: r.TH2, bf: list[float], minnll: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[float]]:
    """
    Convert a 2D GammaCombo chi2 scan histogram into a Delta chi2 grid

    Parameters
    ----------
    h
        Histogram of the minimum chi2 (hChi2min) at each scan point, evaluated at the bin centres
    bf
        Best-fit values of the two scanned parameters
    minnll
        Global minimum chi2, subtracted to obtain the Delta chi2

    Returns
    -------
    x, y, z, bf
        Where x and y are the meshgrid of the scan points and z the Delta chi2 on that grid, with
        shape (n_y, n_x). The grid of bin centres is extended along both axes to the limits of the scan range (see
        `_extend_grid_to_edges`), so that contours reach the boundaries of the scanned region
    """
    assert len(bf) == 2

    xcenters = np.array(
        [h.GetXaxis().GetBinCenter(b) for b in range(1, h.GetNbinsX() + 1)]
    )
    ycenters = np.array(
        [h.GetYaxis().GetBinCenter(b) for b in range(1, h.GetNbinsY() + 1)]
    )

    # get content of each bin
    entries = np.array(
        [
            h.GetBinContent(xbin + 1, ybin + 1)
            for xbin, ybin in itertools.product(
                range(h.GetNbinsX()), range(h.GetNbinsY())
            )
        ]
    )

    # convert to right format
    z = entries.reshape((h.GetNbinsX(), h.GetNbinsY())).T

    # The scan points sit at the bin centres, i.e. half a bin inside the scan range: extend the grid to the edges of
    # the histogram, so that the contours reach the limits of the scan range (e.g. physical boundaries like x12 = 0)
    xcenters, z = _extend_grid_to_edges(
        xcenters, z, h.GetXaxis().GetXmin(), h.GetXaxis().GetXmax(), 1, minnll
    )
    ycenters, z = _extend_grid_to_edges(
        ycenters, z, h.GetYaxis().GetXmin(), h.GetYaxis().GetXmax(), 0, minnll
    )

    x, y = np.meshgrid(xcenters, ycenters)
    z = z - minnll

    return x, y, z, bf


def read2dpar(scanfile, par):
    """
    Profiled value of a parameter at each point of a 2D scan, as saved with `--save-pars-2d`.

    Returns
    -------
    numpy array in the layout of the `z` of `read2dscan` (NaN where no fit result), or None if the scanner file has
    no `hPar_<par>`. The grid is extended to the scan-range limits as in `read2dscan`, repeating the outermost values
    """
    tf = r.TFile.Open(scanfile)
    h = tf.Get("hPar_" + par)
    if not h:
        tf.Close()
        return None
    vals = np.array(
        [
            [h.GetBinContent(i, j) for i in range(1, h.GetNbinsX() + 1)]
            for j in range(1, h.GetNbinsY() + 1)
        ]
    )
    xcenters = np.array(
        [h.GetXaxis().GetBinCenter(b) for b in range(1, h.GetNbinsX() + 1)]
    )
    ycenters = np.array(
        [h.GetYaxis().GetBinCenter(b) for b in range(1, h.GetNbinsY() + 1)]
    )
    # zfail=-inf: never extrapolate, repeat the outermost value (keeps e.g. the sign of a profiled r)
    _, vals = _extend_grid_to_edges(
        xcenters,
        vals,
        h.GetXaxis().GetXmin(),
        h.GetXaxis().GetXmax(),
        1,
        -np.inf,
        zfail=-np.inf,
    )
    _, vals = _extend_grid_to_edges(
        ycenters,
        vals,
        h.GetYaxis().GetXmin(),
        h.GetYaxis().GetXmax(),
        0,
        -np.inf,
        zfail=-np.inf,
    )
    tf.Close()
    return vals


def slice_at_y(x, y, z, y0, above=False):
    """
    Delta chi2 of a 2D scan along y = y0, interpolated between the grid rows.

    Parameters
    ----------
    above : extrapolate linearly from the two rows nearest y0 at y >= y0 (within a quarter bin) instead, for a cusp
        at y0 such as that of the profile of r at r = 0

    Returns
    -------
    (x, z) 1D arrays, without the points that failed to converge, or None if y0 is more than one bin outside the grid
    """
    ys = y[:, 0]
    dy = ys[1] - ys[0]
    if y0 < ys[0] - dy or y0 > ys[-1] + dy:
        return None
    xs, zs = [], []
    for k in range(z.shape[1]):
        col = z[:, k]
        ok = np.isfinite(col) & (col < 1e5)  # failed fits are left at 1e6 or DBL_MAX
        if above:
            ok &= ys >= y0 - dy / 4
        if ok.sum() < 2:
            continue
        xs.append(x[0, k])
        if above:
            (y1, y2), (z1, z2) = ys[ok][:2], col[ok][:2]
            zs.append(z1 + (z2 - z1) * (y0 - y1) / (y2 - y1))
        else:
            zs.append(np.interp(y0, ys[ok], col[ok]))
    return np.array(xs), np.array(zs)


def mask_negative_r(x, z, rprof, r0=None):
    """
    Replace the points of a 2D scan where the profiled r < 0 (the r -> -r, delta -> delta + pi mirror of a scan
    without `--pr`) by the r = 0 boundary value, where delta drops out.

    Parameters
    ----------
    x : x grid of the scan, as `z`
    z : delta chi2 of the scan
    rprof : profiled r at each point, as `z` (see `read2dpar`)
    r0 : (x, delta chi2) at r = 0, e.g. from `slice_at_y`; None removes the points

    Returns
    -------
    copy of `z`
    """
    z = z.copy()
    neg = rprof < 0
    if r0 is None:
        z[neg] = 1e9
    else:
        z[neg] = np.interp(x[neg], *r0, left=1e9, right=1e9)
    return z


def _extend_grid_to_edges(
    centers: np.ndarray,
    z: np.ndarray,
    lo: float,
    hi: float,
    axis: int,
    zmin: float,
    zfail: float = 1e5,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Add grid points at the scan-range limits `lo` and `hi` along `axis` of `z`, if the outermost points lie half a bin
    inside them (as is the case for scans evaluated at bin centres)

    The values at the new points are linearly extrapolated from the two outermost points. The nearest value is used
    instead where either of them did not converge (z >= zfail or non finite) or where the grid has a single point,
    and extrapolated values are not allowed to fall below the global minimum `zmin`. Each limit is extended
    independently: a limit that does not lie half a bin outside the outermost point is left untouched.

    Parameters
    ----------
    centers
        1D array of the (increasing, equally spaced) scan points along `axis`
    z
        Chi2 values at the scan points, with `len(centers)` entries along `axis`
    lo, hi
        Lower and upper limits of the scan range along `axis`
    axis
        Axis of `z` that corresponds to `centers`
    zmin
        Lower bound for the extrapolated values (the global chi2 minimum)
    zfail
        Values at or above this threshold flag scan points that did not converge

    Returns
    -------
    centers, z
        The inputs, with up to one extra point prepended and/or appended along `axis`
    """
    if len(centers) == 0:
        return centers, z
    half_bin = (hi - lo) / (2 * len(centers))
    tol = 1e-6 * half_bin

    def edge_values(i0: int, i1: int) -> np.ndarray:
        """Values at the new edge point, extrapolated from the outermost point `i0` and its neighbour `i1`"""
        z0 = np.take(z, i0, axis=axis)
        if len(centers) < 2:
            return z0
        z1 = np.take(z, i1, axis=axis)
        zext = np.maximum(z0 + 0.5 * (z0 - z1), zmin)
        valid = np.isfinite(z0) & np.isfinite(z1) & (z0 < zfail) & (z1 < zfail)
        return np.where(valid, zext, z0)

    if abs(centers[0] - lo - half_bin) < tol:
        centers = np.insert(centers, 0, lo)
        z = np.concatenate([np.expand_dims(edge_values(0, 1), axis), z], axis=axis)
    if abs(hi - centers[-1] - half_bin) < tol:
        n = z.shape[axis]
        centers = np.append(centers, hi)
        z = np.concatenate(
            [z, np.expand_dims(edge_values(n - 1, n - 2), axis)], axis=axis
        )

    return centers, z


def eval1DPoint(res, x):
    f = interp1d(res[0], res[1], kind="quadratic")
    return f(x)


def read_gc_scan(scanfile, parfile, pars):
    if not os.path.exists(scanfile):
        raise RuntimeError("No such file", scanfile)
    if not os.path.exists(parfile):
        raise RuntimeError("No such file", parfile)
    if len(pars) > 2:
        raise RuntimeError("Cannot pass more than two parameters", pars)

    # get best fit point
    bf = []
    minnll = None
    pf = open(parfile)
    ls = pf.readlines()
    # iterate pars first to keep the right order
    for var in pars:
        for l in ls:
            if "SOLUTION 1" in l:
                break  ## only read the first solution
            if l.startswith("### FCN"):
                minnll = float(l.split()[2].strip(","))
            if l.startswith(var + " "):
                bf.append(float(l.split()[1]))
    pf.close()

    if not len(bf) == len(pars):
        raise RuntimeError(
            "Did not find a best fit value for all the parameters passed",
            pars,
            "in",
            parfile,
        )

    # get chi2 distribution
    tf = r.TFile.Open(scanfile)
    h = tf.Get("hChi2min")
    if not h:
        tf.Close()
        raise RuntimeError("No 'hChi2min' found in", scanfile)
    # Detach from file so it survives tf.Close() (avoids a cppyy dealloc crash)
    h.SetDirectory(0)

    if h.InheritsFrom("TH2") and len(pars) == 2:
        res = read2dscan(h, bf, minnll)
    elif h.InheritsFrom("TH1"):
        res = read1dscan(h, bf, minnll)
    else:
        tf.Close()
        raise RuntimeError("hchi2min does not appear to be a TH1 or TH2")

    tf.Close()

    return res


def read_gc_plugin_scan(scanfile, bf):
    """
    Read the 1-CL curve of a merged 1D Plugin scan (its `hChi2min` is not filled)

    Parameters
    ----------
    scanfile : str
        The `*_Plugin_<par>.root` scanner file
    bf : list of float
        The best-fit point, e.g. from `read_gc_scan` of the Prob scan

    Returns
    -------
    tuple
        (x, y), with the best fit inserted at 1-CL = 1 as in `read1dscan`
    """
    if not os.path.exists(scanfile):
        raise FileNotFoundError(f"Cannot find scan file {scanfile}")
    tf = r.TFile.Open(scanfile)
    h = tf.Get("hCL")
    if not h:
        tf.Close()
        raise RuntimeError("No 'hCL' found in", scanfile)
    x = np.array([h.GetBinCenter(b) for b in range(1, h.GetNbinsX() + 1)])
    y = np.array([h.GetBinContent(b) for b in range(1, h.GetNbinsX() + 1)])
    tf.Close()

    index = np.argmax(x > bf[0])
    return np.insert(x, index, bf[0]), np.insert(y, index, 1.0)


def read_external_scan(
    rootfile: str, scanvar1: str | None = None, scanvar2: str | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, list[float] | None]:
    """
    Read an external scan from a ROOT file containing hCL histogram

    Parameters
    ----------
    rootfile
        Path to the ROOT file
    scanvar1
        Name of x-axis variable (for axis labels)
    scanvar2
        Name of y-axis variable (for axis labels)

    Returns
    -------
    x, y, z, bf
        Where bf is [bfx] for 1D or [bfx, bfy] for 2D (None if not found in the file). For 1D scans x are
        the scan points, y the p-values and z is None; for 2D scans x and y are the meshgrid of the scan points and z
        the chi2 (2 degrees of freedom) equivalent to the p-values. In both cases the bin centres are extended to the
        limits of the scan range (see `_extend_grid_to_edges`), extrapolating in chi2 rather than p-value space
    """
    if not os.path.exists(rootfile):
        raise FileNotFoundError(f"Cannot find external scan file {rootfile}")

    tf = r.TFile(rootfile)
    hCL = tf.Get("hCL")

    if hCL is None:
        raise RuntimeError(f"No hCL histogram found in {rootfile}")

    # Determine if 1D or 2D scan first
    is2D = hCL.InheritsFrom("TH2")

    # Try to read best-fit points
    bf = None
    bfX_obj = tf.Get("bestfit_x")

    if bfX_obj and hasattr(bfX_obj, "GetTitle"):
        try:
            bfX = float(bfX_obj.GetTitle())
            bf = [bfX]
            print(f"Found best-fit X: {bfX}")

            # Only try to read Y for 2D scans
            if is2D:
                bfY_obj = tf.Get("bestfit_y")
                if bfY_obj and hasattr(bfY_obj, "GetTitle"):
                    try:
                        bfY = float(bfY_obj.GetTitle())
                        bf.append(bfY)
                        print(f"Found best-fit Y: {bfY}")
                    except (ValueError, ReferenceError, TypeError) as e:
                        print(f"Warning: Could not read best-fit Y value: {e}")
        except (ValueError, ReferenceError, TypeError) as e:
            print(f"Warning: Could not read best-fit X value: {e}")
            bf = None
    else:
        print("Warning: No best-fit point found in external scan file")

    # Process histogram data
    if is2D:
        # 2D case
        xcenters = np.array(
            [hCL.GetXaxis().GetBinCenter(b) for b in range(1, hCL.GetNbinsX() + 1)]
        )
        ycenters = np.array(
            [hCL.GetYaxis().GetBinCenter(b) for b in range(1, hCL.GetNbinsY() + 1)]
        )

        # Get bin contents (already as p-values)
        entries = np.array(
            [
                hCL.GetBinContent(xbin + 1, ybin + 1)
                for xbin, ybin in itertools.product(
                    range(hCL.GetNbinsX()), range(hCL.GetNbinsY())
                )
            ]
        )

        z = entries.reshape((hCL.GetNbinsX(), hCL.GetNbinsY())).T

        # Convert p-value to chi2 for contour plotting
        z = chi2.isf(z, 2)  # inverse survival function

        # extend the scan points (at the bin centres) to the limits of the scan range
        xaxis, yaxis = hCL.GetXaxis(), hCL.GetYaxis()
        xcenters, z = _extend_grid_to_edges(
            xcenters, z, xaxis.GetXmin(), xaxis.GetXmax(), 1, 0.0
        )
        ycenters, z = _extend_grid_to_edges(
            ycenters, z, yaxis.GetXmin(), yaxis.GetXmax(), 0, 0.0
        )

        # Convert to meshgrid format
        x, y = np.meshgrid(xcenters, ycenters)

    elif hCL.InheritsFrom("TH1"):
        # 1D case
        x = np.array([hCL.GetBinCenter(b) for b in range(1, hCL.GetNbinsX() + 1)])
        y = np.array([hCL.GetBinContent(b) for b in range(1, hCL.GetNbinsX() + 1)])
        z = None

        # extend the scan points (at the bin centres) to the limits of the scan range, extrapolating in chi2 space
        x, y = _extend_grid_to_edges(
            x,
            chi2.isf(y, 1),
            hCL.GetXaxis().GetXmin(),
            hCL.GetXaxis().GetXmax(),
            0,
            0.0,
        )
        y = chi2.sf(y, 1)
    else:
        raise RuntimeError("hCL is not a TH1 or TH2")

    tf.Close()

    return x, y, z, bf


def getfnames(prefix, xpar, ypar=None):
    """
    For a given prefix and one or two parameter names find the scan file and the best-fit file

    Parameters
    ----------
    prefix : str
        The prefix for the scan which is normally the main file name followed by the combination name
        e.g. gamma_wa_scanner_hflav_moriond2024
    xpar : str
        The scan variable name. If `ypar` is provided this is the x-axis parameter
    ypar : str, optional
        The y-axis parameter

    Returns
    -------
    tuple of str
        A two element tuple of the scan file name and the best fit file name

    """

    if ypar is not None:
        fname = f"plots/scanner/{prefix}_{xpar}_{ypar}.root"
    else:
        fname = f"plots/scanner/{prefix}_{xpar}.root"

    bfname = (
        fname.replace("scanner/", "par/")
        .replace("_scanner", "")
        .replace(".root", ".dat")
    )

    if not os.path.exists(fname):
        raise FileNotFoundError(f"Cannot find scan file {fname}")

    if not os.path.exists(bfname):
        raise FileNotFoundError(f"Cannot find fit result file {bfname}")

    return fname, bfname


def print_cl(
    prefix: str, xpar: str, ypar: str | None = None, prob: bool = True
) -> None:
    """Print the CL for the given scan prefix and parameter.

    The CL interval file is named after the `prefix` with the `_scanner` token dropped.

    Args:
        prefix: `<run-basename>_scanner_<combinername>`
    """
    if ypar is not None:
        return

    pref = prefix.replace("_scanner", "")
    suff = "Prob" if prob else "Plugin"
    fname = f"plots/cl/clintervals_{pref}_{xpar}_{suff}.py"
    if not Path(fname).exists():
        return

    try:
        print_interval(fname, nsigma=1)
    except Exception:
        return


def get_scan_res(prefix, xpar, ypar=None):
    pars = [xpar]
    if ypar is not None:
        pars.append(ypar)

    fname, bfname = getfnames(prefix, xpar, ypar)

    header_str = prefix + " - " + xpar
    if ypar is not None:
        header_str += " , " + ypar

    print(header_str)
    print_cl(prefix, xpar, ypar)

    return read_gc_scan(fname, bfname, pars)


def_lopts_1d = [
    dict(c="steelblue"),
    dict(c="forestgreen"),
    dict(c="peru"),
    dict(c="hotpink"),
]

def_fopts_1d = [
    dict(fc="skyblue"),
    dict(fc="darkseagreen"),
    dict(fc="peru"),
    dict(fc="hotpink"),
]

def_mopts_1d = [
    dict(fmt="ko", ms=3),
    dict(fmt="b+", ms=3),
    dict(fmt="gx", ms=3),
    dict(fmt="r^", ms=3),
]

def_lopts_2d = [
    {"colors": ((0.09, 0.66, 0.91), (0.35, 0.33, 0.85)), "zorder": 1},
    {"colors": ((0.8, 0.6, 0.2), (0.6, 0.2, 0.0)), "zorder": 3},
    {"colors": ((0.84, 0.00, 0.99), (0.82, 0.04, 0.82)), "zorder": 5},
    {"colors": ((0.55, 0.28, 0.10), (0.60, 0.30, 0.10)), "zorder": 7},
    {"colors": ((0.0, 0.4, 0.0), (0.2, 0.4, 0.2)), "zorder": 9},
    # { 'colors' : ((0.90,0.20,0.20),(0.70,0.00,0.00))   , 'zorder': 7 },
    # { 'colors' : ((0.0,0.4,0.0)   ,(0.2,0.4,0.2)   )   , 'zorder': 9 }
]

def_fopts_2d = [
    {"colors": ("#bee7fd", "#d3e9ff"), "alpha": 0.9, "zorder": 0},
    {"colors": ((0.90, 0.78, 0.60), (0.99, 0.87, 0.71)), "alpha": 0.9, "zorder": 2},
    {"colors": ((0.96, 0.48, 1.00), (1.00, 0.60, 1.00)), "alpha": 0.9, "zorder": 4},
    {"colors": ("#d95f02", "#df823b"), "alpha": 0.9, "zorder": 6},
    {"colors": ((0.40, 1.00, 0.40), (0.40, 0.80, 0.40)), "alpha": 0.9, "zorder": 8},
]

def_mopts_2d = [
    {"marker": "o", "color": (0.09, 0.66, 0.91), "zorder": 10},
    {"marker": "o", "color": (0.8, 0.6, 0.2), "zorder": 11},
    {"marker": "o", "color": (0.84, 0.00, 0.99), "zorder": 12},
    {"marker": "o", "color": (0.90, 0.20, 0.20), "zorder": 13},
    {"marker": "o", "color": (0.0, 0.4, 0.0), "zorder": 14},
]

hflav_cols = {
    "b": (116, 112, 174),
    "r": (209, 53, 54),
    "g": (74, 155, 122),
    "p": (142, 81, 159),
    "y": (221, 173, 58),
    "lg": (117, 165, 57),
    "k": "k",
}

lhcb_cols = {
    "b": (94, 129, 185),
    "r": (203, 80, 68),
    "o": (231, 138, 104),
    "lb": (150, 186, 214),
    "y": (245, 169, 94),
    "g": (132, 181, 178),
    "p": (169, 124, 159),
    "db": (56, 81, 123),
    "dr": (138, 44, 34),
    "do": (190, 70, 35),
    "dlb": (76, 125, 167),
    "dy": (160, 84, 10),
    "dg": (82, 137, 133),
    "dp": (124, 81, 114),
    "k": "k",
}

lhcb_2d_cols = {
    # lighter to darker
    "b": [
        (114, 144, 193),
        (65, 103, 168),
    ],
    "r": [(227, 152, 144), (215, 108, 96), (203, 80, 68)],
    "o": [(244, 184, 163), (239, 153, 123), (233, 116, 76)],
    "lb": [(188, 211, 230), (159, 192, 219), (120, 167, 204)],
    "y": [
        (249, 201, 152),
        (245, 169, 94),
    ],
    "g": [
        (157, 196, 193),
        (132, 181, 178),
    ],
    "p": [
        (203, 176, 197),
        (186, 150, 178),
    ],
}


keys = hflav_cols.keys()

for key in keys:
    item = hflav_cols[key]
    if type(item) is not str:
        newval = tuple([float(v) / 255.0 for v in item])
        hflav_cols[key] = newval

keys = lhcb_cols.keys()

for key in keys:
    item = lhcb_cols[key]
    if type(item) is not str:
        newval = tuple([float(v) / 255.0 for v in item])
        lhcb_cols[key] = newval

keys = lhcb_2d_cols.keys()

for key in keys:
    items = lhcb_2d_cols[key]
    for i, item in enumerate(items):
        if type(item) is not str:
            newval = tuple([float(v) / 255.0 for v in item])
            lhcb_2d_cols[key][i] = newval

lhcb_ls = {
    "-": "-",
    "longdash": (0, (4, 4)),
    "shortdash": (0, (2, 2)),
    "dashdot": (0, (4, 2, 1, 2)),
    "dash2dots": (0, (4, 2, 1, 2, 1, 2)),
    "dash3dots": (0, (4, 2, 1, 2, 1, 2, 1, 2)),
    "dots": (0, (1, 1)),
}


def get_lopts(nscans, lopts, dim=1):
    defs = def_lopts_1d if dim == 1 else def_lopts_2d
    ret = lopts
    for i in range(len(lopts), nscans):
        if i < len(defs):
            ret.append(defs[i])
        else:
            raise RuntimeError(f"Can't find a default lopt for iscanner = {i}")
    return ret


def get_fopts(nscans, fopts, dim=1):
    defs = def_fopts_1d if dim == 1 else def_fopts_2d
    ret = fopts
    for i in range(len(fopts), nscans):
        if i < len(defs):
            ret.append(defs[i])
        else:
            raise RuntimeError(f"Can't find a default fopt for iscanner = {i}")
    return ret


def get_mopts(nscans, mopts, dim=1):
    defs = def_mopts_1d if dim == 1 else def_mopts_2d
    ret = mopts
    for i in range(len(mopts), nscans):
        if i < len(defs):
            ret.append(defs[i])
        else:
            raise RuntimeError(f"Can't find a default mopt for iscanner = {i}")
    return ret


def addLHCbLogo(ax, x=0.02, y=0.95, prelim=False):
    ax.text(
        x,
        y,
        "LHCb",
        transform=ax.transAxes,
        fontname="Times New Roman",
        fontsize=24,
        ha="left",
        va="top",
    )
    if prelim:
        ax.text(
            x,
            y - 0.08,
            "Preliminary",
            transform=ax.transAxes,
            fontname="Times New Roman",
            fontsize=14,
            ha="left",
            va="top",
        )


def addContoursLine(ax, x=0.01, y=0.01, nlevs=2, etc=False, cl2d=False):
    text = "contours hold"
    for lev in range(nlevs):
        if cl2d:
            fc = chi2.cdf((lev + 1) ** 2, 1)
        else:
            fc = chi2.cdf((lev + 1) ** 2, 2)
        text += rf" {fc * 100:4.1f}\%"
        if lev < nlevs - 1:
            text += ","
    if etc:
        text += " etc."
    ax.text(
        x,
        y,
        text,
        transform=ax.transAxes,
        ha="left",
        va="bottom",
        fontsize=13,
        fontname="Times New Roman",
        color="0.5",
    )


def plot1d(
    scanpoints,
    lopts=[],
    fopts=[],
    xtitle=None,
    legtitles=None,
    angle=False,
    ax=None,
    save=None,
    logo=False,
    prelim=False,
    legopts={},
    axes_origin=(0.12, 0.16),
    righttop_padding=(0.04, 0.05),
):
    """parameters
    scanpoints : 2D array-like
        - expect an array of (x,y) points for each scanner [ (x1,y1), (x2,y2), ... , (xn,yn) ]
    lopts : list of dict (default: None)
        - expect a list of dictionaries giving the line options for each scanner
    fopts : list of dict (default: None)
        - expect a list of dictionaries giving the fill options for each scanner
    axes_origin : tuple
        - Origin of the axes, as a fraction of the figure size.
          Needed to keep the space between the figure margin and the axis constant, for plots that need to appear side-by-side in papers.
    righttop_padding : tuple
        - Space to be left between the top and right axes and the margins of the figure, as a fraction of the figure size.
          Needed to keep the space between the figure margin and the axis constant, for plots that need to appear side-by-side in papers.
    """
    ax = ax or plt.gca()

    nscanners = len(scanpoints)
    fopts = get_fopts(nscanners, fopts, dim=1)
    lopts = get_lopts(nscanners, lopts, dim=1)

    # convert if angle
    if angle:
        scanpoints = [[np.degrees(x), y] for x, y in scanpoints]

    # do the fills first
    for i, (x, y) in enumerate(scanpoints):
        # plot the fill
        ax.fill_between(x, 0, y, **fopts[i])

    # overlay the lines
    for i, (x, y) in enumerate(scanpoints):
        # plot the line
        ax.plot(x, y, **lopts[i])

    # add legend
    leg_els = []
    if legtitles:
        for i, title in enumerate(legtitles):
            lopt = dict(**lopts[i])
            fopt = dict(**fopts[i])
            if "c" in lopt.keys():
                lopt["ec"] = lopt.pop("c")
            if "c" in fopt.keys():
                fopt["fc"] = fopt.pop("c")
            if "color" in lopt.keys():
                lopt["ec"] = lopt.pop("color")
            if "color" in fopt.keys():
                fopt["fc"] = fopt.pop("color")
            if "ec" in fopt.keys():
                fopt.pop("ec")
            if "fc" in lopt.keys():
                lopt.pop("fc")
            leg_opts = {**lopt, **fopt, **dict(label=title)}

            leg_els.append(patches.Patch(**leg_opts))

        # if 'prop' not in legopts:
        #     legopts['prop'] = {'family': 'Times New Roman'}
        ax.legend(handles=leg_els, **legopts)

    # style
    ax.set_ylim(0, 1)
    ax.autoscale(enable=True, axis="x", tight=True)

    # xaxis label
    if xtitle:
        ax.set_xlabel(xtitle)

    # yaxis label
    ax.set_ylabel("$p=1-CL$")

    # add logos
    if logo:
        addLHCbLogo(ax, prelim=prelim)

    if axes_origin and righttop_padding:
        ax.set_position(
            [
                axes_origin[0],
                axes_origin[1],
                1 - righttop_padding[0] - axes_origin[0],
                1 - righttop_padding[1] - axes_origin[1],
            ]
        )

    if save:
        fig = plt.gcf()
        fig.savefig(save)


def plot2d(
    scanpoints,
    lopts=[],
    fopts=[],
    mopts=[],
    title=[None, None],
    labelpad: tuple[float, float] | float = (4.0, 4.0),
    levels=1,
    legtitles=None,
    angle=[False, False],
    ax=None,
    save=None,
    bf=None,
    cl2d=False,
    logo=False,
    prelim=False,
    contourline=False,
    legopts={},
    axes_origin=(0.14, 0.16),
    righttop_padding=(0.04, 0.04),
):
    """parameters
    scanpoints : 2D array-like
        - expect an array of (x,y,z) points for each scanner [ (x1,y1,z1), (x2,y2,z2), ... , (xn,yn,zn) ]
    lopts : list of dict (default: None)
        - expect a list of dictionaries giving the line options for each scanner
    fopts : list of dict (default: None)
        - expect a list of dictionaries giving the fill options for each scanner
    title : list of str
        - must be two item list or tuple of [xtitle, ytitle]
    angle : list of bool
        - must be two item list or tuple of [xangle, yangle]
    legtitles : list of str
        - list of legend titles
    levels : int or list of int or list of float
        - if int then will plot this number of sigma contours at -2DLL=1,4,9,..,N**2
        - if list of int will plot this number of sigma contours as above
        - if list of float will plot this number containing the fraction
    axes_origin : tuple
        - Origin of the axes, as a fraction of the figure size.
          Needed to keep the space between the figure margin and the axis constant, for plots that need to appear side-by-side in papers.
    righttop_padding : tuple
        - Space to be left between the top and right axes and the margins of the figure, as a fraction of the figure size.
          Needed to keep the space between the figure margin and the axis constant, for plots that need to appear side-by-side in papers.
    """
    ax = plt.gca()

    # figure out the levels
    if type(levels) is int:
        levels = [lev + 1 for lev in range(levels)]
    if type(levels[0]) is int:
        levels = [lev**2 for lev in levels]
        if cl2d:
            levels = [chi2.ppf(chi2.cdf(lev, 1), 2) for lev in levels]
    else:
        levels = [chi2.ppf(lev, 2) for lev in levels]

    # # figure out frac contained
    # fc = [chi2.cdf(lev, 2) for lev in levels]

    nscanners = len(scanpoints)
    fopts = get_fopts(nscanners, fopts, dim=2)
    lopts = get_lopts(nscanners, lopts, dim=2)
    mopts = get_mopts(nscanners, mopts, dim=2)

    # convert if angle
    if angle[0]:
        scanpoints = [[np.degrees(x), y, z] for x, y, z in scanpoints]
        if bf is not None:
            for i, pt in enumerate(bf):
                if pt is not None:
                    bf[i] = [np.degrees(pt[0]), pt[1]]
    if angle[1]:
        scanpoints = [[x, np.degrees(y), z] for x, y, z in scanpoints]
        if bf is not None:
            for i, pt in enumerate(bf):
                if pt is not None:
                    bf[i] = [pt[0], np.degrees(pt[1])]

    # do the fills first
    for i, (x, y, z) in enumerate(scanpoints):
        # clip numerical noise around the minimum, otherwise it would punch a hole at the best-fit point
        z[(z < 0) & (z >= -NEGATIVE_DCHI2_TOL)] = 0.0
        # workaround to avoid that contours are drawn for points where the scanner failed to converge
        if np.any(z < 0):
            print(
                "WARNING: There are negative values in the likelihood scan. this implies that the scan failed to converge and the results could be unreliable"
            )
            z[z < 0] = 1e9

        # plot the fill
        ax.contourf(x, y, z, levels=[0] + levels, **fopts[i])

    # overlay the lines
    for i, (x, y, z) in enumerate(scanpoints):
        # plot the line
        ax.contour(x, y, z, levels=levels, **lopts[i])

    # add the best fit
    if bf is not None:
        for i, pt in enumerate(bf):
            if pt is not None and pt is not False:
                ax.plot(pt[0], pt[1], **mopts[i])

    # add legend
    leg_handles = []
    leg_labels = []
    if legtitles:
        for i, ltitle in enumerate(legtitles):
            lopt = dict(**lopts[i])
            fopt = dict(**fopts[i])
            mopt = dict(**mopts[i])
            if "linewidths" in lopt.keys():
                lw = lopt.pop("linewidths")
                if lw is not None:
                    lopt["linewidth"] = lw[0]
            if "linestyles" in lopt.keys():
                ls = lopt.pop("linestyles")
                if ls is not None:
                    lopt["linestyle"] = ls[0]
            lopt_for_line = copy.copy(lopt)
            if "colors" in lopt_for_line.keys():
                c = lopt_for_line.pop("colors")
                lopt_for_line["color"] = c[0]
            if "c" in lopt.keys():
                lopt["ec"] = lopt.pop("c")
            if "color" in lopt.keys():
                lopt["ec"] = lopt.pop("color")
            if "colors" in lopt.keys():
                c = lopt.pop("colors")
                lopt["ec"] = c[0]
            if "c" in fopt.keys():
                fopt["fc"] = fopt.pop("c")
            if "color" in fopt.keys():
                fopt["fc"] = fopt.pop("color")
            if "colors" in fopt.keys():
                c = fopt.pop("colors")
                fopt["fc"] = c[0]

            if ltitle is not None:
                leg_labels.append(ltitle)
                leg_opts = {**lopt, **fopt}
                leg_handle = ()
                if fopt:
                    leg_handle += (patches.Patch(**leg_opts),)
                elif lopt_for_line:
                    leg_handle += (Line2D([0], [0], **lopt_for_line),)
                if mopt:
                    leg_handle += (Line2D([0], [0], lw=0, **mopt),)
                leg_handles.append(leg_handle)

        # if 'prop' not in legopts:
        #     legopts['prop'] = {'family': 'Times New Roman'}
        ax.legend(leg_handles, leg_labels, **legopts)

    # style
    if title[0]:
        ax.set_xlabel(
            title[0], labelpad=labelpad if isinstance(labelpad, int) else labelpad[0]
        )
    if title[1]:
        ax.set_ylabel(title[1], labelpad=labelpad[1])

    # add logos
    if logo:
        addLHCbLogo(ax, prelim=prelim)
    if contourline:
        addContoursLine(ax, nlevs=len(levels), cl2d=cl2d)

    if axes_origin and righttop_padding:
        ax.set_position(
            [
                axes_origin[0],
                axes_origin[1],
                1 - righttop_padding[0] - axes_origin[0],
                1 - righttop_padding[1] - axes_origin[1],
            ]
        )

    if save:
        fig = plt.gcf()
        fig.savefig(save)


def text_logo(
    pos: tuple[float, float],
    lines: list[tuple[str, float]],
    *,
    ax: matplotlib.axes.Axes | None = None,
    box_alignment: tuple[float, float] = (0, 1),
) -> None:
    """Add a text logo at the specified position with given lines and font sizes.

    Args:
        pos: (x, y) position of the logo in axis coordinates (each in the interval [0, 1]).
        lines: List of (text, font size) pairs for each line.
        ax: Matplotlib Axes object to draw the logo on. Defaults to the current axes.
        box_alignment: Alignment of the text box relative to the position.
    """
    ax = ax or plt.gca()
    font = {"family": "Times New Roman", "weight": 400}
    props = dict(fc="none", ec="none", boxstyle="square,pad=0.1")

    children = [
        TextArea(
            text,
            textprops=dict(
                fontsize=fontsize, usetex=plt.rcParams["text.usetex"], **font
            ),
        )
        for text, fontsize in lines
    ]
    box = VPacker(children=children, align="left", sep=1)
    ab = AnnotationBbox(
        box,
        pos,
        xycoords="axes fraction",
        box_alignment=box_alignment,
        frameon=True,
        bboxprops=props,
    )
    ax.add_artist(ab)


def lhcb_logo(
    pos: tuple[float, float] = (0.02, 0.88),
    prelim: bool = False,
    date: str = "",
    ax: matplotlib.axes.Axes | None = None,
) -> None:
    lines = (
        [("LHCb", 28)]
        + ([("Preliminary", 14.7)] if prelim else [])
        + ([(date, 12.2)] if date else [])
    )
    text_logo(pos, lines, ax=ax)


def hflav_logo(subtitle, pos=[0.02, 0.98], ax=None, scale=1):
    ax = ax or plt.gca()

    xwidth = 0.22  # width of logo in units of axis
    yratio = 0.7  # relative height of y to xwidth (in axis units)
    ysub = 0.8  # relative size of subtitle to HFLAV title
    fontsize = 16  # font size of HFLAV bit
    fontsub = 0.7  # relative size of subtitle font
    font = {
        "family": "sans-serif",
        "style": "italic",
        "color": "white",
        "weight": 500,
        "size": scale * fontsize,
        "stretch": "condensed",
    }

    fraction = 1 - ysub / (1 + ysub)

    # black part with white HFLAV
    x = (pos[0], pos[0] + xwidth)
    y = (pos[1] - yratio * fraction * xwidth, pos[1])
    xc = (x[0] + x[1]) / 2
    yc = (y[0] + y[1]) / 2
    ax.fill(
        [x[0], x[1], x[1], x[0]],
        [y[0], y[0], y[1], y[1]],
        "k",
        ec="k",
        lw=0.5,
        transform=ax.transAxes,
        clip_on=False,
        zorder=100,
    )
    ax.text(
        xc,
        yc - 0.01,
        "HFLAV",
        fontdict=font,
        ha="center",
        va="center",
        transform=ax.transAxes,
        usetex=False,
        clip_on=False,
        zorder=110,
    )

    # white part with black subtitle
    y = (pos[1] - yratio * xwidth, pos[1] - yratio * fraction * xwidth)
    yc = (y[0] + y[1]) / 2
    font["color"] = "black"
    font["size"] *= fontsub
    ax.fill(
        [x[0], x[1], x[1], x[0]],
        [y[0], y[0], y[1], y[1]],
        "w",
        ec="k",
        lw=0.5,
        transform=ax.transAxes,
        clip_on=False,
        zorder=120,
    )
    ax.text(
        xc,
        yc - 0.005,
        subtitle,
        fontdict=font,
        ha="center",
        va="center",
        transform=ax.transAxes,
        usetex=False,
        clip_on=False,
        zorder=130,
    )


def corr_plot(
    df: "pd.DataFrame",
    savef: str | None = None,
    names: Sequence[str] | Literal["columns"] | None = None,
    scale: float | None = None,
) -> None:
    """Draw a correlation matrix as an annotated colour map.

    Only the upper triangle of `df` is read, and is mirrored onto the lower one. Cells with |rho| < 0.01 or NaN are left
    unannotated.

    Args:
        df: Square correlation matrix.
        savef: Output file name. A `.pdf` is also saved as `.png` and `.ps`. If None, the figure is not saved.
        names: Axis tick labels, in the order of the rows/columns of `df`; `"columns"` takes them from `df.columns`.
            The unit suffixes `\\,[^\\circ]` and `\\, [\\%]` are stripped. Required if `scale` is None.
        scale: Linear size of the canvas relative to the default matplotlib figure size (6.4 x 4.8 in).
            If None, it grows with the number of parameters as `max(len(names) / 12, 1)`.
    """
    if names == "columns":
        names = df.columns.values

    # copy: pandas >= 3.0 views are read-only
    corr = df.to_numpy(dtype=float, copy=True)

    # symmetrise
    for (j, i), value in np.ndenumerate(corr):
        if j > i:
            corr[j, i] = corr[i, j]

    # never shrink below the default canvas: the fonts scale with it and would become too small to read
    if scale is None:
        scale = max(len(names) / 12, 1)
    fig, ax = plt.subplots(figsize=(scale * 6.4, scale * 4.8))
    # vector cells rather than an image: the pgf backend (used with usetex) stores every image with an alpha channel,
    # which PostScript cannot express, so pdftops would turn the whole EPS page into a bitmap. NaN cells
    # (non-floating parameters) are left empty, showing the white background
    edges = np.arange(corr.shape[0] + 1) - 0.5
    im = ax.pcolormesh(
        edges, edges, np.ma.masked_invalid(corr), cmap="coolwarm", vmin=-1, vmax=1
    )
    ax.set_xlim(edges[0], edges[-1])
    ax.set_ylim(edges[-1], edges[0])  # first parameter at the top, as with imshow
    cb = fig.colorbar(
        im,
        ax=ax,
        format="${x:+3.1f}$",
        pad=0.03 / scale,
        aspect=15 * scale,
    )
    # the colour bar would be rasterised as an image as well
    cb.solids.set_rasterized(False)

    if names is not None:
        labels = [
            name.replace(r"\,[^\circ]", "").replace(r"\, [\%]", "") for name in names
        ]
        ax.set_xticks(np.arange(len(labels)))
        ax.set_xticklabels(labels)
        ax.set_yticks(np.arange(len(labels)))
        ax.set_yticklabels(labels)
        ax.tick_params(axis="x", labelrotation=45)
        ax.tick_params(direction="out")
        ax.minorticks_off()

    # tick labels grow with the canvas, so they keep the size relative to the plot that the style gives them
    def points(size):
        return FontProperties(size=size).get_size_in_points()

    tick_size = points(rcParams["xtick.labelsize"]) * scale
    ax.tick_params(labelsize=tick_size)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    # ... but well within a cell height, or neighbouring y labels would overlap and squeeze the matrix
    max_tick_size = (
        0.6 * ax.get_window_extent(renderer).height / corr.shape[0] * 72 / fig.dpi
    )
    tick_size = min(tick_size, max_tick_size)
    ax.tick_params(labelsize=tick_size)
    cb.ax.tick_params(labelsize=tick_size)
    title_ratio = points(rcParams["axes.labelsize"]) / points(
        rcParams["xtick.labelsize"]
    )
    cb.set_label("Correlation", size=tick_size * title_ratio)
    fig.canvas.draw()

    # size the annotations to fill the cells: measure the widest label at a reference size on the final layout
    # (after the tick labels and colour bar have taken their space), then rescale it to the cell size
    ref_size = 10
    probe = ax.text(0, 0, "$-0.00$", fontsize=ref_size, ha="center", va="center")
    text_bb = probe.get_window_extent(renderer)
    probe.remove()
    ax_bb = ax.get_window_extent(renderer)
    cell_w, cell_h = ax_bb.width / corr.shape[1], ax_bb.height / corr.shape[0]
    # leave a margin of ~25% horizontally and ~40% vertically
    annot_size = ref_size * min(
        0.75 * cell_w / text_bb.width, 0.6 * cell_h / text_bb.height
    )

    for (j, i), value in np.ndenumerate(corr):
        if not np.isnan(value) and abs(value) >= 0.01:
            ax.text(
                i, j, f"${value:+.2f}$", ha="center", va="center", fontsize=annot_size
            )

    if savef is not None:
        fig.savefig(savef)
        if ".pdf" in savef:
            for ext in [".png", ".ps"]:
                fig.savefig(savef.replace(".pdf", ext))


class plotter:
    def __init__(
        self,
        dim=1,
        save=None,
        xtitle=None,
        ytitle=None,
        xangle=False,
        yangle=False,
        xrange=None,
        yrange=None,
        logo="l",
        legpos=None,
        legfill=False,
        cls=None,
    ):
        self.dim = dim
        self.save = save
        self.xtitle = xtitle
        self.ytitle = ytitle
        self.xangle = xangle
        self.yangle = yangle
        self.xrange = xrange
        self.yrange = yrange
        self.logo = logo
        self.legpos = legpos
        self.legfill = legfill
        self.cls = cls

        self.scanpoints = []
        self.bfs = []
        self.legtitles = []
        self.lopts = []
        self.fopts = []
        self.mopts = []

    def add_scan(self, scanname, pars, label, bf=False, col=None, hatch=None, lw=None):
        if scanname is not None:
            print("FIXME: args should not visible here")
            # x, y, z, pt = get_scan_res(f"{args.prefix}{scanname}", *pars)
            x = y = z = np.empty((2, 2)) * np.nan  # tricks a fake
            pt = None
        else:
            x = y = z = np.empty((2, 2)) * np.nan  # tricks a fake
            pt = None

        # best fit point
        if bf:
            self.bfs.append(pt)
        else:
            self.bfs.append(None)

        # scan points
        if self.dim == 1:
            self.scanpoints.append([x, y])
        elif self.dim == 2:
            self.scanpoints.append([x, y, z])

        # label
        self.legtitles.append(label)

        # 1d opts
        if self.dim == 1:
            self.lopts.append(dict(c=hflav_cols[col], lw=lw))
            self.fopts.append(dict(ec=hflav_cols[col], fc="none", hatch=hatch))

        # 2d opts
        # elif self.dim==2:
        # self.mopts.append(

    def plot(self):
        legopts = {}

        if self.logo == "l" and self.legpos == "l":
            legopts = dict(
                bbox_to_anchor=(
                    0,
                    0.83 - 0.07 * len(self.scanpoints),
                    0.2,
                    0.07 * len(self.scanpoints),
                ),
                loc="upper left",
            )
        elif self.logo == "r" and self.legpos == "r":
            legopts = dict(
                bbox_to_anchor=(
                    0.8,
                    0.83 - 0.07 * len(self.scanpoints),
                    0.2,
                    0.07 * len(self.scanpoints),
                ),
                loc="upper right",
                fontsize=12,
            )
        elif self.logo == "l" and self.legpos == "r":
            legopts = dict(
                bbox_to_anchor=(
                    0.8,
                    1 - 0.07 * len(self.scanpoints),
                    0.2,
                    0.07 * len(self.scanpoints),
                ),
                loc="upper right",
                fontsize=12,
            )
        elif self.logo == "r" and self.legpos == "l":
            legopts = dict(
                bbox_to_anchor=(
                    0,
                    1 - 0.07 * len(self.scanpoints),
                    0.2,
                    0.07 * len(self.scanpoints),
                ),
                loc="upper left",
                fontsize=12,
            )
        elif self.legpos == "bl":
            legopts = dict(
                bbox_to_anchor=(0, 0, 0.2, 0.07 * len(self.scanpoints)),
                loc="lower left",
                fontsize=12,
            )

        if self.legfill:
            legopts["frameon"] = True
            legopts["framealpha"] = 0.8
            legopts["facecolor"] = "w"
            legopts["edgecolor"] = "0.7"
            legopts["borderpad"] = 0.3

        fig, ax = plt.subplots()
        if self.dim == 1:
            plot1d(
                self.scanpoints,
                self.lopts,
                self.fopts,
                xtitle=self.xtitle,
                legtitles=self.legtitles,
                angle=self.xangle,
                ax=ax,
                legopts=legopts,
            )
        elif self.dim == 2:
            plot2d(
                self.scanpoints,
                self.lopts,
                self.fopts,
                self.mopts,
                title=[self.xtitle, self.ytitle],
                levels=2,
                legtitles=self.legtitles,
                angle=[self.xangle, self.yangle],
                ax=ax,
                bf=self.bfs,
                cl2d=True,
                legopts=legopts,
            )

        if self.logo == "l":
            hflav_logo("Moriond 2024", ax=ax)
        else:
            hflav_logo("Moriond 2024", ax=ax, pos=[0.76, 0.98])

        # limits
        if self.xrange is not None:
            ax.set_xlim(*self.xrange)
        if self.yrange is not None:
            ax.set_ylim(*self.yrange)

        # axis labels
        ax.set_xlabel(ax.get_xlabel(), loc="right")
        if self.dim == 1:
            ax.set_ylabel("$1-CL$", loc="top")
        elif self.dim == 2:
            ax.set_ylabel(ax.get_ylabel(), loc="top")

        # CL lines
        if self.cls is not None:
            ax.axhline(chi2.sf(1, 1), c="k", ls=":", lw=1)
            ax.axhline(chi2.sf(4, 1), c="k", ls=":", lw=1)
            if self.cls == "l":
                ax.text(
                    0.02,
                    0.32,
                    r"$68.3\%$",
                    ha="left",
                    va="bottom",
                    transform=ax.transAxes,
                    fontsize=16,
                )
                ax.text(
                    0.02,
                    0.05,
                    r"$95.4\%$",
                    ha="left",
                    va="bottom",
                    transform=ax.transAxes,
                    fontsize=16,
                )
            elif self.cls == "r":
                ax.text(
                    0.98,
                    0.32,
                    r"$68.3\%$",
                    ha="right",
                    va="bottom",
                    transform=ax.transAxes,
                    fontsize=16,
                )
                ax.text(
                    0.98,
                    0.05,
                    r"$95.4\%$",
                    ha="right",
                    va="bottom",
                    transform=ax.transAxes,
                    fontsize=16,
                )

        fig.savefig(self.save)
        fig.savefig(self.save.replace("pdf", "png"))


def read_par_from_dat(dat_path: str, par: str) -> tuple[float, float, float] | None:
    """
    Read the central value and asymmetric errors for one parameter from a result .dat file.

    Reads the first (global-minimum) solution only. Unlike read_gc_scan this also returns the errors.

    :param dat_path: Path to the ParameterCache result .dat file (not a *_start.dat file)
    :param par: Parameter name to look up, e.g. 'g'

    :returns: (central, neg_err, pos_err), or None if the file or parameter is missing
    """
    if not os.path.exists(dat_path):
        print(f"WARNING: .dat file not found: {dat_path}")
        return None
    in_solution = False
    with open(dat_path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("----- SOLUTION"):
                if in_solution:
                    break  # only the first (global-minimum) solution
                in_solution = True
                continue
            if not in_solution or not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) >= 4 and parts[0] == par:
                return float(parts[1]), abs(float(parts[2])), float(parts[3])
    print(f"WARNING: Parameter '{par}' not found in {dat_path}")
    return None
