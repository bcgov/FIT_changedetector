# fit_changedetector

Compare two sets of geo-data and report on the differences.

fit_changedetector matches the records of two versions of a dataset by primary
key (or by a key it generates from a hash of chosen fields), and sorts them into
categories: `NEW`, `DELETED`, `UNCHANGED`, and records whose attributes, geometry or
both were modified.

Use it from Python, from the `changedetector` command line tool, or from the
ArcGIS Pro script tools included in the package.

## Installation

    pip install fit_changedetector

The ArcGIS Pro script tools run from a dedicated Python environment with the
package installed (not ArcGIS Pro's own Python). See the
[ArcGIS tools README](https://github.com/bcgov/FIT_changedetector/blob/main/src/fit_changedetector/arcgis/README.md)
for setup.

```{toctree}
:maxdepth: 2

python
cli
geometry
```
