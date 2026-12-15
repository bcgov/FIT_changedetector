import datetime
import hashlib
import json
import os

import geopandas
import numpy
import pandas
import pyarrow
import pyarrow.parquet
import pyogrio
import pytest
from geopandas import GeoDataFrame
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPoint,
    Point,
    Polygon,
)

import fit_changedetector as fcd
from fit_changedetector.changedetector import (
    _common_int_dtype,
    _drop_identical,
    _hash_record,
    _read_and_compare,
    _validate_and_prepare_diff_inputs,
)
from fit_changedetector.cli import _write_summary


def _json_summary(
    file_a, file_b, *, out_file=None, counts_only=False, **compare_options
):
    """Compare two files and print (or write to out_file) the JSON summary, as
    the CLI's compare command does"""
    results = fcd.compare_files(file_a, file_b, **compare_options)
    _write_summary(
        results,
        compare_options.get("primary_key")
        or compare_options.get("hash_key", "fcd_hash_id"),
        allow_duplicates=compare_options.get("allow_duplicates", False),
        counts_only=counts_only,
        out_file=out_file,
    )


@pytest.fixture
def gdf():
    return GeoDataFrame(
        {
            "pk": range(10, 13),
            "col1": [100, 300, 500],
            "col2": ["x", "y", "z"],
            "geometry": [Point(x, x) for x in range(3)],
        }
    )


def _normalized_wkt(df, i=0):
    """WKT of record i's geometry as add_hash_key hashes it (normalized,
    snapped to the default 0.01 precision)."""
    return str(df.geometry.normalize().set_precision(0.01, mode="pointwise").iloc[i])


def _sha1_json(values):
    return hashlib.sha1(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def test_add_hash_key_geom():
    df = geopandas.read_file("tests/data/parks_a.geojson")
    out = fcd.add_hash_key(df, "test_hash", fields=["geometry"])
    assert out["test_hash"].iloc[0] == _sha1_json([_normalized_wkt(df)])


def test_add_hash_key_geom_columns():
    df = geopandas.read_file("tests/data/parks_a.geojson")
    out = fcd.add_hash_key(df, "test_hash", fields=["park_name", "geometry"])
    expected = _sha1_json([df["park_name"].iloc[0], _normalized_wkt(df)])
    assert out["test_hash"].iloc[0] == expected


def test_add_hash_key_attrs_only():
    """Omitting the geometry field's name from fields hashes attributes only -
    see https://github.com/bcgov/FIT_changedetector/issues/120."""
    df = geopandas.read_file("tests/data/parks_a.geojson")
    expected = df[["park_name"]].apply(
        lambda x: _hash_record(x.values),
        axis=1,
    )
    df = fcd.add_hash_key(df, "test_hash", fields=["park_name"])
    assert list(df["test_hash"]) == list(expected)


def test_add_hash_key_geom_dups(gdf):
    gdf = GeoDataFrame(
        {
            "col1": [1, 2, 3],
            "col2": ["a", "b", "c"],
            "geometry": [Point(1, 1), Point(1, 1), Point(1, 2)],
        }
    ).set_crs("EPSG:3005")
    with pytest.raises(ValueError):
        gdf = fcd.add_hash_key(gdf, "test_hash", fields=["geometry"])


def test_add_hash_key_hash_dups(gdf):
    gdf = GeoDataFrame(
        {
            "col1": [1, 2, 3],
            "col2": ["a", "a", "c"],
            "geometry": [Point(1, 1), Point(1, 1), Point(1, 2)],
        }
    ).set_crs("EPSG:3005")
    with pytest.raises(ValueError):
        gdf = fcd.add_hash_key(gdf, "test_hash", fields=["col2", "geometry"])


def test_add_hash_key_allow_dups(gdf):
    gdf = GeoDataFrame(
        {
            "col1": [1, 2, 3],
            "col2": ["a", "a", "c"],
            "geometry": [Point(1, 1), Point(1, 1), Point(1, 2)],
        }
    ).set_crs("EPSG:3005")
    gdf = fcd.add_hash_key(
        gdf, "test_hash", fields=["col2", "geometry"], allow_duplicates=True
    )
    assert len(gdf.drop_duplicates(subset=["test_hash"])) == 2


def test_add_hash_empty():
    df = geopandas.read_file("tests/data/parks_a.geojson")
    with pytest.raises(ValueError):
        df = fcd.add_hash_key(df, "test_hash", fields=[])


def test_invalid_hash_precision():
    df = geopandas.read_file("tests/data/parks_a.geojson")
    with pytest.raises(ValueError):
        df = fcd.add_hash_key(df, "test_hash", fields=["geometry"], precision=999)


def test_add_hash_key_drop_null_geometry_without_geometry_field_raises():
    """drop_null_geometry only has meaning when the geometry field is
    included in fields - see https://github.com/bcgov/FIT_changedetector/issues/120."""
    df = geopandas.read_file("tests/data/parks_a.geojson")
    with pytest.raises(
        ValueError, match="drop_null_geometry has no effect unless the geometry field"
    ):
        fcd.add_hash_key(df, "test_hash", fields=["park_name"], drop_null_geometry=True)


def test_add_hash_key_null_geometry_not_dropped_hashed_as_null():
    """With drop_null_geometry=False, a null geometry is hashed as a null (as
    a null attribute is), keying the record on its other hashed fields - see
    https://github.com/bcgov/FIT_changedetector/issues/141."""
    df = GeoDataFrame({"v": ["x", "y"]}, geometry=[Point(0, 0), None], crs=3005)
    out = fcd.add_hash_key(df, "h", fields=["v", "geometry"], drop_null_geometry=False)
    assert len(out) == 2
    assert out["h"].iloc[1] == hashlib.sha1(b'["y",null]').hexdigest()
    assert out["h"].iloc[0] == hashlib.sha1(b'["x","POINT (0 0)"]').hexdigest()


def test_add_hash_key_null_geometry_default_dropped():
    """drop_null_geometry defaults to True when geometry is hashed."""
    df = GeoDataFrame({"v": ["x", "y"]}, geometry=[Point(0, 0), None], crs=3005)
    out = fcd.add_hash_key(df, "h", fields=["v", "geometry"])
    assert list(out["v"]) == ["x"]


def test_add_hash_key_null_geometry_shared_attributes_are_duplicates():
    """Two null-geometry records sharing all other hashed fields get the same
    hash - the existing duplicate case."""
    df = GeoDataFrame(
        {"v": ["x", "y", "y"]}, geometry=[Point(0, 0), None, None], crs=3005
    )
    with pytest.raises(ValueError, match="Duplicate values for output hash"):
        fcd.add_hash_key(df, "h", fields=["v", "geometry"], drop_null_geometry=False)
    out = fcd.add_hash_key(
        df,
        "h",
        fields=["v", "geometry"],
        drop_null_geometry=False,
        allow_duplicates=True,
    )
    assert out["h"].iloc[1] == out["h"].iloc[2]


def test_add_hash_key_null_geometry_geometry_only_raises():
    """A geometry-only hash has nothing to key a null geometry on."""
    df = GeoDataFrame({"v": ["x", "y"]}, geometry=[Point(0, 0), None], crs=3005)
    with pytest.raises(
        ValueError, match="Cannot hash null geometries on geometry alone"
    ):
        fcd.add_hash_key(df, "h", fields=["geometry"], drop_null_geometry=False)


def test_compare_null_geometry_in_both_unchanged():
    """A record with no geometry in either source, and no attribute change,
    is UNCHANGED - see https://github.com/bcgov/FIT_changedetector/issues/140.
    Missing -> present still counts as a geometry change."""
    df_a = GeoDataFrame(
        {"id": [1, 2, 3, 4], "v": ["x", "y", "z", "w"]},
        geometry=[Point(0, 0), None, None, Point(1, 1)],
        crs=3005,
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3, 4], "v": ["x", "y", "q", "w"]},
        geometry=[Point(0, 0), None, Point(5, 5), None],
        crs=3005,
    )
    diff = fcd.compare(df_a, df_b, "id")
    assert sorted(diff["UNCHANGED"]["id"]) == [1, 2]
    assert list(diff["MODIFIED_BOTH"]["id"]) == [3]
    assert list(diff["MODIFIED_GEOM"]["id"]) == [4]
    assert len(diff["MODIFIED_ATTR"]) == 0


def test_compare_z_changes():
    """Z is compared too, within the precision - see
    https://github.com/bcgov/FIT_changedetector/issues/177"""
    square = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
    # the same ring, starting at another vertex
    square_b = [(1, 0), (1, 1), (0, 1), (0, 0), (1, 0)]

    def z(coords, zs):
        return [(x, y, zs.get((x, y), 1)) for x, y in coords]

    df_a = GeoDataFrame(
        {"id": [1, 2, 3, 4, 5, 6], "v": ["a"] * 6},
        geometry=[
            Point(1, 2, 10),
            LineString([(0, 0, 1), (1, 1, 1)]),
            Polygon(z(square, {})),
            Point(1, 2, 10),
            Polygon(z(square, {})),
            Point(1, 2, 10),
        ],
        crs=3005,
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3, 4, 5, 6], "v": ["a"] * 5 + ["b"]},
        geometry=[
            Point(1, 2, 99),  # Z changed
            LineString([(0, 0, 1), (1, 1, 5)]),  # Z changed at one vertex
            Polygon(z(square_b, {(1, 1): 5})),  # Z changed, vertices reordered
            Point(1, 2, 10.001),  # Z changed within the precision
            Polygon(z(square_b, {})),  # vertices reordered only
            Point(1, 2, 99),  # Z and an attribute changed
        ],
        crs=3005,
    )
    diff = fcd.compare(df_a, df_b, "id")
    assert sorted(diff["MODIFIED_GEOM"]["id"]) == [1, 2, 3]
    assert sorted(diff["UNCHANGED"]["id"]) == [4, 5]
    assert list(diff["MODIFIED_BOTH"]["id"]) == [6]


def test_compare_z_added_or_missing():
    """Z in one source and not the other is a geometry change; Z missing (NaN)
    in both is not"""
    df_a = GeoDataFrame(
        {"id": [1, 2, 3]},
        geometry=[Point(1, 2), Point(1, 2, 5), Point(1, 2, numpy.nan)],
        crs=3005,
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3]},
        geometry=[Point(1, 2, 5), Point(1, 2), Point(1, 2, numpy.nan)],
        crs=3005,
    )
    diff = fcd.compare(df_a, df_b, "id")
    assert sorted(diff["MODIFIED_GEOM"]["id"]) == [1, 2]
    assert list(diff["UNCHANGED"]["id"]) == [3]


