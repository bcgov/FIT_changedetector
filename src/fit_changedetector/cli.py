import functools
import json
import logging
import os
import sys

import click
import geopandas
from cligj import quiet_opt, verbose_opt

import fit_changedetector as fcd
from fit_changedetector.changedetector import _output_driver, _write_options

LOG = logging.getLogger(__name__)


def split_string(input_string):
    if input_string:
        return input_string.split(",")
    else:
        return []


def common_compare_options(f):
    """IN_FILE_A/IN_FILE_B arguments and the comparison options of `compare`
    (its output options are declared on the command itself)."""
    options = [
        click.argument("in_file_a", type=click.Path(exists=True, allow_dash=True)),
        click.argument("in_file_b", type=click.Path(exists=True)),
        click.option(
            "--table-a",
            help="Name of table to use within in_file_a (not valid if reading from stdin/parquet)",
        ),
        click.option(
            "--table-b",
            help="Name of table to use within in_file_b (not valid if reading from parquet)",
        ),
        click.option(
            "--fields",
            "-f",
            help="Comma separated list of fields to compare (do not include primary key)",
        ),
        click.option(
            "--ignore-fields",
            "-if",
            help="Comma separated list of fields to ignore",
        ),
        click.option(
            "--primary-key",
            "-pk",
            help="Name of primary key column, common to both datasets - for a composite "
            "key, use --hash-fields instead to generate one from multiple fields",
        ),
        click.option(
            "--hash-key",
            "-hk",
            default="fcd_hash_id",
            help="Name of new column to add as hash key",
        ),
        click.option(
            "--hash-fields",
            "-hf",
            help=(
                "Comma separated list of fields to hash, when no --primary-key is given - "
                "required in that case. Include the geometry field's name (typically "
                "'geometry') to include geometry in the hash"
            ),
        ),
        click.option(
            "--precision",
            "-p",
            default=0.01,
            help="Coordinate precision for geometry hash and comparison. Default=0.01",
        ),
        click.option(
            "--suffix-a",
            "-a",
            default="original",
            help="Suffix to append to column names from data source A when comparing attributes",
        ),
        click.option(
            "--suffix-b",
            "-b",
            default="new",
            help="Suffix to append to column names from data source B when comparing attributes",
        ),
        click.option(
            "--drop-null-geometry",
            "-d",
            is_flag=True,
            help=(
                "Drop records with null geometry. Only valid when the geometry field is "
                "included in --hash-fields. Without it, records with null geometry are "
                "hashed on their other --hash-fields alone (an error if geometry is the "
                "only hash field). Has no effect (and is rejected) when "
                "--primary-key is supplied, since no hash key is generated in that case"
            ),
        ),
        click.option(
            "--crs",
            help="Coordinate reference system to use when hashing geometries (eg EPSG:3005)",
        ),
        click.option(
            "--allow-duplicates",
            is_flag=True,
            help=(
                "Do not fail on a duplicated primary key - instead, drop all but the first "
                "occurrence of each duplicated key from the source it was found in, and "
                "include the dropped records in a DUPLICATES category/table of the output. "
                "Not applied to a pure geometry hash (no primary key, and --hash-fields "
                "hashes on the geometry field alone) - a duplicate there always fails, "
                "since geometry alone can't reliably pair records between datasets when "
                "more than one shares a location"
            ),
        ),
        click.option(
            "--no-promote-multi",
            "promote_multi",
            is_flag=True,
            flag_value=False,
            default=True,
            help=(
                "Stricter geometry checking - compare geometries as-is. By default, "
                "when the sources mix single and multipart geometries of the same "
                "type (eg Point and MultiPoint), all geometries are promoted to "
                "multipart before comparing, so a feature stored single-part in one "
                "source and multi-part in the other is UNCHANGED - with this option "
                "it is MODIFIED_GEOM"
            ),
        ),
        click.option(
            "--strict-types",
            is_flag=True,
            help=(
                "Require compared field types to match exactly. By default, integer "
                "fields of differing width (eg Integer vs Integer64) are compared as "
                "the smallest integer type holding both, with a warning"
            ),
        ),
    ]
    return functools.reduce(lambda g, opt: opt(g), reversed(options), f)


