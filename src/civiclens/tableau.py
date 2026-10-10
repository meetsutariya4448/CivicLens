"""Generate a Tableau Public workbook and Hyper extracts of reviewed aggregate CSVs.

Design rules (doc 08):
* Each sheet reads one export at its documented grain; no physical joins.
* Survival curves, metrics and intervals are precomputed in Python. Sheets select a
  complete preset with single-value filters; nothing re-estimates or sums CI endpoints.
* MIN(...) is used only where a preset/metric/method filter guarantees one row per mark
  (validated by ``validate_marks``).
The workbook must still be opened in Tableau Desktop Public Edition to verify rendering;
generating XML does not by itself prove a usable workbook.
"""
from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

import pandas as pd

from civiclens.config import PROJECT_ROOT

DASH = PROJECT_ROOT / "dashboard"
DATA = DASH / "data"
EXTRACTS = DATA / "extracts"
SOURCE_CSVS = (
    "volume_composition.csv", "closure_curves.csv", "closure_metrics.csv",
    "comparison_metrics.csv", "borough_rates_quality.csv", "quality_summary.csv",
)

TYPE_MAP = {"int64": ("integer", "quantitative", "measure"), "float64": ("real", "quantitative", "measure"),
            "bool": ("boolean", "nominal", "dimension"), "object": ("string", "nominal", "dimension")}
FORCE_DIM = {"time_days", "geoid"}


def _cols(csv: str) -> list[tuple[str, str, str, str]]:
    df = pd.read_csv(DATA / csv, nrows=200)
    out = []
    for c, dt in df.dtypes.items():
        datatype, typ, role = TYPE_MAP.get(str(dt), ("string", "nominal", "dimension"))
        if c in FORCE_DIM:
            role = "dimension"
            typ = "quantitative" if datatype != "string" else "nominal"
        out.append((c, datatype, typ, role))
    return out


def _ds_name(csv: str) -> str:
    return "federated." + csv.replace(".csv", "")


def write_extracts() -> dict:
    """Create real, nullable Hyper tables, retaining every aggregate value.

    No request-level inputs are used. Read back all cells before replacing the
    existing extract, so failures cannot silently leave a partial file.
    """
    from tableauhyperapi import (
        Connection, CreateMode, HyperProcess, Inserter, NULLABLE, SqlType,
        TableDefinition, TableName, Telemetry,
    )

    EXTRACTS.mkdir(parents=True, exist_ok=True)
    sql_types = {
        "integer": SqlType.big_int(), "real": SqlType.double(),
        "boolean": SqlType.bool(), "string": SqlType.text(),
    }
    converters = {"integer": int, "real": float, "boolean": bool, "string": str}
    results = {}
    with HyperProcess(
        Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
        parameters={"default_database_version": "2", "log_config": ""},
    ) as hyper:
        for csv in SOURCE_CSVS:
            specs = _cols(csv)
            df = pd.read_csv(DATA / csv)
            table = TableDefinition(
                TableName("Extract", "Extract"),
                [TableDefinition.Column(c, sql_types[d], NULLABLE) for c, d, _, _ in specs],
            )
            rows = [
                [None if pd.isna(v) else converters[d](v)
                 for v, (_, d, _, _) in zip(row, specs)]
                for row in df.itertuples(index=False, name=None)
            ]
            target = EXTRACTS / csv.replace(".csv", ".hyper")
            temp = target.with_name(target.stem + ".building.hyper")
            try:
                with Connection(hyper.endpoint, temp, CreateMode.CREATE_AND_REPLACE) as conn:
                    conn.catalog.create_schema("Extract")
                    conn.catalog.create_table(table)
                    with Inserter(conn, table) as inserter:
                        inserter.add_rows(rows)
                        inserter.execute()
                    # Hyper does not promise retrieval order: compare the complete
                    # row multiset, including nulls, types and duplicate rows.
                    from collections import Counter
                    actual = conn.execute_list_query('SELECT * FROM "Extract"."Extract"')
                    if Counter(map(tuple, actual)) != Counter(map(tuple, rows)):
                        raise ValueError(f"Hyper aggregate parity failed for {csv}")
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
            results[csv] = {"rows": len(rows), "columns": len(specs),
                            "cell_multiset_parity": True, "path": str(target)}
    return results