def test_compare_hash_key_null_geometry_kept():
    """Records without geometry are tracked through a hash-keyed diff when
    drop_null_geometry=False: unchanged if their hashed attributes are
    unchanged, otherwise (a different hash) deleted + new."""
    df_a = GeoDataFrame(
        {"v": ["x", "y", "z"]}, geometry=[Point(0, 0), None, None], crs=3005
    )
    df_b = GeoDataFrame(
        {"v": ["x", "y", "q"]}, geometry=[Point(0, 0), None, None], crs=3005
    )
    fields = ["v", "geometry"]
    df_a = fcd.add_hash_key(df_a, "h", fields=fields, drop_null_geometry=False)
    df_b = fcd.add_hash_key(df_b, "h", fields=fields, drop_null_geometry=False)
    diff = fcd.compare(df_a, df_b, "h")
    assert sorted(diff["UNCHANGED"]["v"]) == ["x", "y"]
    assert list(diff["DELETED"]["v"]) == ["z"]
    assert list(diff["NEW"]["v"]) == ["q"]
    for k in ["MODIFIED_ATTR", "MODIFIED_GEOM", "MODIFIED_BOTH"]:
        assert len(diff[k]) == 0


def test_add_hash_key_missing_field_hints_geometry_name():
    """A misnamed field (eg "Shape"/"SHAPE" from ArcGIS habit, when this
    source's geometry column is actually named something else) raises with a
    hint at the dataset's real geometry field name, rather than a bare
    "field not present" error (or, previously, an unvalidated raw KeyError).
    """
    df = geopandas.read_file("tests/data/parks_a.geojson")
    with pytest.raises(
        ValueError, match=r"Field\(s\) \['Shape'\].*geometry field is named 'geometry'"
    ):
        fcd.add_hash_key(df, "test_hash", fields=["park_name", "Shape"])


def test_add_hash_ll(caplog):
    df = geopandas.read_file("tests/data/parks_a.geojson").to_crs("EPSG:4326")
    df = fcd.add_hash_key(df, "test_hash", fields=["geometry"])
    assert (
        "Data is projected in degrees, default precision of 0.01m specified. Adjusting to .0000001 degrees"
        in caplog.text
    )


def test_diff():
    df_a = geopandas.read_file("tests/data/parks_a.geojson")
    df_b = geopandas.read_file("tests/data/parks_b.geojson")
    d = fcd.compare(df_a, df_b, primary_key="id")
    assert len(d["NEW"] == 1)
    assert len(d["DELETED"] == 1)
    assert len(d["UNCHANGED"] == 1)
    assert len(d["MODIFIED_BOTH"] == 1)
    assert len(d["MODIFIED_ATTR"] == 4)
    assert len(d["MODIFIED_GEOM"] == 1)


def test_diff_primary_key_and_hash_fields_raises():
    """hash_fields has no effect once a primary_key is supplied - the
    combination is rejected rather than silently ignored."""
    with pytest.raises(
        ValueError, match="has no effect when a primary_key is supplied"
    ):
        _json_summary(
            "tests/data/parks_a.geojson",
            "tests/data/parks_b.geojson",
            primary_key="id",
            hash_fields=["name"],
        )


def test_diff_allow_duplicates_reports_duplicates(gdf):
    """With allow_duplicates, compare drops all but the first occurrence of a
    duplicated primary key (per source) and returns the dropped records under
    "DUPLICATES", tagged by which source (suffix_a/suffix_b) they came from.
    """
    df_a = gdf.copy()
    df_a.loc[1, "pk"] = df_a.loc[0, "pk"]  # duplicate pk in source a only
    df_b = gdf.copy()
    d = fcd.compare(df_a, df_b, primary_key="pk", allow_duplicates=True)
    assert len(d["DUPLICATES"]) == 1
    assert d["DUPLICATES"]["pk"].iloc[0] == df_a.loc[0, "pk"]
    assert d["DUPLICATES"]["_fcd_source_"].iloc[0] == "a"


# for modified attr output, retain only columns with changes
def test_diff_modified_columns(gdf):
    df_a = gdf.copy()
    df_b = gdf.copy()
    df_b.at[2, "col2"] = "uuu"
    d = fcd.compare(df_a, df_b, primary_key="pk")
    assert list(d["MODIFIED_ATTR"].columns) == ["pk", "col2_a", "col2_b", "geometry"]
    df_b.at[2, "geometry"] = Point(10, 10)
    d = fcd.compare(df_a, df_b, primary_key="pk")
    assert list(d["MODIFIED_BOTH"].columns) == ["pk", "col2_a", "col2_b", "geometry"]


# check that output schemas match input schemas
def test_diff_source_columns(gdf):
    df_a = gdf.copy()
    df_b = gdf.copy()
    df_b.loc[:, "C"] = df_b.loc[:, "col1"]  # different schema in source b
    d = fcd.compare(df_a, df_b, primary_key="pk")
    # additions - schema b
    assert list(d["NEW"].columns) == list(df_b.columns)
    # deleted - schema a
    assert list(d["DELETED"].columns) == list(df_a.columns)
    # unchanged - schema a
    assert list(d["UNCHANGED"].columns) == list(df_a.columns)
    # modified geometries - schema b
    assert list(d["MODIFIED_GEOM"].columns) == list(df_b.columns)


def test_compare_different_geometry_column_names():
    """df_a's and df_b's own geometry columns can be named differently -
    only possible for a GeoParquet source, which preserves its own internal
    column name on read rather than being normalized to "geometry" like
    every other format (eg via geopandas.read_file()/pyogrio). compare must
    still produce correct results, keeping each schema-preserving output's
    own geometry column name rather than crashing or silently producing the
    wrong schema.
    """
    df_a = GeoDataFrame(
        {"id": [1, 2]}, geometry=[Point(0, 0), Point(1, 1)], crs="EPSG:3005"
    )
    df_b = GeoDataFrame(
        {"id": [1, 2]}, geometry=[Point(0, 0), Point(2, 2)], crs="EPSG:3005"
    ).rename_geometry("geom")
    d = fcd.compare(df_a, df_b, primary_key="id")
    assert len(d["UNCHANGED"]) == 1
    assert len(d["MODIFIED_GEOM"]) == 1
    # MODIFIED_GEOM has "same schema as dataset b" - df_b's own geometry
    # field name ("geom"), not a hardcoded "geometry"
    assert list(d["MODIFIED_GEOM"].columns) == list(df_b.columns)
    assert d["MODIFIED_GEOM"].geometry.name == "geom"
    assert d["MODIFIED_GEOM"]["geom"].iloc[0] == Point(2, 2)


def test_compare_different_geometry_column_names_duplicates():
    """DUPLICATES combines rows from both sources into one table, so needs a
    single consistent geometry column even when df_a/df_b's own geometry
    columns are named differently.
    """
    df_a = GeoDataFrame(
        {"id": [1, 1, 2], "n": ["a0", "a1", "a2"]},
        geometry=[Point(0, 0), Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"id": [1, 2], "n": ["a0", "a2"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    ).rename_geometry("geom")
    d = fcd.compare(df_a, df_b, primary_key="id", allow_duplicates=True)
    assert len(d["DUPLICATES"]) == 1
    assert d["DUPLICATES"].geometry.name == "geometry"
    assert d["DUPLICATES"]["_fcd_source_"].iloc[0] == "a"


def test_compare_files_geoparquet_different_geometry_column_names(tmp_path):
    """compare_files must not crash writing results when the two GeoParquet
    sources preserve differently-named geometry columns - see
    test_compare_different_geometry_column_names.
    """
    df_a = GeoDataFrame(
        {"id": [1, 2]}, geometry=[Point(0, 0), Point(1, 1)], crs="EPSG:3005"
    )
    df_b = GeoDataFrame(
        {"id": [1, 2]}, geometry=[Point(0, 0), Point(2, 2)], crs="EPSG:3005"
    ).rename_geometry("geom")
    path_a = tmp_path / "diffgeomname_a.parquet"
    path_b = tmp_path / "diffgeomname_b.parquet"
    df_a.to_parquet(path_a)
    df_b.to_parquet(path_b)

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(str(path_a), str(path_b), results_file=out_file, primary_key="id")

    modified = geopandas.read_file(out_file, layer="MODIFIED_GEOM")
    assert len(modified) == 1
    assert next(iter(modified.geometry)) == Point(2, 2)


def test_diff_parquet_integer_nulls_without_pandas_metadata(tmp_path, capsys):
    """Parquet written without pandas metadata (eg by GDAL/duckdb) with nulls
    in an integer column - read_parquet alone would return float64, which
    doesn't match the same Integer field from an OGR source."""
    geom = [Point(0, 0), Point(1, 1), Point(2, 2)]
    df = GeoDataFrame({"id": [1, 2, 3], "n": [5, 6, 7]}, geometry=geom, crs="EPSG:3005")
    df["n"] = df["n"].astype("int32")
    df.to_file(tmp_path / "b.gpkg")

    df.to_parquet(tmp_path / "tmp.parquet")
    table = pyarrow.parquet.read_table(tmp_path / "tmp.parquet")
    table = table.set_column(
        table.schema.get_field_index("n"), "n", pyarrow.array([5, 6, None], "int32")
    )
    metadata = {k: v for k, v in table.schema.metadata.items() if k != b"pandas"}
    path_a = tmp_path / "a.parquet"
    pyarrow.parquet.write_table(table.replace_schema_metadata(metadata), path_a)
    assert geopandas.read_parquet(path_a)["n"].dtype == "float64"

    _json_summary(str(path_a), str(tmp_path / "b.gpkg"), primary_key="id")
    out = json.loads(capsys.readouterr().out)
    assert out["UNCHANGED"] == 2
    assert out["keys"]["MODIFIED_ATTR"] == [3]


def test_diff_ignore_columns_default():
    df_a = geopandas.read_file("tests/data/parks_a.geojson").rename(
        columns={"parkclasscode": "Shape_Area"}
    )
    df_b = geopandas.read_file("tests/data/parks_b.geojson").rename(
        columns={"parkclasscode": "Shape_Area"}
    )
    d = fcd.compare(df_a, df_b, primary_key="id", suffix_a="a")
    assert "Shape_Area_a" not in d["MODIFIED_BOTH"].columns
    assert "Shape_Area_a" not in d["MODIFIED_ATTR"].columns


def test_diff_ignore_columns(gdf):
    df_a = gdf.copy()
    df_b = gdf.copy()
    df_b.at[2, "col2"] = "uuu"
    d = fcd.compare(
        df_a,
        df_b,
        primary_key="pk",
        suffix_a="a",
        ignore_fields=["col2"],
    )
    assert "col2" not in d["MODIFIED_ATTR"].columns


def test_diff_ignore_pk(gdf):
    df_a = gdf.copy()
    df_b = gdf.copy()
    df_a = df_a.rename(columns={"pk": "fid"})
    df_b = df_b.rename(columns={"pk": "fid"})
    df_b.at[2, "col2"] = "uuu"
    with pytest.raises(ValueError):
        fcd.compare(
            df_a,
            df_b,
            primary_key="fid",
            suffix_a="a",
            ignore_fields=["fid"],
        )


def test_diff_ignore_fields_removes_all_matches_regardless_of_order():
    """Regression test: fields to ignore used to be dropped from `fields` by
    mutating the list while iterating over it, which silently skipped
    whichever entry followed a removed one, if it also matched. Ignoring 4 of
    6 fields guarantees, by pigeonhole, that at least two ignored fields are
    adjacent in `fields` however it ends up ordered - so this fails
    deterministically on the old code regardless of dict/set iteration
    order, rather than only on some field orderings."""
    df_a = pandas.DataFrame(
        {
            "pk": [1, 2],
            "col1": ["a", "a"],
            "col2": ["a", "a"],
            "col3": ["a", "a"],
            "col4": ["a", "a"],
            "col5": ["a", "a"],
        }
    )
    df_b = df_a.copy()
    # every column changes - without ignore_fields, all 5 would show up as
    # modified attributes
    for col in ["col1", "col2", "col3", "col4", "col5"]:
        df_b[col] = "b"
    d = fcd.compare(
        df_a,
        df_b,
        primary_key="pk",
        ignore_fields=["col1", "col2", "col3", "col4"],
    )
    modified_columns = set(d["MODIFIED_ATTR"].columns)
    for col in ["col1", "col2", "col3", "col4"]:
        assert f"{col}_a" not in modified_columns
        assert f"{col}_b" not in modified_columns
    assert "col5_a" in modified_columns
    assert "col5_b" in modified_columns


def test_diff_non_spatial():
    df_a = geopandas.read_file("tests/data/pets_1.csv")
    df_b = geopandas.read_file("tests/data/pets_2.csv")
    d = fcd.compare(df_a, df_b, primary_key="id")
    assert len(d["NEW"] == 1)
    assert len(d["DELETED"] == 1)
    assert len(d["UNCHANGED"] == 1)
    assert len(d["MODIFIED_ATTR"] == 1)
    assert d["MODIFIED_GEOM"].empty
    assert d["MODIFIED_BOTH"].empty


def test_precision():
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "id": 1,
                    "airport_name": "Heliport",
                    "description": "heliport",
                    "locality": "Victoria",
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": [1193726.622830011881888, 381604.069862816773821],
                },
            },
            {
                "type": "Feature",
                "properties": {
                    "id": 2,
                    "airport_name": "Harbour Airport",
                    "description": "water aerodrome",
                    "locality": "Victoria",
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": [1194901.506376262987033, 382257.742864987929352],
                },
            },
        ],
    }
    df_a = geopandas.GeoDataFrame.from_features(geojson, crs="EPSG:3005")
    # make a copy and reduce precision of the copy, rounding to nearest .1m
    df_b = df_a.copy()
    df_b["geometry"] = df_b.geometry.set_precision(0.1)
    # compare with .001 precision - every geom changes
    diff_high_precision = fcd.compare(df_a, df_b, primary_key="id", precision=0.001)[
        "MODIFIED_GEOM"
    ]
    # compare with 1m precision - no changes
    diff_low_precision = fcd.compare(df_a, df_b, primary_key="id", precision=1)[
        "MODIFIED_GEOM"
    ]
    assert len(diff_high_precision) == 2
    assert len(diff_low_precision) == 0


