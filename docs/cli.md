# Command line

The `changedetector` command line tool has two commands: `compare` compares two
datasets, and `add-hash-key` adds a generated key to a dataset. The full
[reference](#reference) is below.

## Examples


Compare the test datasets using their known primary key, printing a summary of the changes and writing the changed records to `changes.gdb`:

    $ changedetector compare -v \
        tests/data/parks_a.geojson \
        tests/data/parks_b.geojson \
        -pk id \
        --results-file changes.gdb

Compare the test datasets, using a hash of geometry and the column `park_name` as synthetic primary key, written to `new_hash_column` (include the geometry field's name, typically `geometry`, in `--hash-fields` to fold geometry into the hash - omit it to hash on attributes only):

    $ changedetector compare -v \
        tests/data/parks_a.geojson \
        tests/data/parks_b.geojson \
        -hf park_name,geometry \
        -hk new_hash_column \
        --results-file changes.gpkg

`IN_FILE_A` may be `-` to read GeoJSON from stdin instead of a file, e.g. to compare a database export against a file on disk without writing the export to disk first:

    $ ogr2ogr -f GeoJSON /vsistdout/ PG:"dbname=mydb" -sql "SELECT * FROM my_table" | \
        changedetector compare -v - tests/data/parks_b.geojson -pk id

`compare` prints record counts per category plus the primary key value(s) present in each (except `UNCHANGED`) by default; add `--count`/`-c` to print just the counts, `-o`/`--out-file` to write the summary to a file instead, or `--no-summary` (with `--results-file`) to skip it:

    $ changedetector compare tests/data/parks_a.geojson tests/data/parks_b.geojson -pk id
    {"NEW": 1, "DELETED": 1, "UNCHANGED": 1, "MODIFIED_BOTH": 1, "MODIFIED_ATTR": 4, "MODIFIED_GEOM": 1, "keys": {"NEW": ["8"], "DELETED": ["2"], "MODIFIED_BOTH": ["5"], "MODIFIED_ATTR": ["3", "6", "7", "9"], "MODIFIED_GEOM": ["4"]}}

    $ changedetector compare tests/data/parks_a.geojson tests/data/parks_b.geojson -pk id --count
    {"NEW": 1, "DELETED": 1, "UNCHANGED": 1, "MODIFIED_BOTH": 1, "MODIFIED_ATTR": 4, "MODIFIED_GEOM": 1}

## Output files

Results (`--results-file`) and `add-hash-key` output are written as `.gdb` or `.gpkg`, by the file's extension, replacing any existing file. Each results category except `UNCHANGED` is written as a table, and empty categories are skipped. `--write-sources` also writes both sources, as tables `source_<suffix>`; this is always done when a hash key is generated, so the generated keys can be looked up. A `.gdb` table holds a single geometry type, so sources mixing geometry types (eg points and polygons) can only be written to `.gpkg`.

`.gdb` output is written with GDAL's `TARGET_ARCGIS_VERSION=ARCGIS_PRO_3_2_OR_LATER` option, so 64-bit integer fields are written as 64-bit integers (rather than as floating point, which cannot exactly represent every value above 2^53 - eg large ids). Reading these fields requires ArcGIS Pro 3.2 or later.

## Usage notes

### Keys

Records are matched by `--primary-key`, a column common to both datasets. Without one, give `--hash-fields`, and a key is generated for each record from a hash of those fields (written to `--hash-key`). Use this for a composite key too. To include geometry in the hash, list the geometry field's name (typically `geometry`) in `--hash-fields`; omit it to hash on attributes only.

`--drop-null-geometry` only applies when geometry is hashed, and is rejected otherwise (including with `--primary-key`). Without it, records with null geometry are hashed on their other `--hash-fields` alone - an error if geometry is the only hash field.

### Duplicate keys

A duplicated key is an error by default. With `--allow-duplicates`, all but the first record of each duplicated key are dropped from the source they were found in, the first is compared, and the dropped records are reported as `DUPLICATES`. This doesn't apply to a key hashed on geometry alone: a duplicate there is always an error, since geometry alone can't reliably pair records between datasets when more than one shares a location.

### Geometry and types

By default, when the sources mix single and multipart geometries of the same type (eg Point and MultiPoint), all geometries are promoted to multipart before comparing, so a feature stored single-part in one source and multi-part in the other is `UNCHANGED`. With `--no-promote-multi` geometries are compared as-is, and such a feature is `MODIFIED_GEOM`. See [geometry change detection](geometry.md).

Integer fields of differing width (eg Integer vs Integer64) are compared as the smallest integer type holding both, with a warning. `--strict-types` makes this an error.

Attribute changes are reported with a column for each source's values, named with `--suffix-a` and `--suffix-b`.

### Sources

Table options (`--table-a`/`--table-b`) are not valid for stdin and parquet sources - streams and parquet files have no concept of multiple tables.

A *partitioned* parquet dataset (a directory of many `.parquet` files) is not supported as a single source - `compare` loads an entire source into memory regardless of format, so there's no benefit to teaching them to read a partition directory as one dataset. Instead, run the command once per file, e.g. for two partitioned datasets with matching partition filenames:

    $ for part in dataset_a/*.parquet; do
        name=$(basename "$part" .parquet)
        changedetector compare -v \
            "$part" \
            "dataset_b/${name}.parquet" \
            -pk id \
            --results-file "output_${name}.gdb"
      done

`compare` has no bounding box / spatial filtering option, and won't - applying a bbox filter independently to each source risks reporting spurious `NEW`/`DELETED` records for anything that moved across the boundary between the two snapshots being compared, rather than genuinely appearing/disappearing from the source. Filter with another tool first, e.g.:

    $ ogr2ogr -f GeoJSON /vsistdout/ dataset_a.gpkg -spat 1150000 470000 1200000 500000 | \
        changedetector compare -v - dataset_b.gpkg -pk id

## Reference

```{eval-rst}
.. click:: fit_changedetector.cli:cli
   :prog: changedetector
   :nested: full
```