def datasource_xml(csv: str, calcs: list[tuple[str, str, str]] | None = None) -> str:
    name = _ds_name(csv)
    base = csv.replace(".csv", "")
    cols = _cols(csv)
    rel_cols = "\n".join(f"            <column datatype='{d}' name={quoteattr(c)} ordinal='{i}' />"
                         for i, (c, d, _, _) in enumerate(cols))
    col_defs = "\n".join(f"      <column datatype='{d}' name={quoteattr('[' + c + ']')} role='{r}' type='{t}' />"
                         for c, d, t, r in cols)
    calc_defs = ""
    for cname, caption, formula in calcs or []:
        calc_defs += (f"\n      <column caption={quoteattr(caption)} datatype='real' name='[{cname}]' role='measure' "
                      f"type='quantitative'>\n        <calculation class='tableau' formula={quoteattr(formula)} />\n"
                      "      </column>")
    return f"""    <datasource caption={quoteattr(base)} inline='true' name='{name}' version='18.1'>
      <connection class='federated'>
        <named-connections>
          <named-connection caption={quoteattr(base)} name='textscan.{base}'>
            <connection class='textscan' directory={quoteattr(str(DATA))} filename={quoteattr(csv)} password='' server='' />
          </named-connection>
        </named-connections>
        <relation connection='textscan.{base}' name={quoteattr(csv)} table='[{base}#csv]' type='table'>
          <columns character-set='UTF-8' header='yes' locale='en_US' separator=','>
{rel_cols}
          </columns>
        </relation>
      </connection>
      <aliases enabled='yes' />
{col_defs}{calc_defs}
      <extract count='-1' enabled='true' units='records'>
        <connection class='hyper' dbname={quoteattr(str(EXTRACTS / (base + '.hyper')))} schema='Extract' tablename='Extract'>
          <relation name={quoteattr(csv)} table='[Extract].[Extract]' type='table' />
        </connection>
      </extract>
    </datasource>"""


def _inst(ds: str, col: str, deriv: str = "none", kind: str = "nk") -> str:
    return f"[{ds}].[{deriv}:{col}:{kind}]"


def _filter(ds: str, col: str, member: str) -> str:
    m = escape(f'"{member}"', {"'": "&apos;", '"': "&quot;"})
    return (f"        <filter class='categorical' column='[{ds}].[none:{col}:nk]'>\n"
            f"          <groupfilter function='member' level='[none:{col}:nk]' member='{m}' "
            "user:ui-domain='database' user:ui-enumeration='inclusive' user:ui-marker='enumerate' />\n"
            "        </filter>")


