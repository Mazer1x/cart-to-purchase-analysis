"""Install the buyer activity dashboard in the local Superset instance."""

import json
from decimal import Decimal

from flask import g
from sqlalchemy import text
from superset import db
from superset.app import create_app

SLUG = "ecommerce-buyer-activity"
TITLE = "Активные покупатели за 28 дней"
SCHEMA = "analytics"
TABLE = "buyer_activity_clean"
COLORS = "supersetColors"

LAVENDER = "#8068c5"
PEACH = "#ce8254"
BLUE = "#5689c5"
TEAL = "#328e94"

DASHBOARD_CSS = """
.dashboard-content { background: #f7f7fb; }
.dashboard-content .dashboard-component-chart-holder,
.dashboard-content .dashboard-component-markdown {
  background: #fff;
  border: 1px solid #eae8f0;
  border-radius: 16px;
  box-shadow: 0 4px 14px rgba(48, 37, 76, .055);
}
.dashboard-content .dashboard-component-chart-holder .chart-header {
  padding: 8px 8px 3px;
  color: #24233a;
}
.dashboard-content .dashboard-component-markdown {
  color: #36354b;
}
.dashboard-content .dashboard-component-markdown table th {
  background: #f3effa;
  color: #383151;
}
.dashboard-content .superset-legacy-chart-horizon .horizon-row {
  display: grid;
  grid-template-columns: minmax(140px, 17%) minmax(0, 1fr);
  align-items: center;
  min-height: 46px;
  padding: 4px 8px;
  border-bottom: 1px solid #eeeaf5;
}
.dashboard-content .superset-legacy-chart-horizon .horizon-row span.title {
  position: static;
  color: #36354b;
  padding-right: 10px;
}
.dashboard-content .superset-legacy-chart-horizon .horizon-row canvas {
  display: block;
  width: 100%;
  height: 34px;
  border-radius: 4px;
  filter: hue-rotate(235deg) saturate(.58);
}
"""

METRIC_TREE = """### Дерево метрик

**Активные покупатели за 28 суток = первая наблюдаемая покупка + остались активны + вернулись после паузы**

| Ветка | Кто входит | Что измерять |
| --- | --- | --- |
| Первая наблюдаемая покупка | Впервые купили в доступной истории в текущем окне | Пользователи с событиями в текущем окне и без предыдущей покупки × доля совершивших первую покупку |
| Остались активны | Купили в обоих соседних окнах | Покупатели предыдущих 28 суток × доля купивших в текущем окне |
| Вернулись после паузы | Купили до предыдущего окна, пропустили его и купили в текущем | Покупатели с последней покупкой до предыдущего окна × доля купивших в текущем |

**Изменение базы** = впервые купившие + вернувшиеся − покупатели, пропустившие текущее окно.  
**Сумма покупок** = активные покупатели × средняя сумма покупок на покупателя.
"""



def sum_metric(column, label, aggregate="MAX"):
    return {
        "expressionType": "SQL",
        "sqlExpression": f"{aggregate}({column})",
        "label": label,
        "optionName": f"metric_{column}",
    }




def skipped_buyers_metric():
    return {
        **sum_metric("skipped_28_negative", "Пропустили текущие 28 суток"),
        "sqlExpression": "MAX(-skipped_28_negative)",
    }

def trendline_options(color):
    rgb = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
    return {
        "x_axis": "snapshot_date",
        "time_grain_sqla": "P1D",
        "aggregation": "LAST_VALUE",
        "compare_lag": "7",
        "compare_suffix": "за 7 суток",
        "show_timestamp": True,
        "show_trend_line": True,
        "start_y_axis_at_zero": False,
        "time_format": "%d.%m.%Y",
        "color_picker": dict(zip(("r", "g", "b", "a"), [*rgb, 1])),
        "header_font_size": 0.35,
        "subheader_font_size": 0.12,
        "row_limit": 1000,
    }