def test_diff_geom_vertex_order_and_winding_not_modified():
    """Vertex order / ring winding differences alone are not flagged as modified.

    compare() normalizes geometries before comparing (see its use of
    .normalize().geom_equals_exact()), so it matches topological equality
    (GeoSeries.geom_equals) rather than raw vertex-order-sensitive equality
    (geom_equals_exact/geom_equals_identical without normalizing first).
    """
    square = Polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    rotated_start = Polygon([(10, 0), (10, 10), (0, 10), (0, 0), (10, 0)])
    reversed_winding = Polygon([(0, 10), (10, 10), (10, 0), (0, 0), (0, 10)])

    gs_a = geopandas.GeoSeries([square, square])
    gs_b = geopandas.GeoSeries([rotated_start, reversed_winding])
    # topologically identical regardless of vertex order/winding
    assert list(gs_a.geom_equals(gs_b)) == [True, True]
    # but not structurally/positionally identical without normalizing first
    assert list(gs_a.geom_equals_exact(gs_b, 0)) == [False, False]
    assert list(gs_a.geom_equals_identical(gs_b)) == [False, False]

    df_a = GeoDataFrame({"id": [1, 2], "geometry": [square, square]}, crs="EPSG:3005")
    df_b = GeoDataFrame(
        {"id": [1, 2], "geometry": [rotated_start, reversed_winding]}, crs="EPSG:3005"
    )
    d = fcd.compare(df_a, df_b, primary_key="id")
    assert len(d["UNCHANGED"]) == 2
    assert len(d["MODIFIED_GEOM"]) == 0


def test_diff_geom_extra_vertex_flagged_modified():
    """An added vertex on an existing edge (same shape/area, no topological
    change) is still flagged MODIFIED_GEOM.

    compare() checks geometries with geom_equals_exact (positional, vertex-count
    sensitive), not the topological geom_equals, so a change to the vertex
    list alone is detected even though GeoSeries.geom_equals considers the
    two geometries equal (same point set/shape).
    """
    square = Polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    extra_vertex = Polygon([(0, 0), (5, 0), (10, 0), (10, 10), (0, 10), (0, 0)])

    gs_a = geopandas.GeoSeries([square])
    gs_b = geopandas.GeoSeries([extra_vertex])
    # same shape/point-set...
    assert list(gs_a.geom_equals(gs_b)) == [True]
    # ...but not the same vertex list, even after normalizing
    assert list(gs_a.normalize().geom_equals_exact(gs_b.normalize(), 0)) == [False]

    df_a = GeoDataFrame({"id": [1], "geometry": [square]}, crs="EPSG:3005")
    df_b = GeoDataFrame({"id": [1], "geometry": [extra_vertex]}, crs="EPSG:3005")
    d = fcd.compare(df_a, df_b, primary_key="id")
    assert len(d["MODIFIED_GEOM"]) == 1
    assert len(d["UNCHANGED"]) == 0


def test_diff_geom_tiny_shift_within_precision_not_modified():
    """A coordinate shift smaller than the comparison precision is treated as
    unchanged, even though strict equality (geom_equals/geom_equals_identical)
    considers the geometries different.

    geom_equals_exact's numeric tolerance is what compare relies on for
    float-noise tolerant comparison - geom_equals/geom_equals_identical have
    no such tolerance.
    """
    square = Polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    tiny_shift = Polygon([(0, 0), (10, 0.001), (10, 10), (0, 10), (0, 0)])

    gs_a = geopandas.GeoSeries([square])
    gs_b = geopandas.GeoSeries([tiny_shift])
    assert list(gs_a.geom_equals(gs_b)) == [False]
    assert list(gs_a.geom_equals_identical(gs_b)) == [False]
    assert list(gs_a.geom_equals_exact(gs_b, 0.01)) == [True]

    df_a = GeoDataFrame({"id": [1], "geometry": [square]}, crs="EPSG:3005")
    df_b = GeoDataFrame({"id": [1], "geometry": [tiny_shift]}, crs="EPSG:3005")
    d = fcd.compare(df_a, df_b, primary_key="id", precision=0.01)
    assert len(d["UNCHANGED"]) == 1
    assert len(d["MODIFIED_GEOM"]) == 0


def test_nullable_columns(tmp_path):
    """Integer and string columns with nulls should use pandas nullable dtypes."""
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"id": 1, "count": 5, "name": "Alice"},
                "geometry": {"type": "Point", "coordinates": [0, 0]},
            },
            {
                "type": "Feature",
                "properties": {"id": 2, "count": None, "name": None},
                "geometry": {"type": "Point", "coordinates": [1, 1]},
            },
        ],
    }
    path = tmp_path / "nullable.geojson"
    path.write_text(json.dumps(geojson))

    df = geopandas.read_file(str(path))
    # Without fix: null forces integer column to float64
    assert df["count"].dtype == "float64"

    from fit_changedetector.changedetector import _cast_dtypes

    df = _cast_dtypes(df, str(path))
    # After fix: nullable types, nulls preserved
    assert df["count"].dtype == "Int32"
    assert df["name"].dtype == "string"
    assert pandas.isna(df.loc[df["id"] == 2, "count"].iloc[0])
    assert pandas.isna(df.loc[df["id"] == 2, "name"].iloc[0])


def test_invalid_diff_precision(gdf):
    df_a = gdf.copy()
    df_b = gdf.copy()
    df_b.at[2, "col2"] = "uuu"
    with pytest.raises(ValueError):
        fcd.compare(df_a, df_b, primary_key="pk", precision=999)


def _spatial_gdf():
    """A small, valid, CRS-set GeoDataFrame - a base for
    _validate_and_prepare_diff_inputs tests to mutate to break one rule.
    """
    return GeoDataFrame(
        {
            "pk": [1, 2, 3],
            "col1": ["a", "b", "c"],
            "geometry": [Point(0, 0), Point(1, 1), Point(2, 2)],
        },
        crs="EPSG:3005",
    )


def test_validate_diff_inputs_spatial_mismatch():
    df_a = _spatial_gdf()
    df_b = pandas.DataFrame(df_a.drop(columns="geometry"))
    with pytest.raises(TypeError, match="source 1"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 0.01)
    with pytest.raises(TypeError, match="source 2"):
        _validate_and_prepare_diff_inputs(df_b, df_a, "pk", [], [], 0.01)


def test_validate_diff_inputs_invalid_precision():
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    with pytest.raises(ValueError, match="Precision"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 999)


def test_validate_diff_inputs_pk_in_ignore_fields():
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    with pytest.raises(ValueError, match="cannot be used as a primary key"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], ["pk"], 0.01)


def test_validate_diff_inputs_pk_missing():
    df_a = _spatial_gdf()
    df_b = _spatial_gdf().rename(columns={"pk": "fid"})
    with pytest.raises(ValueError, match="must be present in both datasets"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 0.01)


