# CLAUDE.md

This is the `charm-fitter` branch of [GammaCombo](https://gammacombo.github.io), an LHCb C++/RooFit framework for combining
measurements into frequentist confidence intervals (Prob, Plugin and Berger-Boos scans). It contains:
- `core/`: the generic engine (fits, scans, plots, base classes of the PDFs), and the Python package `gc_core`.
- `charm-fitter/`: **CharmFitter**, a combiner module for the global fit of charm mixing and CP violation, and the Python
  package `charm_fitter`. It is a git submodule, but the recorded commit is usually older than what is checked out, and CI
  ignores it: check what is actually there.
- `tutorial/`: a minimal combiner module, used as an example and for the tests.

**Where development happens:**
- Core: on GitHub (`gammacombo/gammacombo`), which is public. CharmFitter work goes into the `charm-fitter` branch, not
  `master`. The GitLab project `gammacombo/core` is only a mirror.
- CharmFitter: on the private CERN GitLab project `tpajero/charm-fitter`. Only its `main` is public, mirrored to GitHub.
  Don't copy unpublished code or results from there into this repo.

## Build and run

Requires CMake ≥3.19, ROOT ≥6.38 (with RooFit), Boost ≥1.70, a C++20 compiler and Python ≥3.11.

```bash
source scripts/setup-env-cvmfs.sh   # only on machines with CVMFS (RHEL9/Alma9); -c for Clang
cmake -B build
cmake --build build -j <n-cores>
cmake --install build               # installs into the bin/ of each combiner module, not a central one

python -m venv --system-site-packages <venv-dir>   # the site-packages of the LCG view is read-only
source <venv-dir>/bin/activate
python -m pip install -e . -e charm-fitter         # gc_core and charm_fitter
```

Run the executables from the directory of their module; `-c` selects a combination by ID (see `main/*.cpp`):

```bash
cd charm-fitter
bin/charm-combo -c 13 --rescan
python scripts/charm-combo.py --config config/charm-combo/plotting/WA-2026-11.py -a all --rescan   # scans + Matplotlib
```

## Tests and CI

There are no unit tests. When changing PDFs or scan logic, run the relevant executable and check its output.
- `scripts/run_ci_tests.py` runs the `tutorial` executables from a built `build/` tree, and asserts exact fit results. Run
  on GitHub for `master`/`development`.
- `ci/charm-tests.yml` (GitLab) builds core and charm-fitter together, and runs `run_ci_tests.py` and the CharmFitter
  scripts. For CharmFitter it only checks that they run, not the results.

`ci/charm-tests.yml` is used by both `gammacombo/core` (with charm-fitter's public `main`) and `tpajero/charm-fitter`, which
includes it from the `charm-fitter` branch **on GitHub**: a mistake merged here breaks the pipelines of both. The jobs fetch
the repositories from `CORE_URL`/`CORE_REF` and `CHARM_URL`/`CHARM_REF`, not from the checkout or the submodule: override
these to test other versions. Keep the `rules:`, needed for the merge request pipelines of charm-fitter.

`charm_fitter` imports `gc_core`: merge changes here before the charm-fitter ones that need them, and don't break
charm-fitter's public `main`.

Before committing, run `pre-commit run --all`. Record user-visible changes to core in `CHANGELOG.md`.

## Architecture

- `GammaComboEngine` is the driver instantiated by the `main()` of each executable: it parses the options (`OptParser`),
  owns the PDFs (`PDF_Abs`, with parameters from `ParametersAbs`) and the `Combiner`s (products of PDFs), and runs the scans
  (`MethodAbsScan` and its subclasses).
- There are two separate plotting paths: ROOT, in C++ (`OneMinusClPlotAbs` and its subclasses), and Matplotlib, in Python.
- Custom RooFit classes need a ROOT dictionary: add them to `core/include/coreLinkDef.h`, and their headers to
  `CORE_DICTIONARY_SOURCES` in `CMakeLists.txt`.
- `gc_core`: `mpl_tools.py` reads and plots the scans, `pyfitres.py` reads and formats fit results, `utils.py` saves the
  figures. Only generic tools belong here; what is specific to CharmFitter goes into `charm_fitter`.
- To add a combiner module, copy the layout of `tutorial/` (`include/` + `src/` make a library, each `main/*.cpp` an
  executable) and add its directory to `COMBINER_MODULES` in `cmake/combiners.cmake`.