def worksheet_xml(name: str, ds: str, deps: list[tuple[str, str, str, str, str]], rows: str, cols: str,
                  mark: str, encodings: str, filters: list[tuple[str, str]], title: str, caption: str) -> str:
    dep_cols, dep_inst = [], []
    for col, datatype, role, typ, deriv in deps:
        if col.startswith("Calculation"):
            dep_cols.append(f"            <column caption='{col}' datatype='real' name='[{col}]' role='measure' type='quantitative' />")
            dep_inst.append(f"            <column-instance column='[{col}]' derivation='User' name='[usr:{col}:qk]' pivot='key' type='quantitative' />")
            continue
        dep_cols.append(f"            <column datatype='{datatype}' name='[{col}]' role='{role}' type='{typ}' />")
        kind = "qk" if typ == "quantitative" else "nk"
        dep_inst.append(f"            <column-instance column='[{col}]' derivation='{deriv.capitalize() if deriv != 'none' else 'None'}' "
                        f"name='[{deriv}:{col}:{kind}]' pivot='key' type='{typ}' />")
    flt = "\n".join(_filter(ds, c, m) for c, m in filters)
    slices = "\n".join(f"            <column>[{ds}].[none:{c}:nk]</column>" for c, _ in filters)
    # Tableau's base 18.1 schema requires at least one column if slices exists.
    # Unfiltered sheets therefore omit this optional element entirely.
    slices_xml = f"          <slices>\n{slices}\n          </slices>" if filters else ""
    return f"""    <worksheet name={quoteattr(name)}>
      <layout-options>
        <title><formatted-text><run bold='true'>{escape(title)}</run></formatted-text></title>
        <caption><formatted-text><run>{escape(caption)}</run></formatted-text></caption>
      </layout-options>
      <table>
        <view>
          <datasources>
            <datasource caption='{ds.split('.', 1)[1]}' name='{ds}' />
          </datasources>
          <datasource-dependencies datasource='{ds}'>
{chr(10).join(dep_cols)}
{chr(10).join(dep_inst)}
          </datasource-dependencies>
{flt}
{slices_xml}
          <aggregation value='true' />
        </view>
        <style />
        <panes>
          <pane selection-relaxation-option='selection-relaxation-allow'>
            <view>
              <breakdown value='auto' />
            </view>
            <mark class='{mark}' />
            <encodings>
{encodings}
            </encodings>
          </pane>
        </panes>
        <rows>{rows}</rows>
        <cols>{cols}</cols>
      </table>
      <!-- Base 18.1 worksheet schema has no unqualified simple-id element. -->
    </worksheet>"""