def test_validate_diff_inputs_fields_not_common():
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    with pytest.raises(ValueError, match="not common to both datasets"):
        _validate_and_prepare_diff_inputs(
            df_a, df_b, "pk", ["nonexistent_field"], [], 0.01
        )


def test_validate_diff_inputs_dtype_mismatch():
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_b["col1"] = df_b["col1"].astype("string")
    assert df_a["col1"].dtype != df_b["col1"].dtype
    with pytest.raises(ValueError, match="Field types do not match"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 0.01)


def test_compare_integer_width_mismatch_warns(caplog):
    """Integer fields of differing width (including the primary key) are
    compared as their smallest common type (here Int64), with a warning,
    rather than rejected (#128)."""
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["count"] = pandas.array([1, 2, 3], dtype="Int32")
    df_b["count"] = pandas.array([1, 2, 30], dtype="Int64")
    df_a["pk"] = df_a["pk"].astype("int16")
    df_b["pk"] = df_b["pk"].astype("Int64")
    with caplog.at_level("WARNING"):
        diff = fcd.compare(df_a, df_b, "pk")
    assert "Integer field types differ, comparing as Int64. count" in caplog.text
    assert "Integer field types differ, comparing as Int64. pk" in caplog.text
    assert len(diff["UNCHANGED"]) == 2
    assert diff["MODIFIED_ATTR"]["pk"].tolist() == [3]


@pytest.mark.parametrize(
    "dtype_a, dtype_b, expected",
    [
        ("Int16", "Int32", "Int32"),
        ("Int32", "Int64", "Int64"),
        ("int32", "Int32", "Int32"),
        ("UInt8", "UInt16", "UInt16"),
        ("UInt16", "Int16", "Int32"),
        ("uint32", "Int32", "Int64"),
        ("uint64", "Int64", None),
    ],
)
def test_common_int_dtype(dtype_a, dtype_b, expected):
    """Integers of differing width are compared as the smallest type holding
    both - there is none for uint64 with a signed type."""
    assert (
        _common_int_dtype(
            pandas.api.types.pandas_dtype(dtype_a),
            pandas.api.types.pandas_dtype(dtype_b),
        )
        == expected
    )


def test_compare_files_integer_width_mismatch_stays_integer(tmp_path):
    """Int16 vs Int32 is compared (and written) as Int32 - not widened to
    Int64, which the .gdb diff layers would store as Float64."""
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["pk"] = df_b["pk"] = numpy.array([1, 2, 3], dtype="int32")
    df_a["count"] = numpy.array([1, 2, 3], dtype="int16")
    df_b["count"] = numpy.array([1, 2, 30], dtype="int32")
    path_a, path_b = tmp_path / "a.gpkg", tmp_path / "b.gpkg"
    df_a.to_file(path_a)
    df_b.to_file(path_b)
    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(str(path_a), str(path_b), results_file=out_file, primary_key="pk")
    modified = pyogrio.read_dataframe(out_file, layer="MODIFIED_ATTR")
    assert modified["count_a"].dtype == "int32"
    assert modified["count_b"].dtype == "int32"


def test_compare_files_int64_written_exactly(tmp_path):
    """64-bit integers above 2**53 (not exactly representable as Float64) are
    written to every .gdb layer as Integer64, unchanged."""
    big = 2**53 + 1
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["pk"] = numpy.array([big, big + 2, big + 4], dtype="int64")
    df_b["pk"] = numpy.array([big, big + 2, big + 6], dtype="int64")
    df_b.loc[0, "col1"] = "changed"
    path_a, path_b = tmp_path / "a.gpkg", tmp_path / "b.gpkg"
    df_a.to_file(path_a)
    df_b.to_file(path_b)
    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a),
        str(path_b),
        results_file=out_file,
        primary_key="pk",
        write_sources=True,
    )
    expected = {
        "NEW": [big + 6],
        "DELETED": [big + 4],
        "MODIFIED_ATTR": [big],
        "source_a": [big, big + 2, big + 4],
    }
    for layer, pks in expected.items():
        assert pyogrio.read_info(out_file, layer=layer)["dtypes"][0] == "int64"
        assert pyogrio.read_dataframe(out_file, layer=layer)["pk"].tolist() == pks


def test_compare_uint64_vs_signed_rejected():
    """No integer type holds both uint64 and a signed type - still raises."""
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["count"] = numpy.array([1, 2, 3], dtype="uint64")
    df_b["count"] = pandas.array([1, 2, 3], dtype="Int64")
    with pytest.raises(ValueError, match="Field types do not match"):
        fcd.compare(df_a, df_b, "pk")


def test_compare_unsigned_primary_key_width_mismatch():
    """An unsigned primary key (eg from parquet) vs Int64 - results are joined
    back to the full-schema sources on the key, which must be widened there too.
    """
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["pk"] = df_a["pk"].astype("uint16")
    df_b["pk"] = pandas.array([1, 2, 4], dtype="Int64")
    diff = fcd.compare(df_a, df_b, "pk")
    assert diff["UNCHANGED"]["pk"].tolist() == [1, 2]
    assert diff["NEW"]["pk"].tolist() == [4]
    assert diff["DELETED"]["pk"].tolist() == [3]


def test_compare_integer_width_mismatch_strict_types_rejected():
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["count"] = pandas.array([1, 2, 3], dtype="Int32")
    df_b["count"] = pandas.array([1, 2, 3], dtype="Int64")
    with pytest.raises(ValueError, match="Field types do not match"):
        fcd.compare(df_a, df_b, "pk", strict_types=True)


def test_validate_diff_inputs_integer_vs_float_rejected():
    """Only integer width differences are tolerated - int vs float still raises."""
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_a["count"] = pandas.array([1, 2, 3], dtype="Int32")
    df_b["count"] = [1.0, 2.0, 3.0]
    with pytest.raises(ValueError, match="Field types do not match"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 0.01)


def test_validate_diff_inputs_geometry_type_mismatch_not_rejected():
    """A record whose geometry base type differs between sources (e.g. a
    point in df_a replaced by a polygon in df_b) is not rejected outright -
    it's presumed intentional (e.g. every feature has changed type) and
    simply reported as a geometry change rather than raising.
    """
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_b.loc[0, "geometry"] = Polygon([(0, 0), (1, 0), (1, 1), (0, 0)])
    _, _, _, _, _, spatial, _, _ = _validate_and_prepare_diff_inputs(
        df_a, df_b, "pk", [], [], 0.01
    )
    assert spatial


def test_single_vs_multipart_across_sources_unchanged():
    """A feature stored single-part in one source and multi-part in the other
    is unchanged
    """
    df_a = _spatial_gdf()
    df_b = _spatial_gdf()
    df_b["geometry"] = [MultiPoint([p]) for p in df_a.geometry]
    diff = fcd.compare(df_a, df_b, "pk")
    assert len(diff["UNCHANGED"]) == 3
    assert len(diff["MODIFIED_GEOM"]) == 0


def test_single_vs_multipart_no_promote_multi_modified():
    """With promote_multi=False, geometries are compared as-is - a feature
    stored single-part in one source and multi-part in the other is modified
    """
    df_a = _spatial_gdf()
    df_b = _spatial_gdf()
    df_b["geometry"] = [MultiPoint([p]) for p in df_a.geometry]
    diff = fcd.compare(df_a, df_b, "pk", promote_multi=False)
    assert len(diff["UNCHANGED"]) == 0
    assert len(diff["MODIFIED_GEOM"]) == 3


def test_compare_promote_multi_does_not_modify_inputs():
    """Promotion happens on copies - the caller's dataframes keep their
    original geometries, so a second comparison of the same data is correct.
    See https://github.com/bcgov/FIT_changedetector/issues/146."""
    df_a = GeoDataFrame({"id": [1]}, geometry=[Point(0, 0)], crs="EPSG:3005")
    df_b = GeoDataFrame({"id": [1]}, geometry=[MultiPoint([(0, 0)])], crs="EPSG:3005")
    diff = fcd.compare(df_a, df_b, "id")
    assert len(diff["UNCHANGED"]) == 1
    assert df_a.geometry.iloc[0].geom_type == "Point"
    assert df_b.geometry.iloc[0].geom_type == "MultiPoint"

    diff = fcd.compare(df_a, df_b, "id", promote_multi=False)
    assert list(diff["MODIFIED_GEOM"]["id"]) == [1]


def _write_single_vs_multipart_sources(tmp_path):
    """Write source a (points) and source b (the same points, one stored as
    a MultiPoint) to GeoJSON, returning their paths."""
    df_a = _spatial_gdf()
    df_b = _spatial_gdf()
    df_b.loc[2, "geometry"] = MultiPoint([(2, 2)])
    path_a, path_b = tmp_path / "a.geojson", tmp_path / "b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")
    return str(path_a), str(path_b)


def test_summary_no_promote_multi(tmp_path, capsys):
    path_a, path_b = _write_single_vs_multipart_sources(tmp_path)
    _json_summary(path_a, path_b, primary_key="pk")
    assert json.loads(capsys.readouterr().out)["MODIFIED_GEOM"] == 0
    _json_summary(path_a, path_b, primary_key="pk", promote_multi=False)
    assert json.loads(capsys.readouterr().out)["MODIFIED_GEOM"] == 1


def test_compare_files_no_promote_multi_mixed_single_multipart(tmp_path):
    """With promote_multi=False, mixed single/multipart sources still write
    to .gdb (promoted to multipart on write), with the single vs multipart
    feature reported as MODIFIED_GEOM."""
    path_a, path_b = _write_single_vs_multipart_sources(tmp_path)
    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        path_a,
        path_b,
        results_file=out_file,
        primary_key="pk",
        promote_multi=False,
        write_sources=True,
    )
    assert len(geopandas.read_file(out_file, layer="MODIFIED_GEOM")) == 1
    source_b = geopandas.read_file(out_file, layer="source_b")
    assert set(source_b.geom_type) == {"MultiPoint"}


def test_mixed_single_multipart_with_other_base_type_promoted():
    """Single/multipart mixing is detected even when another base type is
    also present (e.g. Point + MultiPoint + Polygon)."""
    df_a = _spatial_gdf()
    df_b = _spatial_gdf()
    df_b.loc[1, "geometry"] = MultiPoint([(1, 1)])
    df_b.loc[2, "geometry"] = Polygon([(0, 0), (1, 0), (1, 1), (0, 0)])
    diff = fcd.compare(df_a, df_b, "pk")
    assert len(diff["UNCHANGED"]) == 2
    assert len(diff["MODIFIED_GEOM"]) == 1


