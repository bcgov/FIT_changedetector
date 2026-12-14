# FIT Change Detector

[![Lifecycle:Maturing](https://img.shields.io/badge/Lifecycle-Maturing-007EC6)](https://github.com/bcgov/repomountie/blob/master/doc/lifecycle-badges.md)
[![Actions Status](https://github.com/bcgov/FIT_changedetector/actions/workflows/test.yml/badge.svg)](https://github.com/bcgov/FIT_changedetector/actions?query=workflow%3ATest)
[![pypi](https://img.shields.io/pypi/v/fit_changedetector.svg)](https://pypi.python.org/pypi/fit_changedetector/)

Compare two sets of geo-data and report on the differences.

## Installation

Install with pip:

    pip install fit_changedetector

The package also includes ArcGIS Pro script tools, which run from a dedicated Python environment with the package installed (not ArcGIS Pro's own Python).
See [src/fit_changedetector/arcgis/README.md](src/fit_changedetector/arcgis/README.md) for setup and maintenance instructions.


## Usage

Compare two datasets from the command line, printing a summary of the changes and writing the changed records to a GeoPackage:

    $ changedetector compare parks_a.geojson parks_b.geojson -pk id --results-file changes.gpkg

Or from Python:

    import fit_changedetector as fcd

    results = fcd.compare_files("parks_a.geojson", "parks_b.geojson", primary_key="id")
    results["MODIFIED_ATTR"]  # a GeoDataFrame of records with changed attributes

See the [documentation](https://bcgov.github.io/FIT_changedetector/) for the Python API, the command line reference and how geometries are compared.


## Development and testing

Uses [uv](https://docs.astral.sh/uv/) for dependency management:

    $ git clone https://github.com/bcgov/FIT_changedetector.git
    $ cd FIT_changedetector
    $ uv sync --extra test
    $ uv run pytest

Build the documentation (`docs/`, published to GitHub Pages from `main`):

    $ uv run --group docs sphinx-build -W docs docs/_build

The ArcGIS script tools live in [`src/fit_changedetector/arcgis/`](src/fit_changedetector/arcgis/). To test changes to them (or to the CLI) in ArcGIS Pro, install the branch into a separate venv and point a test toolbox at it - see [testing against unreleased changes](src/fit_changedetector/arcgis/README.md#testing-unreleased-changes).


## Releases

The package version is derived from git tags via [setuptools_scm](https://setuptools-scm.readthedocs.io/) - there's no hardcoded version to bump in source. Between tags, the version is a dev version derived from the most recent tag plus commit count/hash (e.g. `0.1.0a2.dev5+g1234abc`).

To cut a release, push a tag matching `vX.Y.Z` (e.g. `v0.2.0`). This triggers `.github/workflows/release.yml`, which builds and publishes the package to PyPI, and creates a GitHub Release.