def configure_logging(verbosity):
    log_level = max(10, 30 - 10 * verbosity)
    logging.basicConfig(
        stream=sys.stderr,
        level=log_level,
        format="%(asctime)s:%(levelname)s:%(name)s: %(message)s",
    )


@click.group()
@click.version_option(version=fcd.__version__, message="%(version)s")
def cli():
    pass


@cli.command()
@click.argument("in_file", type=click.Path(exists=True))
@click.argument("out_file")
@click.option("--in-table", help="Name of table to add hashed primary key")
@click.option(
    "--out-table",
    "-nln",
    help="Output table name",
)
@click.option(
    "--hash-key",
    "-hk",
    default="fcd_hash_id",
    help="Name of new column containing hashed data",
)
@click.option(
    "--drop-null-geometry",
    "-d",
    is_flag=True,
    help=(
        "Drop records with null geometry. Only valid when the geometry field is "
        "included in --hash-fields. Without it, records with null geometry are "
        "hashed on their other --hash-fields alone (an error if geometry is the "
        "only hash field)"
    ),
)
@click.option(
    "--hash-fields",
    "-hf",
    required=True,
    help=(
        "Comma separated list of fields to hash. Include the geometry field's name "
        "(typically 'geometry') to include geometry in the hash"
    ),
)
@click.option(
    "--precision",
    "-p",
    default=0.01,
    help="Coordinate precision for geometry hash and comparison. Default=0.01",
)
@click.option(
    "--crs",
    help="Coordinate reference system to use when hashing geometries (eg EPSG:3005)",
)
@verbose_opt
@quiet_opt
def add_hash_key(
    in_file,
    out_file,
    in_table,
    out_table,
    hash_key,
    hash_fields,
    precision,
    drop_null_geometry,
    crs,
    verbose,
    quiet,
):
    """Read input data, compute hash, write to new file (.gdb or .gpkg)"""
    configure_logging(verbose - quiet)
    driver = _output_driver(out_file)
    df = geopandas.read_file(in_file, layer=in_table)

    # validate provided fields - hint at the actual geometry field name, in
    # case a misnamed geometry field (eg "Shape"/"SHAPE" from ArcGIS habit)
    # is the cause
    src = os.path.join(in_file, in_table or "")
    hash_fields = hash_fields.split(",")
    for fieldname in hash_fields:
        if fieldname not in df.columns:
            hint = f" - this dataset's geometry field is named '{df.geometry.name}'"
            raise ValueError(f"Field {fieldname} is not present in {src}{hint}")

    # if specified, reproject
    if crs:
        df = df.to_crs(crs)

    df = fcd.add_hash_key(
        df,
        new_field=hash_key,
        fields=hash_fields,
        precision=precision,
        drop_null_geometry=drop_null_geometry,
    )

    # todo - support overwrite of existing files? appending to existing gdb?
    if os.path.exists(out_file):
        raise ValueError(f"Output file {out_file} exists.")

    # default to naming output table the same as input table (if supplied)
    if not out_table and in_table:
        LOG.warning(f"No output table name specified, using {in_table}")
        out_table = in_table
    elif not out_table:
        raise ValueError("Output table name is required if no input table is specified")

    LOG.info(f"Writing new dataset {out_file} with new hash based column {hash_key}")
    df.to_file(out_file, driver=driver, layer=out_table, **_write_options(driver))


def _json_default(value):
    """json.dumps fallback for the summary's key values (default=).

    json.dumps writes dicts, lists, strings, numbers, booleans and None
    itself, and calls this only for any other value - which must either be
    converted to something json.dumps can write, or rejected with TypeError.

    Dates/datetimes (datetime.date/datetime/time, and pandas Timestamps, as a
    datetime primary key column gives) are converted to ISO 8601 strings, eg
    "2024-01-03T12:00:00". They're recognized by having an isoformat() method
    rather than by type, so every date-like type is covered without listing
    each one - in practice only date/time types have it.

    Anything else raises TypeError naming the value and its type, so an
    unexpected key type fails clearly rather than being written as something
    misleading.
    """
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(
        f"Primary key value {value!r} ({type(value).__name__}) can't be written to JSON"
    )