def find_horizon_dataset(database, owner):
    from superset.connectors.sqla.models import SqlaTable

    name = "buyer_activity_segments"
    dataset = db.session.query(SqlaTable).filter_by(
        database_id=database.id, schema=SCHEMA, table_name=name
    ).one_or_none()
    if dataset is None:
        dataset = SqlaTable(database=database, schema=SCHEMA, table_name=name, owners=[owner])
        db.session.add(dataset)
    dataset.sql = f"""
        SELECT a.snapshot_date, segment.name AS buyer_segment, segment.buyers, segment.share_name AS buyer_segment_share, a.latest_snapshot
        FROM {SCHEMA}.{TABLE} AS a
        CROSS JOIN LATERAL (VALUES
            ('Первая наблюдаемая покупка', a.first_observed_28, 'Впервые купили'),
            ('Остались активны', a.retained_28, 'Удержанные'),
            ('Вернулись после паузы', a.reactivated_28, 'Реактивированные')
        ) AS segment(name, buyers, share_name)
        WHERE a.has_previous_window
    """.strip()
    dataset.main_dttm_col = "snapshot_date"
    db.session.flush()
    dataset.fetch_metadata()
    return dataset

def horizon_options():
    return {
        "granularity_sqla": "snapshot_date",
        "time_grain_sqla": "P1D",
        "groupby": ["buyer_segment"],
        "row_limit": 1000,
        "contribution": False,
        "horizon_color_scale": "series",
        "series_height": "50",
    }


def buyer_segment_metrics():
    return [
        sum_metric("first_observed_28", "Первая покупка в истории"),
        sum_metric("retained_28", "Сохранили активность"),
        sum_metric("reactivated_28", "Возобновили покупки"),
    ]

def filter_on(column):
    return {
        "expressionType": "SIMPLE",
        "subject": column,
        "operator": "==",
        "comparator": True,
        "clause": "WHERE",
        "sqlExpression": None,
    }


def verify_mart(connection):
    result = connection.execute(text(f"""
        SELECT count(*) AS days,
               count(*) FILTER (WHERE has_previous_window) AS lifecycle_days,
               count(*) FILTER (WHERE has_previous_window AND (
                   buyers_28 <> first_observed_28 + retained_28 + reactivated_28
                   OR buyer_change_28 <> first_observed_28 + reactivated_28 + skipped_28_negative
               )) AS mismatches,
               count(*) FILTER (WHERE latest_snapshot) AS latest_rows
        FROM {SCHEMA}.{TABLE}
    """)).mappings().one()
    assert tuple(result.values()) == (125, 97, 0, 1), dict(result)
    latest = connection.execute(text(f"""
        SELECT buyers_28, first_observed_28, retained_28, reactivated_28,
               skipped_28_negative, buyer_change_28, purchase_amount_28
        FROM {SCHEMA}.{TABLE} WHERE latest_snapshot
    """)).one()
    assert tuple(latest) == (25049, 17317, 4228, 3504, -22688, -1867, Decimal("1170155.12")), latest
    print(f"Verified {result['days']} snapshots and {result['lifecycle_days']} lifecycle splits.")


def find_dataset(database, owner):
    from superset.connectors.sqla.models import SqlaTable
    from superset.models.dashboard import Dashboard

    dataset = db.session.query(SqlaTable).filter_by(
        database_id=database.id, schema=SCHEMA, table_name=TABLE
    ).one_or_none()
    if dataset is None:
        previous_dataset = db.session.query(SqlaTable).filter_by(
            database_id=database.id, schema=SCHEMA, table_name="buyer_activity_daily"
        ).one_or_none()
        dashboard = db.session.query(Dashboard).filter_by(slug=SLUG).one_or_none()
        if previous_dataset is not None and dashboard is not None and dashboard.slices:
            dashboard_chart_ids = {chart.id for chart in dashboard.slices}
            if {chart.id for chart in previous_dataset.slices} == dashboard_chart_ids:
                previous_dataset.table_name = TABLE
                dataset = previous_dataset
    if dataset is None:
        dataset = SqlaTable(database=database, schema=SCHEMA, table_name=TABLE, owners=[owner])
        db.session.add(dataset)
        db.session.flush()
    dataset.main_dttm_col = "snapshot_date"
    dataset.description = "Ежедневные срезы по покупателям и положительным purchase в UTC."
    dataset.fetch_metadata()
    return dataset