def build_twb() -> str:
    cur, met, cmp_, rat, vol, qual = ("federated.closure_curves", "federated.closure_metrics",
                                      "federated.comparison_metrics", "federated.borough_rates_quality",
                                      "federated.volume_composition", "federated.quality_summary")
    S, R, D = "string", "real", "dimension"
    datasources = "\n".join([
        datasource_xml("volume_composition.csv"),
        datasource_xml("closure_curves.csv"),
        datasource_xml("closure_metrics.csv", [("Calculation_ci_width", "interval width", "MIN([hi]) - MIN([lo])")]),
        datasource_xml("comparison_metrics.csv", [("Calculation_cmp_width", "95% interval width",
                                                   "MIN([ci95_hi]) - MIN([ci95_lo])")]),
        datasource_xml("borough_rates_quality.csv"),
        datasource_xml("quality_summary.csv"),
    ])
    sheets = [
        worksheet_xml("1 Volume and case mix", vol,
                      [("created_month", S, D, "nominal", "none"), ("channel", S, D, "nominal", "none"),
                       ("n", R, "measure", "quantitative", "sum"), ("preset_id", S, D, "nominal", "none")],
                      _inst(vol, "created_month"), _inst(vol, "n", "sum", "qk"), "Bar",
                      f"              <color column='{_inst(vol, 'channel')}' />", [("preset_id", "P1_ALL_2024")],
                      "Recorded HPD HEAT/HOT WATER requests by creation month and channel (2024)",
                      "Counts of recorded requests (not incidents or households). Cells 1–10 suppressed with complements."),
        worksheet_xml("2 Survival curves", cur,
                      [("time_days", R, D, "quantitative", "none"), ("pct_not_closed", R, "measure", "quantitative", "min"),
                       ("group_id", S, D, "nominal", "none"), ("preset_id", S, D, "nominal", "none"),
                       ("curve_type", S, D, "nominal", "none")],
                      _inst(cur, "pct_not_closed", "min", "qk"), _inst(cur, "time_days", "none", "qk"), "Line",
                      f"              <color column='{_inst(cur, 'group_id')}' />\n"
                      f"              <lod column='{_inst(cur, 'curve_type')}' />",
                      [("preset_id", "P2_BOROUGH"), ("curve_type", "raw KM")],
                      "Kaplan–Meier: % not yet recorded closed, days 0–30",
                      "Preset filter selects a complete precomputed cohort; risk counts at 0/7/14/30 are in the report table. "
                      "Closure is an administrative marker, not verified repair."),
        worksheet_xml("3 Closure metrics", met,
                      [("group_id", S, D, "nominal", "none"), ("metric", S, D, "nominal", "none"),
                       ("method_variant", S, D, "nominal", "none"), ("preset_id", S, D, "nominal", "none"),
                       ("lo", R, "measure", "quantitative", "min"), ("estimate", R, "measure", "quantitative", "min"),
                       ("Calculation_ci_width", R, "measure", "quantitative", "usr")],
                      _inst(met, "group_id"), _inst(met, "lo", "min", "qk"), "GanttBar",
                      f"              <size column='[{met}].[usr:Calculation_ci_width:qk]' />\n"
                      f"              <text column='{_inst(met, 'estimate', 'min', 'qk')}' />",
                      [("preset_id", "P2_BOROUGH"), ("metric", "RMST30"), ("method_variant", "KM (mature cohort)")],
                      "RMST30 by borough with 95% paired creation-week bootstrap interval",
                      "Bar spans the interval; label is the point estimate. Change the metric filter to F7/F30 (percent)."),
        worksheet_xml("4 Raw vs standardized", cmp_,
                      [("contrast_label", S, D, "nominal", "none"), ("raw_or_standardized", S, D, "nominal", "none"),
                       ("metric", S, D, "nominal", "none"), ("ci95_lo", R, "measure", "quantitative", "min"),
                       ("difference", R, "measure", "quantitative", "min"),
                       ("Calculation_cmp_width", R, "measure", "quantitative", "usr")],
                      f"({_inst(cmp_, 'contrast_label')} / {_inst(cmp_, 'raw_or_standardized')})",
                      _inst(cmp_, "ci95_lo", "min", "qk"), "GanttBar",
                      f"              <size column='[{cmp_}].[usr:Calculation_cmp_width:qk]' />\n"
                      f"              <color column='{_inst(cmp_, 'raw_or_standardized')}' />\n"
                      f"              <text column='{_inst(cmp_, 'difference', 'min', 'qk')}' />",
                      [("metric", "RMST30")],
                      "Primary contrasts: raw vs case-mix-standardized RMST30 difference (days)",
                      "Fixed pooled reference weights; 97.5% Bonferroni intervals are in the technical report. "
                      "Adjusted observational associations, not causal effects."),
        worksheet_xml("5 Rates and quality", rat,
                      [("borough", S, D, "nominal", "none"), ("rate_per_1000", R, "measure", "quantitative", "sum")],
                      _inst(rat, "borough"), _inst(rat, "rate_per_1000", "sum", "qk"), "Bar", "", [],
                      "Recorded requests per 1,000 ACS 2020–2024 residents, by borough",
                      "One row per borough (SUM over one row). All five county MOEs are controlled estimates: no MOE band. "
                      "Rates measure reporting, not need."),
        worksheet_xml("5b Data quality", qual,
                      [("item", S, D, "nominal", "none"), ("unit", S, D, "nominal", "none"),
                       ("value", R, "measure", "quantitative", "sum")],
                      f"({_inst(qual, 'item')} / {_inst(qual, 'unit')})", "", "Text",
                      f"              <text column='{_inst(qual, 'value', 'sum', 'qk')}' />", [],
                      "Data quality and exclusions", "Unknowns and quarantines stay visible; nothing is zero-filled."),
    ]
    names = ["1 Volume and case mix", "2 Survival curves", "3 Closure metrics", "4 Raw vs standardized",
             "5 Rates and quality", "5b Data quality"]
    zones = [(names[0], 0, 7000, 50000, 30000), (names[1], 50000, 7000, 50000, 30000),
             (names[2], 0, 37000, 50000, 30000), (names[3], 50000, 37000, 50000, 30000),
             (names[4], 0, 67000, 60000, 33000), (names[5], 60000, 67000, 40000, 33000)]
    zx = "\n".join(f"          <zone h='{h}' id='{i + 3}' name={quoteattr(n)} w='{w}' x='{x}' y='{y}' />"
                   for i, (n, x, y, w, h) in enumerate(zones))
    header = ("CivicLens: recorded HPD heat/hot water request processing, 2024 — a retrospective snapshot study; "
              "closure is an administrative event. Snapshot heat2024_20261010T163633Z, cutoff 2026-10-09 NY, SAP-v1.0.")
    cards = "\n".join(f"""    <window class='worksheet' name={quoteattr(n)}>
      <cards>
        <edge name='left'><strip size='160'><card type='pages' /><card type='filters' /><card type='marks' /></strip></edge>
        <edge name='top'><strip size='2147483647'><card type='columns' /></strip><strip size='2147483647'><card type='rows' /></strip><strip size='31'><card type='title' /></strip></edge>
      </cards>
      <viewpoint><zoom type='entire-view' /></viewpoint>
    </window>""" for n in names)
    # DashboardController needs one visual document/viewpoint for every sheet
    # referenced by a dashboard zone, in addition to each worksheet window.
    viewpoints = "\n".join(
        f"        <viewpoint name={quoteattr(n)}><zoom type='entire-view' /></viewpoint>"
        for n in names
    )
    return f"""<?xml version='1.0' encoding='utf-8' ?>
<workbook source-build='2026.2.3 (20262.26.0000.0000)' source-platform='mac' version='18.1' xmlns:user='http://www.tableausoftware.com/xml/user'>
  <preferences>
    <preference name='ui.encoding.shelf.height' value='24' />
    <preference name='ui.shelf.height' value='26' />
  </preferences>
  <datasources>
{datasources}
  </datasources>
  <worksheets>
{chr(10).join(sheets)}
  </worksheets>
  <dashboards>
    <dashboard name='CivicLens dashboard'>
      <style />
      <size maxheight='1300' maxwidth='1600' minheight='1300' minwidth='1600' sizing-mode='fixed' />
      <zones>
        <zone h='100000' id='1' type-v2='layout-basic' w='100000' x='0' y='0'>
          <zone h='7000' id='2' type-v2='text' w='100000' x='0' y='0'>
            <formatted-text><run bold='true' fontsize='14'>{escape(header)}</run></formatted-text>
          </zone>
{zx}
        </zone>
      </zones>
    </dashboard>
  </dashboards>
  <windows source-height='30'>
{cards}
    <window class='dashboard' maximized='true' name='CivicLens dashboard'>
      <viewpoints>
{viewpoints}
      </viewpoints>
      <active id='-1' />
    </window>
  </windows>
</workbook>
"""