def test_compare_unsupported_geometry_type_rejected():
    """Unsupported geometry types are rejected for direct compare() callers
    too, not just sources read via OGR (see _check_geometry_type)."""
    df_a, df_b = _spatial_gdf(), _spatial_gdf()
    df_b.loc[0, "geometry"] = GeometryCollection([Point(0, 0)])
    with pytest.raises(ValueError, match="GeometryCollection"):
        fcd.compare(df_a, df_b, "pk")


def _write_mixed_base_type_sources(tmp_path):
    """Write source a (all points) and source b (points + a polygon) to
    GeoJSON, returning their paths."""
    df_a = _spatial_gdf()
    df_b = _spatial_gdf()
    df_b.loc[2, "geometry"] = Polygon([(0, 0), (1, 0), (1, 1), (0, 0)])
    path_a, path_b = tmp_path / "a.geojson", tmp_path / "b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")
    return str(path_a), str(path_b)


def test_compare_files_mixed_base_types_rejected(tmp_path):
    """A source mixing geometry base types (Point + Polygon) can't be written
    to .gdb (one geometry type per layer), so compare_files rejects it."""
    path_a, path_b = _write_mixed_base_type_sources(tmp_path)
    with pytest.raises(ValueError, match="mix geometry types"):
        fcd.compare_files(
            path_a, path_b, results_file=str(tmp_path / "out.gdb"), primary_key="pk"
        )


def test_compare_files_different_base_types_between_sources_rejected(tmp_path):
    """Sources that are each a single, but different, base type (all points
    vs all polygons) are also rejected - some outputs (e.g. DUPLICATES)
    combine records from both sources into one .gdb layer."""
    df_a = _spatial_gdf()
    df_b = _spatial_gdf()
    df_b["geometry"] = [
        Polygon([(x, x), (x + 1, x), (x + 1, x + 1), (x, x)]) for x in range(3)
    ]
    path_a, path_b = tmp_path / "a.geojson", tmp_path / "b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")
    with pytest.raises(ValueError, match="mix geometry types"):
        fcd.compare_files(
            str(path_a),
            str(path_b),
            results_file=str(tmp_path / "out.gdb"),
            primary_key="pk",
        )


def test_summary_mixed_base_types_allowed(tmp_path, capsys):
    """Mixed base types are only rejected for .gdb output - the JSON summary
    reports the changed-type feature as a geometry modification."""
    path_a, path_b = _write_mixed_base_type_sources(tmp_path)
    _json_summary(path_a, path_b, primary_key="pk")
    out = json.loads(capsys.readouterr().out)
    assert out["MODIFIED_GEOM"] == 1


def test_validate_diff_inputs_crs_mismatch():
    df_a = _spatial_gdf()
    df_b = _spatial_gdf().to_crs("EPSG:4326")
    with pytest.raises(ValueError, match="Coordinate reference systems"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 0.01)


def test_validate_diff_inputs_duplicate_primary_key():
    df_a = _spatial_gdf()
    df_a.loc[1, "pk"] = 1  # now duplicates row 0's pk
    df_b = _spatial_gdf()
    with pytest.raises(ValueError, match="Duplicate values exist"):
        _validate_and_prepare_diff_inputs(df_a, df_b, "pk", [], [], 0.01)


def test_validate_diff_inputs_duplicate_primary_key_allow_duplicates():
    df_a = _spatial_gdf()
    df_a.loc[1, "pk"] = 1  # now duplicates row 0's pk (col1 still "b")
    df_b = _spatial_gdf()
    (
        out_a,
        out_b,
        src_a,
        _src_b,
        _fields,
        _spatial,
        duplicates_a,
        duplicates_b,
    ) = _validate_and_prepare_diff_inputs(
        df_a, df_b, "pk", [], [], 0.01, allow_duplicates=True
    )
    # first occurrence of the duplicated pk (row 0, col1="a") is kept, the
    # second (row 1, col1="b") is dropped, from both the filtered and *_src
    # copies
    assert sorted(out_a["pk"]) == [1, 3]
    assert out_a[out_a["pk"] == 1]["col1"].iloc[0] == "a"
    assert sorted(src_a["pk"]) == [1, 3]
    assert src_a[src_a["pk"] == 1]["col1"].iloc[0] == "a"
    # df_b is untouched
    assert sorted(out_b["pk"]) == [1, 2, 3]
    # the dropped record (row 1, col1="b") is returned separately
    assert len(duplicates_a) == 1
    assert duplicates_a["pk"].iloc[0] == 1
    assert duplicates_a["col1"].iloc[0] == "b"
    assert len(duplicates_b) == 0


def test_validate_diff_inputs_prepares_outputs():
    """Happy-path: check the actual returned values, not just that no error
    was raised - esri area/length fields dropped, geometry column renamed to
    "geometry", fields defaulted to common columns, and *_src copies retain
    the full, unfiltered original schema.
    """
    data = {
        "pk": [1, 2],
        "col1": ["a", "b"],
        "SHAPE_Area": [10.0, 20.0],
        "geom": [Point(0, 0), Point(1, 1)],
    }
    df_a = GeoDataFrame(data, crs="EPSG:3005", geometry="geom")
    df_b = GeoDataFrame(data, crs="EPSG:3005", geometry="geom")

    out_a, _, src_a, src_b, fields, spatial, _, _ = _validate_and_prepare_diff_inputs(
        df_a, df_b, "pk", None, None, 0.01
    )
    assert spatial is True
    assert sorted(fields) == ["col1", "geometry", "pk"]
    assert "SHAPE_Area" not in out_a.columns
    assert out_a.geometry.name == "geometry"
    # source copies retain the full, unfiltered original schema
    assert list(src_a.columns) == ["pk", "col1", "SHAPE_Area", "geom"]
    assert list(src_b.columns) == ["pk", "col1", "SHAPE_Area", "geom"]


def test_validate_diff_inputs_non_spatial_ok():
    df_a = pandas.DataFrame({"pk": [1, 2], "col1": ["a", "b"]})
    df_b = pandas.DataFrame({"pk": [1, 2], "col1": ["a", "b"]})
    _, _, _, _, fields, spatial, _, _ = _validate_and_prepare_diff_inputs(
        df_a, df_b, "pk", None, None, 0.01
    )
    assert spatial is False
    assert sorted(fields) == ["col1", "pk"]


def test_unsupported_geometry_type_rejected(tmp_path):
    """GeometryCollection is not one of the supported geometry types and is
    rejected rather than silently compared. Used here as a stand-in for any
    unsupported type, since shapely has no curve geometry classes to construct
    a real curve-typed fixture with - see _check_geometry_type in
    changedetector.py for why curve types specifically are also rejected.

    https://github.com/bcgov/FIT_changedetector/issues/66
    """
    gdf = GeoDataFrame(
        {"id": [1]},
        geometry=[
            GeometryCollection([Point(0, 0), Polygon([(0, 0), (1, 0), (1, 1), (0, 0)])])
        ],
        crs="EPSG:3005",
    )
    path = tmp_path / "geometrycollection.geojson"
    gdf.to_file(path, driver="GeoJSON")

    with pytest.raises(ValueError, match="GeometryCollection"):
        fcd.compare_files(
            str(path),
            "tests/data/parks_b.geojson",
            results_file=str(tmp_path / "out.gdb"),
            primary_key="id",
        )


def test_mixed_single_multipart_geometry_type_allowed(tmp_path):
    """A layer mixing single/multipart geometries of the same base type (e.g.
    Point + MultiPoint) reports geometry_type "Unknown" from pyogrio.read_info -
    this is a legitimate, already-supported case (see promote_to_multi) and must
    not be rejected by the unsupported/curve geometry type check.
    """
    points = [Point(0, 0), MultiPoint([(1, 1), (2, 2)])]
    df_a = GeoDataFrame({"id": [1, 2]}, geometry=points, crs="EPSG:3005")
    df_b = GeoDataFrame({"id": [1, 2]}, geometry=points, crs="EPSG:3005")
    path_a = tmp_path / "mixed_a.geojson"
    path_b = tmp_path / "mixed_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    fcd.compare_files(
        str(path_a),
        str(path_b),
        results_file=str(tmp_path / "out.gdb"),
        primary_key="id",
    )


def test_compare_files_mixed_multipart_no_primary_key_writes_ok(tmp_path):
    """Regression test for a real-world crash: a source mixing single/multipart
    geometries of the same base type (e.g. a shapefile with mostly LineString
    plus a few MultiLineString features) must not crash compare_files when no
    primary key is given.

    With no primary key, compare_files hashes on geometry, which forces
    write_sources - writing the (previously unpromoted) source_a/source_b
    layers to .gdb. promote_to_multi was only applied to the internal
    comparison copies inside _validate_and_prepare_diff_inputs, not to these
    dumped layers (nor, for the same reason, to NEW/DELETED/MODIFIED_GEOM,
    which are rebuilt from equally unpromoted df_a_src/df_b_src) - so a real
    mixed-type source hit pyogrio's OpenFileGDB writer with a genuine mix of
    types and failed with "Unsupported geometry type".
    """
    df_a = GeoDataFrame(
        {"id": [1, 2, 3]},
        geometry=[
            LineString([(0, 0), (1, 1)]),
            LineString([(2, 2), (3, 3)]),
            MultiLineString([[(4, 4), (5, 5)]]),
        ],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3]},
        geometry=[
            LineString([(0, 0), (1, 1)]),  # unchanged
            LineString([(2, 2), (3, 3), (3, 4)]),  # modified -> new hash
            MultiLineString([[(6, 6), (7, 7)]]),  # modified -> new hash
        ],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "mixed_a.geojson"
    path_b = tmp_path / "mixed_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a), str(path_b), results_file=out_file, hash_fields=["geometry"]
    )

    # every layer written must be uniformly promoted to multipart - a real
    # mix of single/multipart types in any written layer is exactly what
    # OpenFileGDB rejects
    for layer in pyogrio.list_layers(out_file)[:, 0]:
        gdf = geopandas.read_file(out_file, layer=layer)
        assert set(gdf.geom_type) <= {"MultiLineString"}