def build_position(rows, charts):
    position = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"id": "ROOT_ID", "type": "ROOT", "children": ["GRID_ID"]},
        "GRID_ID": {"id": "GRID_ID", "type": "GRID", "children": [], "parents": ["ROOT_ID"]},
        "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": TITLE}},
    }
    for row_number, specs in enumerate(rows, start=1):
        row_id = f"ROW-buyer-{row_number}"
        parents = ["ROOT_ID", "GRID_ID"]
        row = {"id": row_id, "type": "ROW", "parents": parents, "children": [],
               "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        position[row_id] = row
        position["GRID_ID"]["children"].append(row_id)
        for key, width, height in specs:
            component_id = f"CHART-{key}" if key in charts else f"MARKDOWN-{key}"
            if key in charts:
                chart = charts[key]
                kind = "CHART"
                meta = {"chartId": chart.id, "uuid": str(chart.uuid), "sliceName": chart.slice_name}
            else:
                kind = "MARKDOWN"
                meta = {"code": METRIC_TREE if key == "metric-tree" else (
                    "**NSM** — уникальные покупатели с положительной покупкой в интервале [D−28, D). "
                    "Дата на оси соответствует началу суток в UTC.\n\n"
                    "**Состав базы** — первая наблюдаемая покупка, удержание и реактивация. "
                    "Сравнение двух окон доступно с 26 ноября 2019 года. В истории учтены события с 1 октября.\n\n"
                    "**Сумма покупок** — сумма цены в событиях purchase. "
                    "Изменение базы за 28 дней равно сумме новых и вернувшихся за вычетом пропустивших текущее окно."
                )}
            position[component_id] = {
                "id": component_id, "type": kind, "children": [], "parents": [*parents, row_id],
                "meta": {**meta, "width": width, "height": height},
            }
            row["children"].append(component_id)
    return position


def install():
    app = create_app()
    with app.test_request_context():
        from superset.models.core import Database
        from superset.models.dashboard import Dashboard
        from superset.models.slice import Slice

        owner = app.appbuilder.sm.find_user(username="admin")
        g.user = owner
        database = db.session.query(Database).filter_by(database_name="ecommerce").one()
        with database.get_sqla_engine(schema=SCHEMA) as engine, engine.connect() as connection:
            verify_mart(connection)
        dataset = find_dataset(database, owner)
        dashboard = db.session.query(Dashboard).filter_by(slug=SLUG).one_or_none()
        if dashboard is None:
            dashboard = Dashboard(dashboard_title=TITLE, slug=SLUG, owners=[owner], published=False)
            db.session.add(dashboard)
        existing = {chart.slice_name: chart for chart in dashboard.slices}
        charts = {}

        def add(key, title, viz_type, metrics, *, latest=False, lifecycle=False, fmt=",.0f", stack=False, accent=LAVENDER):
            chart_dataset = find_horizon_dataset(database, owner) if viz_type in {"horizon", "pie"} else dataset
            chart = existing.get(title)
            if chart is None:
                chart = Slice(slice_name=title, owners=[owner])
                db.session.add(chart)
            chart.datasource_id = chart_dataset.id
            chart.datasource_type = "table"
            chart.datasource_name = chart_dataset.table_name
            chart.viz_type = viz_type
            filters = [filter_on("latest_snapshot")] if latest else (
                [filter_on("has_previous_window")] if lifecycle else []
            )
            params = {
                "viz_type": viz_type, "datasource": f"{chart_dataset.id}__table",
                "adhoc_filters": filters, "time_range": "No filter", "color_scheme": COLORS,
            }
            if viz_type == "big_number":
                params.update(metric=metrics[0], y_axis_format=fmt, **trendline_options(accent))
            elif viz_type == "horizon":
                params.update(metrics=metrics, **horizon_options())
            elif viz_type == "pie":
                params.update(metric=metrics[0], groupby=["buyer_segment_share"], donut=True,
                              innerRadius=58, outerRadius=74, show_labels=False,
                              show_legend=True, legendType="scroll", legendOrientation="bottom",
                              number_format=",.0f", row_limit=10, sort_by_metric=True)
            else:
                params.update(x_axis="snapshot_date", time_grain_sqla="P1D", metrics=metrics, groupby=[],
                              row_limit=1000, y_axis_format=fmt, show_legend=len(metrics) > 1,
                              x_axis_time_format="%d.%m.%Y", rich_tooltip=True)
                if stack:
                    params["stack"] = "Stack"
            chart.params = json.dumps(params, ensure_ascii=False)
            db.session.flush()
            params["slice_id"] = chart.id
            chart.params = json.dumps(params, ensure_ascii=False)
            charts[key] = chart

        add("buyers-kpi", "Активные покупатели · 28 суток", "big_number",
            [sum_metric("buyers_28", "Покупатели")])
        add("week-kpi", "Покупатели · 7 суток", "big_number",
            [sum_metric("buyers_7", "Покупатели")], accent=BLUE)
        add("amount-kpi", "Сумма покупок · 28 суток", "big_number",
            [sum_metric("purchase_amount_28", "Сумма")], fmt=",~s", accent=PEACH)
        add("average-kpi", "Сумма на покупателя · 28 суток", "big_number",
            [sum_metric("amount_per_buyer_28", "На покупателя")], fmt=",.2f", accent=TEAL)
        add("composition-donut", "Состав базы на последнюю дату", "pie",
            [sum_metric("buyers", "Покупатели", "SUM")], latest=True)
        add("trend", "Динамика покупательской базы", "echarts_timeseries_line",
            [sum_metric("buyers_28", "За 28 суток"), sum_metric("buyers_7", "За 7 суток")])
        add("segments", "Состав активной базы", "echarts_timeseries_bar",
            buyer_segment_metrics(), lifecycle=True, stack=True)
        add("buyers-lapsed", "Покупатели, утратившие активность", "echarts_timeseries_line",
            [skipped_buyers_metric()], lifecycle=True)
        add("segments-horizon", "Состав активной базы · Horizon Chart", "horizon",
            [sum_metric("buyers", "Покупатели")])
        add("change", "Изменение базы относительно предыдущих 28 суток", "echarts_timeseries_line",
            [sum_metric("buyer_change_28", "Изменение базы"),
             sum_metric("skipped_28_negative", "Пропустили окно, со знаком минус")], lifecycle=True)
        add("amount", "Динамика суммы покупок за 28 суток", "echarts_timeseries_line",
            [sum_metric("purchase_amount_28", "Сумма покупок")], fmt=",.2f")
        add("average", "Динамика суммы на покупателя за 28 суток", "echarts_timeseries_line",
            [sum_metric("amount_per_buyer_28", "Сумма на покупателя")], fmt=",.2f")

        rows = [
            [("buyers-kpi", 3, 29), ("week-kpi", 3, 29), ("amount-kpi", 3, 29), ("average-kpi", 3, 29)],
            [("trend", 8, 48), ("composition-donut", 4, 48)],
            [("segments", 6, 48), ("change", 6, 48)],
            [("buyers-lapsed", 12, 42)],
            [("segments-horizon", 12, 31)],
            [("amount", 6, 42), ("average", 6, 42)],
            [("metric-tree", 12, 40)],
            [("definitions", 12, 24)],
        ]
        dashboard.slices = list(charts.values())
        dashboard.position_json = json.dumps(build_position(rows, charts), ensure_ascii=False)
        dashboard.css = DASHBOARD_CSS
        db.session.commit()
        print(f"Dashboard {dashboard.id}, dataset {dataset.id}, charts {[c.id for c in charts.values()]}")


if __name__ == "__main__":
    install()
