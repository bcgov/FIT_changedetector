# Geometry change detection

Prior to comparing geometries, fit_changedetector will:

- normalize geometries (vertex order/starting point or ring winding direction)
- promote single/multipart types to multipart, when the sources (within or
  between them) contain both variants of a type - so a feature stored
  single-part in one source and multi-part in the other is `UNCHANGED`. Use
  `--no-promote-multi` (`promote_multi=False`) for stricter checking, comparing
  geometries as-is (such a feature is then `MODIFIED_GEOM`)
- apply coordinate precision tolerance (`-p`/`--precision`, default 0.01)

Z values are compared too, within the same tolerance. A geometry with Z in one
source and not the other is `MODIFIED_GEOM`.

On the other hand, a new vertex in an otherwise unchanged geometry will be
considered as `MODIFIED_GEOM`. See geopandas
[geom_equals_exact](https://geopandas.org/en/stable/docs/reference/api/geopandas.GeoSeries.geom_equals_exact.html)
for details.

Curved geometry types (`CIRCULARSTRING`, `COMPOUNDCURVE`, `CURVEPOLYGON`, etc, as
found in some `.gdb` sources) are not supported - only `POINT`, `LINESTRING`,
`POLYGON` and their `MULTI*` equivalents are. GDAL segments
curves into their linear approximation on read, so a curved source may appear to
work, but the precision of that approximation is not controlled by
fit_changedetector and results involving curved input should not be relied on.