def test_compare_files_uniform_singlepart_not_promoted(tmp_path):
    """Confirms promotion is opt-in per the mixed-type check: a source with no
    multipart features at all (uniformly single-part in both sources) must
    not be promoted - output geometries stay Point, not MultiPoint.

    (Point/MultiPoint is used rather than LineString/Polygon here because
    OpenFileGDB's Polyline/Polygon feature classes are inherently multipart -
    a uniformly single-part LineString source round-trips as MultiLineString
    through OpenFileGDB regardless of promote_to_multi, so that round trip
    can't distinguish "promoted" from "not promoted". Point vs Multipoint are
    distinct ESRI feature classes, so the round trip is meaningful here.)
    """
    df_a = GeoDataFrame(
        {"id": [1, 2]},
        geometry=[Point(0, 0), Point(2, 2)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"id": [1, 2]},
        geometry=[
            Point(0, 0),  # unchanged
            Point(3, 3),  # modified -> new hash
        ],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "single_a.geojson"
    path_b = tmp_path / "single_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a), str(path_b), results_file=out_file, hash_fields=["geometry"]
    )

    written_layers = pyogrio.list_layers(out_file)[:, 0]
    assert len(written_layers) > 0
    for layer in written_layers:
        gdf = geopandas.read_file(out_file, layer=layer)
        assert set(gdf.geom_type) <= {"Point"}


