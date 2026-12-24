import base64
import re
import subprocess
import tempfile
import warnings
import zlib
from functools import lru_cache
from pathlib import Path
from shutil import which
from sys import platform
from typing import Any

import ROOT
from matplotlib.figure import Figure


def load_gc_core_lib():
    """Import the Core library to ROOT (needed to access the custom dictionaries)."""
    if platform == "darwin":
        ext = "dylib"
    elif platform == "linux":
        ext = "so"
    else:
        raise RuntimeError(f'Platform "{platform}" not supported')
    repo_path = Path(__file__).resolve().parents[3]
    libpath = (repo_path / "build" / f"libGammaComboCore.{ext}").resolve()
    ROOT.gSystem.Load(str(libpath))


# Saving of Matplotlib figures ---------------------------------------------------------


def save_figure(
    fig: Figure, path: Path, *, compress: bool = True, **kwargs: Any
) -> None:
    """Save a Matplotlib figure, compressing the file if a tool to do it is available.

    The appearance of the figure, the embedded fonts and the links are preserved. The
    tools are Ghostscript (PDF, EPS), oxipng (PNG) and the Python package scour (SVG):
    if one is missing, a warning is printed and the file is left uncompressed. The
    compression can remove custom metadata (PNG, SVG) and the IDs set with `set_gid`
    (SVG).

    EPS files are always converted from the PDF with pdftocairo (poppler), which is thus
    required: Matplotlib would draw semi-transparent areas as opaque.

    Args:
        fig: Matplotlib figure.
        path: Output path. Its extension, which is required, sets the format.
        compress: Whether to compress the file.
        kwargs: Passed to `fig.savefig`, except `format`, which is not allowed.
    """
    if "format" in kwargs:
        raise TypeError("The format is set by the extension of path, not by `format`")
    ext = path.suffix.lower()
    if ext in ("", "."):
        raise ValueError(f"{path} has no extension: cannot determine the format")
    if ext == ".eps":
        if which("pdftocairo") is None:
            raise RuntimeError("Saving EPS files requires pdftocairo (poppler)")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "figure.pdf"
            fig.savefig(pdf, **kwargs)
            _pdf_to_eps(pdf, path, compress=compress)
        return

    fig.savefig(path, **kwargs)
    if compress and ext in _COMPRESSORS:
        _COMPRESSORS[ext](path)


@lru_cache(maxsize=None)  # warn only once per tool
def _is_available(tool: str, ext: str) -> bool:
    if tool == "scour":
        try:
            import scour  # noqa: F401
        except ImportError:
            found = False
        else:
            found = True
    else:
        found = which(tool) is not None
    if not found:
        warnings.warn(f"{tool} not found: {ext} files will not be compressed")
    return found


def _run(cmd: list[str | Path]) -> str:
    """Run a command, including its error messages in the exception if it fails."""
    res = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"{cmd[0]} failed:\n{res.stdout[-2000:]}{res.stderr[-2000:]}"
        )
    return res.stdout


def _replace_if_smaller(path: Path, data: bytes) -> None:
    # Overwrite the contents, rather than moving a file, to keep the permissions
    if 0 < len(data) < path.stat().st_size:
        path.write_bytes(data)


def _ghostscript_pdf(src: Path, dst: Path, *options: str) -> None:
    # Without /None, Ghostscript may rotate pages with much vertical text
    _run(
        ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite"]
        + ["-dCompatibilityLevel=1.7", "-dAutoRotatePages=/None"]
        # By default, Ghostscript may convert the images to JPEG, which is lossy
        + ["-dAutoFilterColorImages=false", "-dColorImageFilter=/FlateEncode"]
        + ["-dAutoFilterGrayImages=false", "-dGrayImageFilter=/FlateEncode"]
        + ["-dDownsampleColorImages=false", "-dDownsampleGrayImages=false"]
        + [*options]
        + [f"-sOutputFile={dst}", src]
    )


def _compress_pdf(path: Path) -> None:
    if not _is_available("gs", "PDF"):
        return
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "figure.pdf"
        try:
            _ghostscript_pdf(path, out)
        except RuntimeError as e:
            warnings.warn(f"{path} was not compressed: {e}")
            return
        _replace_if_smaller(path, out.read_bytes())


