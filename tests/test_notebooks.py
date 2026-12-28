import json
import os
import subprocess
from pathlib import Path

import pytest
from accra_language import AccraError, Config

from accra_python.adhoc import Adhoc
from accra_python.language import Python3
from accra_python.notebooks import RUNTIME_PACKAGES, entry_point


def _notebook(path, *sources, kernel="python3"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "nbformat": 4,
                "nbformat_minor": 4,
                "metadata": {"kernelspec": {"name": kernel, "display_name": kernel}},
                "cells": [
                    {"cell_type": "markdown", "metadata": {}, "source": "import fake"}
                ]
                + [
                    {
                        "cell_type": "code",
                        "metadata": {},
                        "source": source,
                        "outputs": [],
                        "execution_count": None,
                    }
                    for source in sources
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_notebook_only_project_discovers_entry_and_imports(tmp_path):
    notebook = _notebook(
        tmp_path / "notebooks" / "demo with spaces.ipynb",
        ["%matplotlib inline\n", "import requests\n", "import os\n"],
        "%%bash\nimport shell_dependency",
    )
    _notebook(
        tmp_path / "notebooks" / ".ipynb_checkpoints" / "demo.ipynb", "import stale"
    )
    legacy = _notebook(tmp_path / "legacy.ipynb", "print 1", kernel="python2")
    r_notebook = _notebook(tmp_path / "r.ipynb", "print('r')", kernel="ir")
    invalid = tmp_path / "invalid.ipynb"
    invalid.write_text("{}")
    config = Config(cwd=tmp_path)
    plugin = Python3(config)
    assert plugin.is_present()
    [entry] = plugin.entry_points()
    assert entry.path == notebook
    assert entry.kind == "notebook"
    assert entry.command[-1] == str(notebook)
    assert plugin.entry_point_for(notebook.relative_to(tmp_path)) == entry
    for path in (legacy, r_notebook, invalid):
        assert isinstance(plugin.entry_point_for(path), AccraError)
    assert {d.name for d in Adhoc(config).extract_dependencies()} == {
        *RUNTIME_PACKAGES,
        "requests",
    }


def test_non_notebook_project_does_not_install_jupyter(tmp_path):
    (tmp_path / "run.py").write_text('if __name__ == "__main__":\n    print("ok")\n')
    _notebook(tmp_path / "foreign.ipynb", "import something", kernel="ir")
    config = Config(cwd=tmp_path)
    assert not {d.name for d in Adhoc(config).extract_dependencies()} & set(
        RUNTIME_PACKAGES
    )
    assert {entry.kind for entry in Python3(config).entry_points()} == {"script"}


@pytest.mark.integration
def test_build_and_run_notebook_only_project(tmp_path):
    version = os.environ.get("ACCRA_NOTEBOOK_BUILD_VERSION")
    if not version:
        pytest.skip("set ACCRA_NOTEBOOK_BUILD_VERSION to an installed pyenv version")
    notebook = _notebook(tmp_path / "experiment.ipynb", "print('notebook built')")
    original = notebook.read_bytes()
    plugin = Python3(Config(cwd=tmp_path, language_version=version, build_timeout=180))
    minor = ".".join(version.split(".")[:2])
    assert minor in Adhoc(plugin.spec.config).get_supported_language_versions()
    result = plugin.build()
    assert result.success and not result.errors, [
        error.message for error in result.errors
    ]
    [entry] = plugin.entry_points()
    completed = subprocess.run(
        entry.command, cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert completed.returncode == 0, completed.stderr
    assert "notebook built" in completed.stdout
    assert notebook.read_bytes() == original


@pytest.mark.integration
@pytest.mark.parametrize("fails", [False, True])
def test_real_python3_kernel(tmp_path, fails):
    python = os.environ.get("ACCRA_NOTEBOOK_TEST_PYTHON")
    if not python:
        pytest.skip("set ACCRA_NOTEBOOK_TEST_PYTHON to a venv with Jupyter")
    (tmp_path / "input.txt").write_text("41")
    notebook = _notebook(
        tmp_path / "experiment.ipynb",
        "%pwd\nx = int(open('input.txt').read())",
        "print('answer={}'.format(x + 1))",
        "raise RuntimeError('cell failed')"
        if fails
        else "import sys; print(sys.version_info[0])",
        "print('fresh trailing cell')",
    )
    saved = json.loads(notebook.read_text(encoding="utf-8"))
    saved["cells"][-1]["execution_count"] = 4
    saved["cells"][-1]["outputs"] = [
        {"output_type": "stream", "name": name, "text": "old notebook output\n"}
        for name in ("stdout", "stderr")
    ]
    notebook.write_text(json.dumps(saved), encoding="utf-8")
    original = notebook.read_bytes()
    result = subprocess.run(
        entry_point(python, notebook).command,
        cwd=tmp_path.parent,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "answer=42" in result.stdout, result.stderr
    assert "old notebook output" not in result.stdout + result.stderr
    if fails:
        assert result.returncode != 0
        assert "cell failed" in result.stderr
        assert "fresh trailing cell" not in result.stdout
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines()[-2:] == ["3", "fresh trailing cell"]
    assert Path(notebook).read_bytes() == original