def test_compare_files_duplicate_objectid_dropped(tmp_path):
    """Regression test for a real-world crash: a source with a field literally
    named "objectid" containing duplicate values (a common case - it's often
    just the source's row order, not a stable identifier) must not crash
    compare_files when no primary key is given.

    GDAL's OpenFileGDB writer auto-maps a field named OBJECTID/FID/OID_
    (case-insensitive) to the layer's actual feature id rather than
    generating its own, so writing any output that retains such a field with
    duplicate values fails with "Cannot create feature of ID <n> because one
    already exists". fcd.id_fields must be dropped everywhere (comparison
    copies, *_src copies, and the write_sources source_a/source_b layers), not
    just from the attribute-comparison step.
    """
    df_a = GeoDataFrame(
        {"objectid": [1, 2, 2], "name": ["a1", "a2", "a3"]},
        geometry=[Point(0, 0), Point(1, 1), Point(2, 2)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"objectid": [1, 2, 2], "name": ["a1", "a2", "b3"]},
        geometry=[Point(0, 0), Point(1, 1), Point(3, 3)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "dup_objectid_a.geojson"
    path_b = tmp_path / "dup_objectid_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a), str(path_b), results_file=out_file, hash_fields=["geometry"]
    )

    for layer in pyogrio.list_layers(out_file)[:, 0]:
        gdf = geopandas.read_file(out_file, layer=layer)
        assert "objectid" not in [c.lower() for c in gdf.columns]


def test_read_and_compare_id_field_kept_as_explicit_primary_key(tmp_path):
    """A field named OBJECTID/FID/OID_ is only auto-dropped when the caller
    hasn't asked for it - if explicitly used as the primary key (a reasonable
    choice when it happens to be unique in both sources), it must be kept for
    diffing.

    Checked against the in-memory diff (via _read_and_compare directly) rather
    than a written .gdb: ESRI file geodatabases always treat a column named
    OBJECTID as the layer's own row id, never as regular attribute data - so
    even correctly-preserved-for-diffing "objectid" values wouldn't survive a
    write/read round trip as a data column, regardless of this drop/keep
    logic (a driver-level ESRI convention, not something to work around).
    """
    df_a = GeoDataFrame(
        {"objectid": [1, 2], "name": ["a1", "a2"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"objectid": [1, 2], "name": ["a1", "b2"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "pk_objectid_a.geojson"
    path_b = tmp_path / "pk_objectid_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    diff, _, _, primary_key, _ = _read_and_compare(
        str(path_a),
        str(path_b),
        table_a=None,
        table_b=None,
        primary_key="objectid",
        fields=None,
        ignore_fields=None,
        suffix_a="a",
        suffix_b="b",
        drop_null_geometry=None,
        crs=None,
        hash_key="fcd_hash_id",
        hash_fields=None,
        precision=0.01,
    )
    assert primary_key == "objectid"
    assert list(diff["MODIFIED_ATTR"]["objectid"]) == [2]


def test_compare_files_no_primary_key_null_geometry(tmp_path):
    """When no primary key is supplied, compare_files hashes on geometry to link
    records - a null geometry cannot be hashed on geometry alone, so with the default
    drop_null_geometry=True it must be dropped (with a warning) rather than
    raising, and simply excluded from the diff entirely (not reported under
    any category, in either source).
    """
    df_a = GeoDataFrame(
        {"id": [1, 2, 3], "name": ["a1", "a2", "a3"]},
        geometry=[Point(0, 0), Point(1, 1), None],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3], "name": ["a1", "a2", "b3"]},
        geometry=[Point(0, 0), None, Point(3, 3)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "null_geom_a.geojson"
    path_b = tmp_path / "null_geom_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a), str(path_b), results_file=out_file, hash_fields=["geometry"]
    )
    # df_a's id=2 (Point(1,1)) has no geometry match in df_b -> deleted
    deleted = geopandas.read_file(out_file, layer="DELETED")
    assert list(deleted["id"]) == [2]
    # df_b's id=3 (Point(3,3)) has no geometry match in df_a -> new
    new = geopandas.read_file(out_file, layer="NEW")
    assert list(new["id"]) == [3]
    # id=1 (Point(0,0), unchanged in both) is the only record with a
    # comparable geometry in both sources - compare_files does not write an
    # UNCHANGED layer at all, and (since id=1 is unchanged) no MODIFIED_*
    # layers either; df_a's id=3 and df_b's id=2 (both null geometry) are
    # dropped entirely rather than appearing anywhere, including the dumped
    # source_a/source_b layers (always written when no primary key is given)
    written_layers = set(pyogrio.list_layers(out_file)[:, 0])
    assert written_layers == {"NEW", "DELETED", "source_a", "source_b"}
    assert sorted(geopandas.read_file(out_file, layer="source_a")["id"]) == [1, 2]
    assert sorted(geopandas.read_file(out_file, layer="source_b")["id"]) == [1, 3]


def test_compare_files_no_primary_key_null_geometry_not_dropped_raises(tmp_path):
    """With drop_null_geometry=False and a geometry-only hash, a null geometry
    in either source has nothing to be keyed on and must raise rather than
    being silently dropped or crashing on a downstream operation.
    """
    df_a = GeoDataFrame({"id": [1, 2]}, geometry=[Point(0, 0), None], crs="EPSG:3005")
    df_b = GeoDataFrame(
        {"id": [1, 2]}, geometry=[Point(0, 0), Point(1, 1)], crs="EPSG:3005"
    )
    path_a = tmp_path / "null_geom_a.geojson"
    path_b = tmp_path / "null_geom_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    with pytest.raises(
        ValueError, match="Cannot hash null geometries on geometry alone"
    ):
        fcd.compare_files(
            str(path_a),
            str(path_b),
            results_file=str(tmp_path / "out.gdb"),
            hash_fields=["geometry"],
            drop_null_geometry=False,
        )


def test_compare_files_allow_duplicates_writes_duplicates_layer(tmp_path):
    """compare_files(allow_duplicates=True) writes dropped duplicate-primary-key
    records to a DUPLICATES layer in the output .gdb.
    """
    df_a = GeoDataFrame(
        {"id": [1, 1, 2], "name": ["a0", "a1", "a2"]},
        geometry=[Point(0, 0), Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"id": [1, 2]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "dupes_a.geojson"
    path_b = tmp_path / "dupes_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a),
        str(path_b),
        results_file=out_file,
        primary_key="id",
        allow_duplicates=True,
    )
    duplicates = geopandas.read_file(out_file, layer="DUPLICATES")
    assert len(duplicates) == 1
    assert duplicates["id"].iloc[0] == 1
    assert duplicates["name"].iloc[0] == "a1"
    assert duplicates["_fcd_source_"].iloc[0] == "a"


def test_compare_files_allow_duplicates_not_applied_to_geometry_only_hash(tmp_path):
    """allow_duplicates does not apply to a pure geometry hash (no primary key,
    no hash_fields): two records sharing a location aren't necessarily
    duplicates - they could be genuinely distinct features that happen to be
    at the same place - so a hash collision here must still raise even with
    allow_duplicates=True, rather than silently discarding one record's
    attributes.
    """
    df_a = GeoDataFrame(
        {"name": ["a0", "a1", "a2"]},
        geometry=[Point(0, 0), Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"name": ["a0", "a2"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "hash_dupes_a.geojson"
    path_b = tmp_path / "hash_dupes_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    with pytest.raises(ValueError, match="Duplicate geometries are present"):
        fcd.compare_files(
            str(path_a),
            str(path_b),
            results_file=str(tmp_path / "out.gdb"),
            hash_fields=["geometry"],
            allow_duplicates=True,
        )


def test_compare_files_allow_duplicates_hash_with_fields(tmp_path):
    """allow_duplicates does apply to a hash-generated primary key once at
    least one non-geometry field also contributes to the hash (via
    hash_fields) - a match on geometry AND an attribute is a much stronger
    duplicate signal than geometry alone.
    """
    df_a = GeoDataFrame(
        {"cat": ["x", "x", "y"], "name": ["a0", "a1", "a2"]},
        geometry=[Point(0, 0), Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"cat": ["x", "y"], "name": ["a0", "a2"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "hash_dupes_fields_a.geojson"
    path_b = tmp_path / "hash_dupes_fields_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    out_file = str(tmp_path / "out.gdb")
    fcd.compare_files(
        str(path_a),
        str(path_b),
        results_file=out_file,
        hash_fields=["cat", "geometry"],
        allow_duplicates=True,
    )
    duplicates = geopandas.read_file(out_file, layer="DUPLICATES")
    assert len(duplicates) == 1
    assert duplicates["name"].iloc[0] == "a1"
    assert duplicates["_fcd_source_"].iloc[0] == "a"


def test_compare_files_hash_with_fields_duplicate_without_allow_duplicates_raises(
    tmp_path,
):
    """Mirror of test_compare_files_allow_duplicates_hash_with_fields: the same
    genuine attribute+geometry hash collision must still raise when
    allow_duplicates is not set (the default) - through the full compare_files
    pipeline (_read_and_compare -> add_hash_key -> compare), not just the
    isolated add_hash_key() unit covered by test_add_hash_key_hash_dups.
    """
    df_a = GeoDataFrame(
        {"cat": ["x", "x", "y"], "name": ["a0", "a1", "a2"]},
        geometry=[Point(0, 0), Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    df_b = GeoDataFrame(
        {"cat": ["x", "y"], "name": ["a0", "a2"]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs="EPSG:3005",
    )
    path_a = tmp_path / "hash_dupes_fields_a.geojson"
    path_b = tmp_path / "hash_dupes_fields_b.geojson"
    df_a.to_file(path_a, driver="GeoJSON")
    df_b.to_file(path_b, driver="GeoJSON")

    with pytest.raises(
        ValueError, match="Duplicate values for output hash are present"
    ):
        fcd.compare_files(
            str(path_a),
            str(path_b),
            results_file=str(tmp_path / "out.gdb"),
            hash_fields=["cat", "geometry"],
        )


def test_compare_single_vs_multipart_same_feature_unchanged():
    """A feature that is single-part in one source and the equivalent
    multi-part in the other must be treated as unchanged, not rejected
    (geometry type mismatch) or spuriously flagged as modified.
    """
    df_a = GeoDataFrame(
        {"id": [1, 2]}, geometry=[Point(0, 0), Point(5, 5)], crs="EPSG:3005"
    )
    df_b = GeoDataFrame(
        {"id": [1, 2]},
        geometry=[MultiPoint([(0, 0)]), Point(5, 5)],
        crs="EPSG:3005",
    )
    d = fcd.compare(df_a, df_b, primary_key="id")
    assert len(d["UNCHANGED"]) == 2
    assert len(d["MODIFIED_GEOM"]) == 0
    assert len(d["MODIFIED_BOTH"]) == 0


def test_compare_options_are_keyword_only():
    """fields/ignore_fields/.../allow_duplicates must not be passable
    positionally - compare has many same-typed options in a row (two
    strings, several bools), so a transposed pair (e.g. suffix_a/suffix_b)
    would fail silently rather than raise if positional calls were allowed."""
    with pytest.raises(TypeError):
        fcd.compare(
            GeoDataFrame({"id": [1]}, geometry=[Point(0, 0)]),
            GeoDataFrame({"id": [1]}, geometry=[Point(0, 0)]),
            "id",
            None,  # fields, passed positionally - must raise
        )


def test_compare_files_options_are_keyword_only():
    """Same as test_compare_options_are_keyword_only, for compare_files and the
    _read_and_compare helper it uses - see github.com/bcgov/FIT_changedetector
    for the crs/hash_key (both plain strings) transposition this guards against."""
    with pytest.raises(TypeError):
        fcd.compare_files(
            "tests/data/parks_a.geojson",
            "tests/data/parks_b.geojson",
            None,  # table_a, passed positionally - must raise
        )
    with pytest.raises(TypeError):
        _read_and_compare(
            "tests/data/parks_a.geojson",
            "tests/data/parks_b.geojson",
            None,  # table_a, passed positionally - must raise
        )


def test_add_hash_key_options_are_keyword_only(gdf):
    with pytest.raises(TypeError):
        fcd.add_hash_key(gdf, "h", ["col2"])  # fields, passed positionally


def test_add_hash_key_geometry_without_crs_raises(gdf):
    # precision is in the data's units - with no CRS those are unknown
    assert gdf.crs is None
    with pytest.raises(ValueError, match="no coordinate reference system"):
        fcd.add_hash_key(gdf, "test_hash", fields=["geometry"])


def test_add_hash_key_attributes_only_without_crs(gdf):
    # a CRS is only required when hashing on geometry
    df = fcd.add_hash_key(gdf, "test_hash", fields=["col2"])
    assert df["test_hash"].is_unique


def test_compare_geographic_default_precision_adjusted(caplog):
    # default 0.01 precision on data in degrees is ~1km - adjusted, as for
    # add_hash_key, so a ~500m move is detected
    df_a = GeoDataFrame({"id": [1]}, geometry=[Point(-123, 49)], crs="EPSG:4326")
    df_b = GeoDataFrame({"id": [1]}, geometry=[Point(-123.005, 49)], crs="EPSG:4326")
    d = fcd.compare(df_a, df_b, "id")
    assert len(d["MODIFIED_GEOM"]) == 1
    assert len(d["UNCHANGED"]) == 0
    assert "Adjusting to .0000001 degrees" in caplog.text


def test_compare_geographic_explicit_precision_used_as_is():
    df_a = GeoDataFrame({"id": [1]}, geometry=[Point(-123, 49)], crs="EPSG:4326")
    df_b = GeoDataFrame({"id": [1]}, geometry=[Point(-123.005, 49)], crs="EPSG:4326")
    d = fcd.compare(df_a, df_b, "id", precision=0.1)
    assert len(d["UNCHANGED"]) == 1


def test_compare_non_spatial_with_fields():
    df_a = pandas.DataFrame({"id": [1, 2], "x": ["a", "b"], "y": [1, 2]})
    df_b = pandas.DataFrame({"id": [1, 2], "x": ["a", "c"], "y": [9, 2]})
    d = fcd.compare(df_a, df_b, "id", fields=["x"])
    assert d["MODIFIED_ATTR"]["id"].tolist() == [2]
    assert len(d["UNCHANGED"]) == 1


def test_compare_files_rejects_non_gdb_out_file(tmp_path):
    # an existing output is removed before writing - never remove something
    # that isn't a .gdb or .gpkg
    out = tmp_path / "data"
    out.mkdir()
    (out / "keep.txt").write_text("keep")
    with pytest.raises(ValueError, match="must have a .gdb or .gpkg extension"):
        fcd.compare_files(
            "tests/data/parks_a.geojson",
            "tests/data/parks_b.geojson",
            results_file=str(out),
            primary_key="id",
        )
    assert (out / "keep.txt").exists()


def test_compare_files_no_changes_removes_previous_output(tmp_path, caplog):
    out = str(tmp_path / "out.gdb")
    fcd.compare_files(
        "tests/data/parks_a.geojson",
        "tests/data/parks_b.geojson",
        results_file=out,
        primary_key="id",
    )
    assert os.path.exists(out)
    # identical sources: nothing to write, and the previous (now stale)
    # output is removed rather than left looking like this run's result
    fcd.compare_files(
        "tests/data/parks_a.geojson",
        "tests/data/parks_a.geojson",
        results_file=out,
        primary_key="id",
    )
    assert not os.path.exists(out)
    assert "No changes found - no output written" in caplog.text
    assert "removed previous output" in caplog.text


def test_hash_record_encoding():
    """The exact encoding hashed: a JSON array of each value's string form,
    nulls as JSON null - pinned, since changing it changes every hash key."""
    assert _hash_record(["a", 1, None]) == hashlib.sha1(b'["a","1",null]').hexdigest()
    assert (
        _hash_record([numpy.nan, pandas.NA]) == hashlib.sha1(b"[null,null]").hexdigest()
    )
    assert _hash_record(["é"]) == hashlib.sha1('["é"]'.encode()).hexdigest()


def test_add_hash_key_delimiter_in_values_no_collision():
    """("a|b", "c") and ("a", "b|c") used to both hash "a|b|c"."""
    df = pandas.DataFrame({"p": ["a|b", "a"], "q": ["c", "b|c"]})
    out = fcd.add_hash_key(df, "h", fields=["p", "q"])
    assert out["h"].is_unique


def test_add_hash_key_null_distinct_from_null_text():
    """A null and the text "NULL" used to hash the same."""
    df = pandas.DataFrame({"p": pandas.array([None, "NULL"], dtype="string")})
    out = fcd.add_hash_key(df, "h", fields=["p"])
    assert out["h"].is_unique


def _pk_sources(tmp_path, pk_a, pk_b, changed=2):
    """Two GeoPackages keyed on *pk*, identical apart from record *changed*'s
    attribute. Returns their paths."""
    paths = []
    for name, pk in (("a", pk_a), ("b", pk_b)):
        v = ["x", "y", "z"]
        if name == "b":
            v[changed] = "CHANGED"
        path = str(tmp_path / f"{name}.gpkg")
        GeoDataFrame(
            {"pk": pk, "v": v}, geometry=[Point(i, i) for i in range(3)], crs=3005
        ).to_file(path)
        paths.append(path)
    return paths


@pytest.mark.parametrize("source", ["a", "b"])
def test_compare_null_primary_key_raises(source):
    keys = {"a": pandas.array([1, 2, 3], dtype="Int64")}
    keys["b"] = keys["a"].copy()
    keys[source] = pandas.array([1, 2, None], dtype="Int64")
    df_a = GeoDataFrame({"pk": keys["a"]}, geometry=[Point(i, i) for i in range(3)])
    df_b = GeoDataFrame({"pk": keys["b"]}, geometry=[Point(i, i) for i in range(3)])
    with pytest.raises(
        ValueError,
        match=f"Primary key pk has 1 null value\\(s\\) in dataframe {source}",
    ):
        fcd.compare(df_a, df_b, "pk")


def test_summary_null_primary_key_raises_without_writing(tmp_path):
    """A null key in a changed record used to fail mid-write (pd.NA isn't JSON
    serializable), leaving a truncated file - now rejected before anything is
    written."""
    pk = pandas.array([1, 2, None], dtype="Int64")
    file_a, file_b = _pk_sources(tmp_path, pk, pk)
    out = tmp_path / "out.json"
    with pytest.raises(ValueError, match="null value"):
        _json_summary(file_a, file_b, primary_key="pk", out_file=str(out))
    assert not out.exists()


def test_summary_datetime_primary_key(tmp_path):
    """Datetime keys are written as ISO 8601 strings (Timestamp isn't JSON
    serializable)."""
    # naive, as datetimes read from most source files are
    pk = [datetime.datetime(2024, 1, day, 12) for day in (1, 2, 3)]  # noqa: DTZ001
    file_a, file_b = _pk_sources(tmp_path, pk, pk)
    out = tmp_path / "out.json"
    _json_summary(file_a, file_b, primary_key="pk", out_file=str(out))
    summary = json.loads(out.read_text())
    assert summary["keys"]["MODIFIED_ATTR"] == ["2024-01-03T12:00:00"]


def test_summary_unserializable_key_writes_nothing(tmp_path, monkeypatch):
    """The summary is serialized in full before the file is opened, so a key
    that can't be written leaves no partial file behind."""
    diff = {
        "NEW": pandas.DataFrame({"pk": [object()]}),
        "UNCHANGED": pandas.DataFrame({"pk": []}),
        "DUPLICATES": pandas.DataFrame({"pk": []}),
    }
    monkeypatch.setattr(
        fcd.changedetector,
        "_read_and_compare",
        lambda *args, **kwargs: (diff, None, None, "pk", False),
    )
    out = tmp_path / "out.json"
    with pytest.raises(TypeError, match="can't be written to JSON"):
        _json_summary("a", "b", primary_key="pk", out_file=str(out))
    assert not out.exists()


def test_drop_identical_keeps_only_records_that_differ():
    """_drop_identical drops records equal in attributes (nulls equal) and
    identical in geometry (or missing in both), and keeps everything else -
    see https://github.com/bcgov/FIT_changedetector/issues/162"""
    df_a = GeoDataFrame(
        {
            "id": [1, 2, 3, 4, 5, 6, 7],
            "v": ["x", None, "z", "w", "u", "t", "s"],
            "n": pandas.array([1, pandas.NA, 3, 4, 5, 6, 7], dtype="Int64"),
            "f": [1.0, numpy.nan, 3.0, 4.0, 5.0, 6.0, 7.0],
        },
        geometry=[
            Point(0, 0),
            Point(1, 1),
            None,
            Point(3, 3),
            Point(4, 4),
            Polygon([(0, 0), (1, 0), (1, 1), (0, 0)]),
            Point(6, 6),
        ],
        crs=3005,
    ).set_index("id")
    df_b = GeoDataFrame(
        {
            "id": [7, 6, 5, 4, 3, 2, 1, 8],
            "v": ["s", "t", "u", "W", "z", None, "x", "r"],
            "n": pandas.array([7, 6, 5, 4, 3, pandas.NA, 1, 8], dtype="Int64"),
            "f": [7.0, 6.0, 5.0, 4.0, 3.0, numpy.nan, 1.0, 8.0],
        },
        geometry=[
            Point(6, 6),
            # same polygon, different start vertex: equal, not identical
            Polygon([(1, 0), (1, 1), (0, 0), (1, 0)]),
            Point(4, 4.001),
            Point(3, 3),
            None,
            Point(1, 1),
            Point(0, 0),
            Point(8, 8),
        ],
        crs=3005,
    ).set_index("id")
    a, b = _drop_identical(df_a, df_b, spatial=True)
    assert sorted(a.index) == [4, 5, 6]
    assert sorted(b.index) == [4, 5, 6, 8]


def test_compare_skipping_identical_records_same_result():
    """Records skipped as identical are reported UNCHANGED, and records that
    are equal only within precision or after normalizing still are too"""
    df_a = GeoDataFrame(
        {"id": [1, 2, 3, 4, 5, 6], "v": ["x", "y", "z", "w", "u", None]},
        geometry=[
            Point(0, 0),
            Point(1, 1),
            Polygon([(0, 0), (1, 0), (1, 1), (0, 0)]),
            Point(3, 3),
            Point(4, 4),
            None,
        ],
        crs=3005,
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3, 4, 5, 7], "v": ["x", "Y", "z", "w", "U", "n"]},
        geometry=[
            Point(0, 0),
            Point(1, 1),
            Polygon([(1, 0), (1, 1), (0, 0), (1, 0)]),
            Point(3, 3.001),
            Point(9, 9),
            Point(7, 7),
        ],
        crs=3005,
    )
    diff = fcd.compare(df_a, df_b, "id")
    assert sorted(diff["UNCHANGED"]["id"]) == [1, 3, 4]
    assert list(diff["MODIFIED_ATTR"]["id"]) == [2]
    assert list(diff["MODIFIED_BOTH"]["id"]) == [5]
    assert len(diff["MODIFIED_GEOM"]) == 0
    assert list(diff["NEW"]["id"]) == [7]
    assert list(diff["DELETED"]["id"]) == [6]
    # at 0.1mm precision, id 4 (moved 1mm in y) is a geometry change
    diff = fcd.compare(df_a, df_b, "id", precision=0.0001)
    assert list(diff["MODIFIED_GEOM"]["id"]) == [4]


def test_compare_all_identical():
    df = GeoDataFrame(
        {"id": [1, 2], "v": ["x", "y"]}, geometry=[Point(0, 0), None], crs=3005
    )
    diff = fcd.compare(df, df.copy(), "id")
    assert sorted(diff["UNCHANGED"]["id"]) == [1, 2]
    for key in ("NEW", "DELETED", "MODIFIED_ATTR", "MODIFIED_GEOM", "MODIFIED_BOTH"):
        assert len(diff[key]) == 0


# shapely warns when building a geometry with a NaN coordinate
@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_compare_nan_coordinates_identical_unchanged():
    """A geometry with a NaN coordinate, identical in both sources, is UNCHANGED.
    Before #162 it was MODIFIED_GEOM, as equals_exact never treats NaN as equal;
    equals_identical does"""
    line = LineString([(0, 0), (1, float("nan"))])
    df_a = GeoDataFrame(
        {"id": [1, 2], "v": ["x", "y"]}, geometry=[line, line], crs=3005
    )
    df_b = GeoDataFrame(
        {"id": [1, 2], "v": ["x", "Y"]}, geometry=[line, line], crs=3005
    )
    diff = fcd.compare(df_a, df_b, "id")
    # id 1 is dropped as identical before the merge; id 2 (attribute change)
    # reaches the geometry comparison, where its geometry is equal
    assert list(diff["UNCHANGED"]["id"]) == [1]
    assert list(diff["MODIFIED_ATTR"]["id"]) == [2]
    assert len(diff["MODIFIED_GEOM"]) == 0
    assert len(diff["MODIFIED_BOTH"]) == 0


def test_validate_duplicates_dropped_with_cast_and_renamed_geometry():
    """With allow_duplicates, the comparison frames are made again from the
    deduplicated sources: they keep the integer casts and the "geometry" name,
    and share their data with the sources rather than copying it"""
    df_a = GeoDataFrame(
        {
            "id": pandas.array([1, 1, 2], dtype="Int32"),
            "n": pandas.array([10, 11, 20], dtype="Int32"),
            "v": ["x", "x2", "y"],
        },
        geometry=[Point(0, 0), Point(9, 9), Point(1, 1)],
        crs=3005,
    ).rename_geometry("geom")
    df_b = GeoDataFrame(
        {
            "id": pandas.array([1, 2, 2], dtype="Int64"),
            "n": pandas.array([10, 20, 21], dtype="Int64"),
            "v": ["x", "y", "y2"],
        },
        geometry=[Point(0, 0), Point(1, 1), Point(9, 9)],
        crs=3005,
    )
    a, b, a_src, _b_src, _fields, _spatial, dup_a, dup_b = (
        _validate_and_prepare_diff_inputs(
            df_a, df_b, "id", None, None, 0.01, allow_duplicates=True
        )
    )
    assert list(a["id"]) == [1, 2] and list(b["id"]) == [1, 2]
    assert list(a["v"]) == ["x", "y"] and list(b["v"]) == ["x", "y"]
    assert a["n"].dtype == b["n"].dtype == "Int64"
    assert a["id"].dtype == a_src["id"].dtype == "Int64"
    assert a.geometry.name == "geometry" and a_src.geometry.name == "geom"
    assert list(dup_a["v"]) == ["x2"] and list(dup_b["v"]) == ["y2"]
    assert numpy.shares_memory(
        numpy.asarray(a["geometry"].array), numpy.asarray(a_src["geom"].array)
    )
    diff = fcd.compare(df_a, df_b, "id", allow_duplicates=True)
    assert sorted(diff["UNCHANGED"]["id"]) == [1, 2]
    assert sorted(diff["DUPLICATES"]["v"]) == ["x2", "y2"]


def test_compare_unchanged_keeps_source_dtypes_with_additions():
    """UNCHANGED keeps the source's column types when there are NEW records.
    It used to be built with an outer merge against the change keys, which
    turned int64 columns into float64 and bool into object whenever there was
    an addition"""
    df_a = GeoDataFrame(
        {"id": [1, 2], "n": [10, 20], "flag": [True, False]},
        geometry=[Point(0, 0), Point(1, 1)],
        crs=3005,
    )
    df_b = GeoDataFrame(
        {"id": [1, 2, 3], "n": [10, 20, 30], "flag": [True, False, True]},
        geometry=[Point(0, 0), Point(1, 1), Point(2, 2)],
        crs=3005,
    )
    diff = fcd.compare(df_a, df_b, "id")
    assert list(diff["NEW"]["id"]) == [3]
    unchanged = diff["UNCHANGED"]
    assert list(unchanged["id"]) == [1, 2]
    assert unchanged["n"].dtype == "int64"
    assert unchanged["flag"].dtype == "bool"


def test_compare_files_returns_results(tmp_path):
    """compare_files returns the results, with or without writing them"""
    results = fcd.compare_files(
        "tests/data/parks_a.geojson", "tests/data/parks_b.geojson", primary_key="id"
    )
    assert len(results["MODIFIED_ATTR"]) == 4
    out = tmp_path / "out.gpkg"
    written = fcd.compare_files(
        "tests/data/parks_a.geojson",
        "tests/data/parks_b.geojson",
        primary_key="id",
        results_file=str(out),
    )
    assert len(written["MODIFIED_ATTR"]) == 4
    assert len(geopandas.read_file(out, layer="MODIFIED_ATTR")) == 4
    # UNCHANGED is returned, but not written
    assert len(written["UNCHANGED"]) == 1
    assert "UNCHANGED" not in [t[0] for t in pyogrio.list_layers(out)]


def test_compare_files_gpkg_mixed_base_types_allowed(tmp_path):
    """Unlike .gdb, a .gpkg table can hold more than one geometry type"""
    path_a, path_b = _write_mixed_base_type_sources(tmp_path)
    out = tmp_path / "out.gpkg"
    fcd.compare_files(
        path_a, path_b, primary_key="pk", results_file=str(out), write_sources=True
    )
    assert len(geopandas.read_file(out, layer="MODIFIED_GEOM")) == 1
    layers = [t[0] for t in pyogrio.list_layers(out)]
    assert "source_a" in layers and "source_b" in layers


def test_compare_files_gpkg_replaces_existing_file(tmp_path):
    out = tmp_path / "out.gpkg"
    out.write_text("not a geopackage")
    fcd.compare_files(
        "tests/data/parks_a.geojson",
        "tests/data/parks_b.geojson",
        primary_key="id",
        results_file=str(out),
    )
    assert len(geopandas.read_file(out, layer="MODIFIED_ATTR")) == 4


def test_compare_files_gpkg_folder_not_removed(tmp_path):
    """A folder named like a .gpkg is never removed"""
    out = tmp_path / "out.gpkg"
    out.mkdir()
    (out / "keep.txt").write_text("keep")
    with pytest.raises(OSError):
        fcd.compare_files(
            "tests/data/parks_a.geojson",
            "tests/data/parks_b.geojson",
            primary_key="id",
            results_file=str(out),
        )
    assert (out / "keep.txt").exists()


def test_compare_files_write_sources_needs_results_file():
    with pytest.raises(ValueError, match="write_sources needs a results_file"):
        fcd.compare_files(
            "tests/data/parks_a.geojson",
            "tests/data/parks_b.geojson",
            primary_key="id",
            write_sources=True,
        )