def _compress_png(path: Path) -> None:
    if not _is_available("oxipng", "PNG"):
        return
    try:
        # Lossless. "safe" keeps the metadata affecting the rendering, e.g. the DPI
        _run(["oxipng", "-q", "-o", "4", "--strip", "safe", "--alpha", path])
    except RuntimeError as e:
        warnings.warn(f"{path} was not compressed: {e}")


def _compress_svg(path: Path) -> None:
    if not _is_available("scour", "SVG"):
        return
    from scour import scour

    options = scour.parse_args(
        ["-q", "--remove-metadata", "--enable-comment-stripping", "--indent=none"]
        # Significant digits: the coordinates are precise to 0.001 pt
        + ["--enable-id-stripping", "--set-precision=6"]
    )
    try:
        svg = scour.scourString(path.read_text(encoding="utf-8"), options)
    except Exception as e:  # scour has no exception class of its own
        warnings.warn(f"{path} was not compressed: {e!r}")
        return
    _replace_if_smaller(path, svg.encode("utf-8"))


_COMPRESSORS = {".pdf": _compress_pdf, ".png": _compress_png, ".svg": _compress_svg}


def _pdf_to_eps(pdf: Path, eps: Path, *, compress: bool = True) -> None:
    """Convert a single-page PDF to EPS with pdftocairo.

    PostScript has no transparency: pdftocairo rasterises only the semi-transparent
    regions and keeps text and lines as vectors, whereas pdftops rasterises the whole
    page. Compressing the PDF first makes the EPS smaller, too.
    """
    size = re.search(r"Page size:\s+([\d.]+) x ([\d.]+)", _run(["pdfinfo", pdf]))
    w, h = float(size[1]), float(size[2])
    src = pdf
    # Some poppler versions clip landscape pages to an h x h square: pad the page to a
    # square, even if not compressing. The bounding box is set to the drawn area, which
    # drops the padding.
    if _is_available("gs", "EPS") if compress else (w > h and which("gs")):
        padded = pdf.with_name("padded.pdf")
        try:
            _ghostscript_pdf(
                pdf,
                padded,
                "-dFIXEDMEDIA",
                f"-dDEVICEWIDTHPOINTS={w}",
                f"-dDEVICEHEIGHTPOINTS={max(w, h)}",
            )
            src = padded
        except RuntimeError as e:
            warnings.warn(f"{eps}: the intermediate PDF was not compressed: {e}")
    _run(["pdftocairo", "-eps", "-level3", "-r", "300", src, eps])

    data = eps.read_bytes()
    bbox = re.search(rb"^%%BoundingBox: (-?\d+) (-?\d+) (-?\d+) (-?\d+)", data, re.M)
    # The bounding box can be smaller than the page also if the margins are transparent:
    # warn only if the page was not padded and nothing is drawn beyond the square
    x1 = int(bbox[3]) if bbox else 0
    if src == pdf and w > h + 2 and x1 <= h + 1:
        warnings.warn(
            f"{eps} may be clipped: its bounding box ends at x = {x1}, "
            f"the PDF page is {w} x {h}"
        )
    if compress:
        _replace_if_smaller(eps, _deflate_eps(data))


def _deflate_eps(data: bytes) -> bytes:
    """Compress the program of an EPS file, which cairo writes as plain text.

    The header, with the bounding box, stays readable. The rest is decompressed by the
    interpreter using standard filters (PostScript level 3).
    """
    header, sep, program = data.partition(b"%%EndComments\n")
    if not sep:
        return data
    header = re.sub(rb"(?m)^%%LanguageLevel: \d", b"%%LanguageLevel: 3", header)
    encoded = base64.a85encode(zlib.compress(program, 9), wrapcol=250)
    # Lines starting with "%" could be mistaken for comments. Spaces are ignored
    encoded = re.sub(rb"(?m)^%", b" %", encoded)
    return (
        header
        + sep
        + b"currentfile /ASCII85Decode filter /FlateDecode filter cvx exec\n"
        + encoded
        + b"~>\n%%EOF\n"
    )
