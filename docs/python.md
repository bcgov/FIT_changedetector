# Python API

Compare two GeoDataFrames with {func}`~fit_changedetector.compare`:

    import geopandas
    import fit_changedetector as fcd

    df_a = geopandas.read_file("parks_a.geojson")
    df_b = geopandas.read_file("parks_b.geojson")

    results = fcd.compare(df_a, df_b, "id")

Or compare two files with {func}`~fit_changedetector.compare_files`, which reads
them, compares them and returns the same results:

    results = fcd.compare_files("parks_a.geojson", "parks_b.geojson", primary_key="id")

To write the results to a `.gdb` or `.gpkg` (by its extension), give
`results_file`. If the file is all you need, there's no need to keep the
returned results:

    fcd.compare_files(
        "parks_a.geojson",
        "parks_b.geojson",
        primary_key="id",
        results_file="changes.gpkg",
    )

## Results

Both functions return a dictionary of GeoDataFrames, one per category:

| key | records |
|-----|---------|
| `NEW` | additions |
| `DELETED` | deletions |
| `UNCHANGED` | unchanged records |
| `MODIFIED_BOTH` | records where attribute columns and geometries have changed |
| `MODIFIED_ATTR` | records where attribute columns have changed but geometries have not |
| `MODIFIED_GEOM` | records where geometries have changed but attribute columns have not |
| `DUPLICATES` | records dropped due to a duplicated primary key (only populated if `allow_duplicates=True`) |

`NEW`, `DELETED`, `UNCHANGED` and `MODIFIED_GEOM` records have their source's
schema. `DUPLICATES` records do too, plus a `_fcd_source_` column
(`suffix_a`/`suffix_b`) identifying which source each record was dropped from.

`MODIFIED_ATTR` and `MODIFIED_BOTH` have the primary key, the geometry, and for
each column changed in any of their records, a column of each source's values.
Values a record didn't change are null. For example, with suffixes "a" and "b":

    >>> results["MODIFIED_ATTR"]
      id       park_name_a                park_name_b parkclasscode_a parkclasscode_b
    0  3  Mars Street Park        Jupiter Street Park             NaN             NaN
    1  6      Mayfair Blue              Mayfair Green              BL             GRN
    2  7                    Quadra Heights Playground             NaN             NaN
    3  9               NaN                        NaN              RP             PND

## Functions

```{eval-rst}
.. autofunction:: fit_changedetector.compare

.. autofunction:: fit_changedetector.compare_files

.. autofunction:: fit_changedetector.add_hash_key
```