def _write_summary(results, primary_key, *, allow_duplicates, counts_only, out_file):
    """Print a JSON summary of compare_files() results to stdout, or write it to
    out_file.

    By default, includes record counts per category plus a "keys" section
    listing the primary key value(s) present in each category except UNCHANGED
    (the tool reports changes - unchanged keys would just be clutter, and the
    results file doesn't include them either). If counts_only, just the counts.

    The "DUPLICATES" category (see allow_duplicates) is only included when
    allow_duplicates is True - otherwise it's always empty (a duplicated
    primary key raises instead), so including it would just be clutter.
    """
    if not allow_duplicates:
        results = {k: v for k, v in results.items() if k != "DUPLICATES"}
    summary = {key: len(df) for key, df in results.items()}
    # keys are written as-is, except dates/datetimes (eg a datetime primary
    # key), which JSON has no type for - written as ISO 8601 strings
    if not counts_only:
        summary["keys"] = {
            key: df[primary_key].tolist()
            for key, df in results.items()
            if key != "UNCHANGED"
        }
    # serialize fully before writing anything, so a failure can't leave a
    # truncated file behind
    content = json.dumps(summary, default=_json_default)
    if out_file:
        LOG.info(f"Writing JSON summary to {out_file}")
        with open(out_file, "w") as f:
            f.write(content)
    else:
        print(content)


@cli.command()
@common_compare_options
@click.option(
    "--count",
    "-c",
    is_flag=True,
    help="Summarize with record counts only, omitting the primary key values in each category",
)
@click.option(
    "--out-file",
    "-o",
    type=click.Path(),
    help="Path to write the JSON summary to, instead of printing it",
)
@click.option(
    "--results-file",
    type=click.Path(),
    help=(
        "Path to write the results to, as a .gdb or .gpkg (by extension). Each "
        "category except UNCHANGED is written as a table. Replaces any existing file"
    ),
)
@click.option(
    "--no-summary",
    is_flag=True,
    help="Don't print or write the JSON summary - only valid with --results-file",
)
@click.option(
    "--write-sources",
    is_flag=True,
    help=(
        "Also write both sources (with any generated hash key) to --results-file. "
        "Always done when a hash key is generated"
    ),
)
@verbose_opt
@quiet_opt
def compare(
    in_file_a,
    in_file_b,
    table_a,
    table_b,
    fields,
    ignore_fields,
    primary_key,
    hash_key,
    hash_fields,
    precision,
    suffix_a,
    suffix_b,
    drop_null_geometry,
    crs,
    count,
    out_file,
    results_file,
    no_summary,
    write_sources,
    allow_duplicates,
    promote_multi,
    strict_types,
    verbose,
    quiet,
):
    """Compare two datasets, printing a JSON summary of the changes

    The summary has record counts per NEW/DELETED/UNCHANGED/MODIFIED_* category,
    plus the primary key value(s) in each category other than UNCHANGED (use
    --count for just the counts). Use --out-file to write it to a file instead,
    and --results-file to also write the changed records to a .gdb or .gpkg.

    To read GeoJSON from stdin, specify "-" for IN_FILE_A
    """
    configure_logging(verbose - quiet)
    if no_summary and not results_file:
        raise click.UsageError("--no-summary is only valid with --results-file")
    if no_summary and (out_file or count):
        raise click.UsageError("--no-summary can't be used with --out-file or --count")
    if write_sources and not results_file:
        raise click.UsageError("--write-sources is only valid with --results-file")

    # parse multi-item parameters (primary_key is a single field, passed through as-is)
    fields = split_string(fields)
    ignore_fields = split_string(ignore_fields)
    hash_fields = split_string(hash_fields)

    results = fcd.compare_files(
        in_file_a,
        in_file_b,
        table_a=table_a,
        table_b=table_b,
        primary_key=primary_key,
        fields=fields,
        ignore_fields=ignore_fields,
        suffix_a=suffix_a,
        suffix_b=suffix_b,
        drop_null_geometry=drop_null_geometry,
        crs=crs,
        hash_key=hash_key,
        hash_fields=hash_fields,
        precision=precision,
        results_file=results_file,
        write_sources=write_sources,
        allow_duplicates=allow_duplicates,
        promote_multi=promote_multi,
        strict_types=strict_types,
    )
    if not no_summary:
        _write_summary(
            results,
            # the key the records were matched on: a generated hash key if no
            # primary key was given
            primary_key or hash_key,
            allow_duplicates=allow_duplicates,
            counts_only=count,
            out_file=out_file,
        )


if __name__ == "__main__":
    cli()