def validate_marks() -> dict:
    """Each sheet's filters must leave exactly one row per mark (no hidden aggregation)."""
    d = lambda n: pd.read_csv(DATA / n)  # noqa: E731
    c = d("closure_curves.csv")
    c = c[(c.preset_id == "P2_BOROUGH") & (c.curve_type == "raw KM")]
    m = d("closure_metrics.csv")
    m = m[(m.preset_id == "P2_BOROUGH") & (m.metric == "RMST30") & (m.method_variant == "KM (mature cohort)")]
    k = d("comparison_metrics.csv")
    k = k[k.metric == "RMST30"]
    r = d("borough_rates_quality.csv")
    v = d("volume_composition.csv")
    return {
        "curves_one_row_per_group_time": not c.duplicated(["group_id", "time_days"]).any(),
        "metrics_one_row_per_group": not m.duplicated(["group_id"]).any() and len(m) == 5,
        "comparisons_one_row_per_contrast_type": not k.duplicated(["contrast_label", "raw_or_standardized"]).any() and len(k) == 4,
        "rates_one_row_per_borough": r["borough"].is_unique and len(r) == 5,
        "volume_rows_disjoint": not v.duplicated(["created_month", "borough", "channel", "descriptor"]).any(),
    }


def write_twb() -> dict:
    DASH.mkdir(parents=True, exist_ok=True)
    extracts = write_extracts()
    p = DASH / "CivicLens.twb"
    p.write_text(build_twb())
    import xml.dom.minidom
    xml.dom.minidom.parse(str(p))  # well-formed XML check
    return {"path": str(p), "bytes": p.stat().st_size, "marks": validate_marks(), "extracts": extracts}
