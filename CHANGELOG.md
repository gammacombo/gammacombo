# Changelog
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/en/1.1.0/)
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 1.4.0 [Unreleased]

### Added
* The Matplotlib plots are compressed when they are saved, and can be saved as EPS
  (`gc_core.utils.save_figure`).
* CharmFitter combiner module, as the git submodule `charm-fitter`.
* `--fix-from-parfile <par1,par2,...>`: fix parameters to their values in the
  parameter file given with `--fix-parfile` (or, if not given, `--parfile`).
  Like `--fix`, given once it applies to all combinations.
* `--externalscan`, `--externallabel` and `--externalscanonly`: overlay scans
  read from external ROOT files (histograms `hCL` and, optionally, `hCLs`).
* `GammaComboEngine::setBatchScriptArgs()`: command line rerun by the batch jobs,
  for executables that strip their own options before building the engine.
* `GammaComboEngine::getCombinersIds()` and `GammaComboEngine::getPdfs()`.
* `PDF_Abs::loadExtParameters()` overload taking a `ParameterCache`.
* `Utils::makeTheoryVar(name, formula, pars)` overload, with title = name.
* Python package `gc_core` (`pip install -e .`), with the former
  `scripts/gc_mpl_tools.py` (`gc_core.mpl_tools`) and `scripts/pyfitres.py`
  (`gc_core.pyfitres`), and `gc_core.utils.load_gc_core_lib()`.
* Python (`gc_core.mpl_tools`): `read_external_scan`, option `labelpad` of
  `plot2d`, and extra lines and markers in the legends.
* Python (`gc_core.mpl_tools`): `text_logo` (generic multi-line logo).
* Python (`gc_core.mpl_tools`): option `despike` of `read_gc_scan` (off by default), to replace isolated outlying bins
  of 2D scans, e.g. failed fits, by the median of their neighbours.

### Changed
* ROOT 6.38 and Python 3.10 or newer are required. Freetype is no longer needed.
* `scripts/setup-env-cvmfs.sh` uses LCG 109, and no longer supports RHEL 8.
* Removed the class `RooMultiPdf`, which is now part of RooFit.
* Removed the deprecated `scripts/gc_mpl.py`.
* The default group logo (`--group`) is "CharmFitter" (was "GammaCombo").
* Setting constant a parameter that is not in the workspace is a warning (was an
  error).
* `Utils::makeTheoryVar` removes repeated spaces from the formula.
* Python: `lhcb_logo` is built on `text_logo`; `pos` is now the top-left corner of the logo (was the baseline of
  "LHCb"), and the font follows `text.usetex`.
* Python: `corr_plot` draws vector cells (no rasterised EPS), scales fonts and annotations to the cells, leaves NaN
  cells empty, and takes an optional `scale`.
* Python: `df_corr_to_latex` writes a siunitx `tabular` directly and no longer returns the dataframe, and writes
  undefined (NaN) correlations as `n/a`.
* Removed stateless classes `ColorBuilder`, `FitResultDump` and `TGraphTools`
* Moved `float` -> `double` for all variables except for the ones stored in
  `TTree`s and the ones that are `float` in ROOT (`Minuit` internally uses
  `double`).

### Fixed
* Const correctness of (most) class methods.
* Delete copy constructors and copy assignment operators for resource-managing
  classes.
* Headers are now self-sufficient.
* `--fix` given a single time applies to all combinations, as documented.
* Crash when an executable is run without arguments.
* 2D Prob scans ignore the fits that did not converge, which could give a
  spuriously low minimum.
* Parameter files with a parameter before the first solution give a clear error.
* `MethodPluginScan` built from a `PDF_Datasets` sets the workspace before using
  it.
* Python: `read_gc_scan` crash on file close, and wrong y axis for 2D scans with
  different numbers of bins in x and y.
* Python: `corr_plot` failed with pandas >= 3.0, where `DataFrame.values` can be
  read-only. It no longer modifies the input data frame.
* Python: the curves and contours of the scans reach the limits of the scan range, instead of stopping half a bin
  before them.
* Python: numerical noise around the minimum no longer makes a hole in the 2D contours at the best-fit point. The FCN
  is written at full precision to the parameter files.
* Python: `read_minimum` reads fit results with parameters held constant.
* Python: best-fit points outside the range of a 1D scan, or at its upper limit, no longer draw a straight line across
  the plot.
