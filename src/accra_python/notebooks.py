"""Discover Python notebooks and construct an in-environment Jupyter run."""

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path

from accra_language import EntryPoint

from .sources import _skip_dir

SUFFIX = ".ipynb"
RUNTIME_PACKAGES = ("ipykernel", "nbconvert")
_PYTHON = re.compile(r"^python(?:[\s_-]*([23])(?=$|[\W_])|\b)", re.I)
_PYTHON_CELL_MAGICS = {"capture", "prun", "time", "timeit"}


def _python_major(metadata: dict) -> int | None:
    info = metadata.get("language_info") or {}
    kernel = metadata.get("kernelspec") or {}
    if not isinstance(info, dict) or not isinstance(kernel, dict):
        return None
    languages = [info.get("name"), kernel.get("language")]
    if any(value and not _PYTHON.match(str(value)) for value in languages):
        return None
    version = re.match(r"^([23])(?:\D|$)", str(info.get("version", "")))
    if version:
        return int(version[1])
    for label in (kernel.get("name"), kernel.get("display_name"), *languages):
        match = _PYTHON.match(str(label or ""))
        if match and match[1]:
            return int(match[1])
    labels = [kernel.get(key) for key in ("name", "display_name") if kernel.get(key)]
    if (
        any(languages)
        or not labels
        or any(_PYTHON.match(str(value)) for value in labels)
    ):
        return 3
    return None


def code_cells(path: Path) -> tuple[str, ...]:
    """Nonempty Python 3 cells, excluding markdown, outputs and other kernels."""
    try:
        if path.is_symlink():
            return ()
        notebook = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return ()
    if not isinstance(notebook, dict) or notebook.get("nbformat") != 4:
        return ()
    metadata, cells = notebook.get("metadata", {}), notebook.get("cells")
    if (
        not isinstance(metadata, dict)
        or not isinstance(cells, list)
        or _python_major(metadata) != 3
    ):
        return ()
    result = []
    for cell in cells:
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = cell.get("source")
        if isinstance(source, list) and all(isinstance(line, str) for line in source):
            source = "".join(source)
        if isinstance(source, str) and source.strip():
            result.append(source)
    return tuple(result)


def notebooks(project: Path) -> Iterator[tuple[Path, tuple[str, ...]]]:
    for root, dirs, files in os.walk(project):
        dirs[:] = [name for name in dirs if not _skip_dir(name)]
        for name in files:
            path = Path(root) / name
            if not name.startswith(".") and path.suffix.casefold() == SUFFIX:
                if cells := code_cells(path):
                    yield path, cells


def static_source(cell: str) -> str:
    """Skip non-Python cell magics and ignore common IPython line commands."""
    lines = cell.splitlines()
    first = cell.lstrip()
    if first.startswith("%%"):
        words = first[2:].split(None, 1)
        if not words or words[0] not in _PYTHON_CELL_MAGICS:
            return ""
    return "\n".join(
        re.match(r"\s*", line)[0] + "pass"
        if line.lstrip().startswith(("%", "!", "?"))
        else line
        for line in lines
    )


# Runs under the target interpreter. Use a private kernelspec so a globally
# registered kernel cannot silently run the experiment in another environment.
# Keep outputs in memory and leave the input notebook unchanged.
_RUNNER = r"""
import json
import os
import shutil
import sys
import tempfile
import uuid

path = os.path.abspath(sys.argv[1])
root = tempfile.mkdtemp(prefix="accra-notebook-")
try:
    name = "accra-" + uuid.uuid4().hex
    directory = os.path.join(root, "kernels", name)
    os.makedirs(directory)
    with open(os.path.join(directory, "kernel.json"), "w") as spec:
        json.dump({"argv": [sys.executable, "-m", "ipykernel_launcher",
                            "-f", "{connection_file}"],
                   "display_name": name, "language": "python"}, spec)
    old_path = os.environ.get("JUPYTER_PATH")
    os.environ["JUPYTER_PATH"] = root + (os.pathsep + old_path if old_path else "")
    import nbformat
    from nbconvert.preprocessors import ExecutePreprocessor

    nb = nbformat.read(path, as_version=4)
    # A failed run leaves later cells untouched. Their saved outputs are not
    # part of this run and must not be replayed into the log.
    for cell in nb.cells:
        if cell.cell_type == "code":
            cell.outputs = []
            cell.execution_count = None
    try:
        ExecutePreprocessor(kernel_name=name, timeout=None).preprocess(
            nb, {"metadata": {"path": os.path.dirname(path)}})
    finally:
        for cell in nb.cells:
            for output in cell.get("outputs", []):
                if output.output_type == "stream":
                    stream = sys.stderr if output.get("name") == "stderr" else sys.stdout
                    getattr(stream, "buffer", stream).write(output.text.encode("utf-8"))
                elif output.output_type in ("execute_result", "display_data"):
                    text = output.get("data", {}).get("text/plain")
                    if text:
                        getattr(sys.stdout, "buffer", sys.stdout).write((text + "\n").encode("utf-8"))
finally:
    shutil.rmtree(root)
"""


def entry_point(python: str, path: Path) -> EntryPoint:
    path = path.absolute()
    return EntryPoint(
        name=str(path),
        kind="notebook",
        command=(str(Path(python).absolute()), "-c", _RUNNER, str(path)),
        path=path,
    )
