# ArcGIS Pro tools

The package includes two ArcGIS Pro script tools. Each compares an original and a
new feature class by running `changedetector compare`:

- **diff2json** writes a JSON summary of the changes: record counts per category,
  plus the primary key values in each category except `UNCHANGED`.
- **diff2gdb** writes the changed records to a new file geodatabase, one table
  per category (except `UNCHANGED`). It can also write copies of the two inputs,
  and always does when a hash key is generated, so the generated keys can be
  looked up. 64-bit integer fields are written as Big Integer, which needs
  ArcGIS Pro 3.2 or later to read.

Both tools write a log file alongside their output. Each output is named with a
timestamp, unless you give an output file name.

Each tool's parameters are described in its help in ArcGIS Pro. To set the tools
up, see the
[ArcGIS tools README](https://github.com/bcgov/FIT_changedetector/blob/main/src/fit_changedetector/arcgis/README.md).

## Differences from the command line

The tools run the same comparison as the command line, with these differences:

- **Coordinate precision defaults to about 1m**, not 1cm. Left blank, it is set
  from the original feature class's spatial reference: `1` for data in metres,
  or `0.00001` for data in degrees. A geometry change smaller than about 1m is
  reported by the command line but `UNCHANGED` in ArcGIS. Set the precision
  explicitly to match the command line's results.
- **Results are written to a file geodatabase only**, not a GeoPackage.
- **Fewer options.** There are no equivalents of `--crs` (geometries are hashed
  in their own coordinate reference system), `--no-promote-multi`,
  `--strict-types` or `--count`.
