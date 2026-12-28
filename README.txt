Python 3 plugin for ACCRa.

Notebook experiments
--------------------
Jupyter v4 notebooks with Python 3 code are discovered as notebook entry
points, including in projects with no .py files. Notebooks for other kernels,
hidden directories (including .ipynb_checkpoints), malformed files and
notebooks without code are skipped.

The build adds ipykernel and nbconvert for notebook projects. The dependency
scanner reads Python imports from code cells; put version constraints and
dependencies loaded dynamically or via shell commands in the project manifest.
The notebook runs in file order using the built project's interpreter, with its
directory as the working directory. Running it leaves the original .ipynb alone.
A failing cell fails the entry point; textual outputs go to the run log.