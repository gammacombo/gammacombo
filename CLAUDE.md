# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

This checkout is the `charm-fitter` branch of [GammaCombo](https://gammacombo.github.io), an LHCb C++/RooFit
framework for combining measurements into frequentist confidence intervals (Plugin method + Prob/Berger-Boos
scans). On this branch, GammaCombo's generic `core` library hosts a specific physics analysis: **CharmFitter**, a
global fit of charm-quark mixing and CP-violation measurements (see `charm-fitter/README.md` for the physics
references).

The repo has two halves that build together:
- `core/` — the generic GammaCombo engine and base classes (fitting, scanning, plotting, PDF base classes). This
  is shared, reusable framework code.
- `charm-fitter/` — the CharmFitter "combiner module": PDFs and parameters for the specific charm measurements
  being combined, plus Python plotting/averaging scripts and configs. `tutorial/` is a second, minimal combiner
  module kept as a reference example of the same layout.

`charm-fitter/` is a git submodule of the public GitHub repository `tpajero/charm-fitter`. The commit recorded here is
usually older than what is checked out, and CI ignores it (see "Tests / CI"): check what's actually in `charm-fitter/`
before relying on its contents.

**Where development happens:**
- Core: on GitHub (`gammacombo/gammacombo`; CharmFitter work goes into the `charm-fitter` branch, not `master`). The GitLab
  project `gammacombo/core` is a mirror of it, with no merge requests of its own.
- CharmFitter: on the private CERN GitLab project `tpajero/charm-fitter`. Only its `main` branch is public, mirrored to
  GitHub.

## Build

Requires CMake ≥3.19, ROOT ≥6.38 (with RooFit), Boost ≥1.70, and a C++20 compiler. On LHCb machines with CVMFS
(RHEL9/Alma9), source the environment first:

```bash
source scripts/setup-env-cvmfs.sh          # GCC, default LCG view
source scripts/setup-env-cvmfs.sh -c       # Clang instead
```

Then build (installs binaries back into each combiner module's own `bin/` directory, not a central one):

```bash
cmake -B build
cmake --build build [-j <n-cores>]
cmake --install build
```

Python helpers (Python ≥3.11) live in two separate packages and must both be installed, editable, into a venv
(the LCG view's `site-packages` is read-only):

```bash
python -m venv --system-site-packages <venv-dir>
source <venv-dir>/bin/activate
python -m pip install -e . -e charm-fitter
```

- `.` → `gc_core` (from `core/src/gc_core`): generic matplotlib/plotting utilities for GammaCombo.
- `charm-fitter` → `charm_fitter` (from `charm-fitter/src/charm_fitter`): CharmFitter-specific plotting/config
  helpers used by `charm-fitter/scripts/*.py` and `charm-fitter/BLUE/scripts/*.py`.

## Running the fitter

The CharmFitter combiner builds two executables (`charm-fitter/main/*.cpp`, installed to `charm-fitter/bin/`):
`charm-combo` (the main fit/scan driver, built on `GammaComboEngine`) and `ws-combo` (D0→Kπ measurements only). Run them
from `charm-fitter/`. Combinations are selected by numeric ID, defined in `charm-fitter/main/charm-combo.cpp` (e.g. 13 is
`WA-2026-11`, 300 `LHCb-R1`, 301 `LHCb-R12`):

```bash
cd charm-fitter
bin/charm-combo -c 13 --rescan
```

`charm-combo` also has options of its own for the physics hypotheses and parametrisations (`--dy-fsc`, `--acp`, `--mix`,
`--dcs-cpv`; see `-h`), which are encoded in the names of the output files.

The scans are normally run, and plotted with Matplotlib, through the Python scripts. The config files in
`charm-fitter/config/{charm-combo,ws-combo}/plotting/` say which combinations and parameters to plot:

```bash
python scripts/charm-combo.py --config config/charm-combo/plotting/WA-2026-11.py -a all --rescan
python scripts/ws-combo.py    --config config/ws-combo/plotting/2024.py -a all --rescan
```

`charm-fitter/BLUE/` is separate tooling, unrelated to the RooFit combiner, for averages of single observables (DeltaY,
yCP, D0→KsKs, D(s)+→η(')h+). It has vendored [BLUE](https://blue.hepforge.org/) sources, built into a `Blue` shared lib,
and the executables `bin/BLUE/{dy,d0-to-ksks,ycp}` (CMake option `BUILD_BLUE`, default `ON`). The plots are made by the
scripts in `BLUE/scripts/`, e.g. `python BLUE/scripts/dy.py -c wa-2024 --fs all`.

## Tests / CI

There is no unit test suite (no pytest tests in this repo). Correctness is checked via full build-and-run
integration tests:

- `scripts/run_ci_tests.py` — runs the `tutorial` combiner's executables from a built `build/` tree and asserts
  on specific fit results/output values. This is what `.github/workflows/main.yml` runs inside the Docker image
  on push/PR to `master`/`development`.
- `ci/charm-tests.yml` — GitLab CI jobs that build core and charm-fitter together (GCC and Clang) and run
  `run_ci_tests.py`, the BLUE executables and scripts, and `ws-combo.py`/`charm-combo.py -a all --rescan`. For
  charm-fitter they check that everything runs, not the numerical results.

`ci/charm-tests.yml` is shared by two GitLab projects:
- `gammacombo/core` (`.gitlab-ci.yml` here) tests each core commit with charm-fitter's public `main`. A GitHub Action of
  charm-fitter also starts this pipeline, for the branches pushed to GitHub.
- `tpajero/charm-fitter` includes the file from the `charm-fitter` branch of core **on GitHub**, and tests its own commits
  in its own project, so that private branches stay private. A mistake merged here breaks its pipelines too.

The jobs fetch both repositories into `workspace/`, from the variables `CORE_URL`/`CORE_REF` and `CHARM_URL`/`CHARM_REF`,
rather than using the checkout of the project or the submodule. To test other versions, override these variables. Keep
the `rules:` in this file: without them, the jobs would not run in the merge request pipelines of charm-fitter.

When changing PDF/parameter code or scan logic, prefer verifying by actually running the relevant executable or
script (as CI does) over guessing — the assertions in `run_ci_tests.py` are exact numeric fit results, so
behavioral changes need to be checked against real output.

## Code style

Enforced via pre-commit (`pre-commit install` once per clone; `pre-commit run --all` or
`pre-commit run --files <paths>` before committing):

- `clang-format` for C++ (config in `.clang-format`; `core/include/tclap` is excluded, it's vendored).
- `check-include-convention` (LHCb's include-style hook) for C++ headers.
- `cmake-format` for `CMakeLists.txt`.
- `ruff` + `ruff-format` for Python (`select = [F, E7, E9, E101, W1, W6, I001]`; `E741` ignored).
- Standard whitespace/EOF/YAML/TOML/large-file hooks.

## Architecture notes

**Core library (`core/`)**: builds into a single shared lib, `GammaComboCore`. Key classes, roughly in the order
a scan flows through them:
- `GammaComboEngine` — top-level driver each executable's `main()` instantiates; owns PDFs and `Combiner`s,
  parses CLI args via `OptParser`, and dispatches to the right `MethodXScan`.
- `PDF_Abs` (and `PDF_Datasets` for unbinned dataset-based PDFs) — base class every physics measurement's PDF
  inherits from; paired with a `ParametersAbs`-derived class describing its RooFit parameters.
- `Combiner` — combines several `PDF_Abs` instances into one likelihood.
- `MethodAbsScan` and its subclasses (`MethodProbScan`, `MethodPluginScan`, `MethodDatasetsProbScan`,
  `MethodDatasetsPluginScan`, `MethodBergerBoosScan`, `MethodCoverageScan`) — implement the different
  statistical scanning/interval-construction methods.
- `OneMinusClPlotAbs`/`OneMinusClPlot`/`OneMinusClPlot2d`, `ControlPlots`, `ParameterEvolutionPlotter` — ROOT
  (not matplotlib) plotting of scan results; the matplotlib path lives instead in the Python packages.
- Custom RooFit PDF/dictionary classes (`RooCrossCorPdf`, `RooHistPdfVar`, `RooPoly3Var`, `RooPoly4Var`,
  `RooBinned2DBicubicBase`, `RooSlimFitResult`, ...) get ROOT dictionaries generated via
  `root_generate_dictionary` (see `core/include/coreLinkDef.h`).

**Combiner modules** are the unit of "an analysis built on core". `cmake/combiners.cmake` lists them
(`COMBINER_MODULES`); each is a subdirectory with its own `CMakeLists.txt` following a fixed template (see
`charm-fitter/CMakeLists.txt` or `tutorial/CMakeLists.txt`): `include/` + `src/` build a
`<name>Components` shared lib against `GammaComboCore`, `main/*.cpp` (one file per executable, named in
`COMBINER_EXECUTABLES`) each link against that lib and become one binary, and binaries + a fixed set of output
directories (`plots/{C,cl,dot,eps,par,pdf,png,root,scanner}`) get installed back under `<name>/`. To add a new
combiner module, copy this pattern and add its directory name to `COMBINER_MODULES`.

**CharmFitter's PDF/parameter convention**: each measurement gets a pair of files, `PDF_<Name>.{h,cpp}` (the RooFit
PDF/likelihood, deriving from `PDF_Charm`, which derives from `PDF_Abs`), and shares the single
`CharmParameters.{h,cpp}` for the common physics parameters (`x12`, `y12`, `phiM`, `phiG`, `Acp_KK`, ... — see
`charm-fitter/src/charm_fitter/config.py` for their titles and scan ranges). `CharmUtils.{h,cpp}` holds shared helpers:
the enums of the hypotheses and parametrisations (`hypotheses::dy_fsc`, `parametrisations::acp`,
`parametrisations::mix`), and the expressions of the observables in each parametrisation. New combinations of PDFs are
wired up by numeric ID in `charm-fitter/main/charm-combo.cpp`, usually by cloning the previous world average.

**Python side**: `gc_core` (generic) and `charm_fitter` (analysis-specific) are separate installable packages
under `core/src/` and `charm-fitter/src/` respectively — don't conflate them when adding plotting utilities;
generic matplotlib helpers belong in `gc_core`, CharmFitter parameter/config/plotting logic belongs in
`charm_fitter`.
