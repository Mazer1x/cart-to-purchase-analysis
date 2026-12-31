"""Run in the Superset container after buyer_tree.sql, alongside the CSS and overview builder."""

import json
from pathlib import Path

from flask import g
from sqlalchemy import text
from superset import db
from superset.app import create_app

from build_buyer_activity import SCHEMA, build_position, sum_metric

SLUG = "ecommerce-buyer-tree"
TITLE = "Дерево метрик · Активные покупатели"
SOURCE = "buyer_tree_dashboard"
FILES = Path(__file__).parent

# Keep the raw numeric rates for the three line charts. The node labels
# are preformatted so their precision and locale are independent of the browser.
DISPLAY_SQL = """
SELECT snapshot_date, snapshot_key, first_rate, retention_rate, return_rate,
       to_char(snapshot_date, 'DD.MM.YYYY') AS cutoff,
       to_char(snapshot_date - 28, 'DD.MM.YYYY') || ' – ' ||
           to_char(snapshot_date - 1, 'DD.MM.YYYY') AS current_window,
       to_char(snapshot_date - 56, 'DD.MM.YYYY') || ' – ' ||
           to_char(snapshot_date - 29, 'DD.MM.YYYY') AS prior_window,
       translate(to_char(buyers_28, 'FM999,999,990'), ',', ' ') AS active,
       translate(to_char(previous_buyers_28, 'FM999,999,990'), ',', ' ') AS previous,
       translate(to_char(buyer_change_28, 'FMS999,999,990'), ',', ' ') AS net,
       translate(to_char(first_observed_28, 'FM999,999,990'), ',', ' ') AS new_users,
       translate(to_char(retained_28, 'FM999,999,990'), ',', ' ') AS kept,
       translate(to_char(reactivated_28, 'FM999,999,990'), ',', ' ') AS returned,
       translate(to_char(lapsed, 'FM999,999,990'), ',', ' ') AS lost,
       translate(to_char(prospects, 'FM999,999,990'), ',', ' ') AS audience,
       translate(to_char(dormant, 'FM999,999,990'), ',', ' ') AS inactive,
       replace(round(100.0 * first_observed_28 / nullif(buyers_28, 0), 1)::text, '.', ',') || '%' AS new_share,
       replace(round(100.0 * retained_28 / nullif(buyers_28, 0), 1)::text, '.', ',') || '%' AS kept_share,
       replace(round(100.0 * reactivated_28 / nullif(buyers_28, 0), 1)::text, '.', ',') || '%' AS returned_share,
       coalesce(replace(round(100 * first_rate, 2)::text, '.', ',') || '%', 'н/д') AS new_pct,
       coalesce(replace(round(100 * retention_rate, 2)::text, '.', ',') || '%', 'н/д') AS kept_pct,
       coalesce(replace(round(100 * return_rate, 2)::text, '.', ',') || '%', 'н/д') AS return_pct
FROM analytics.buyer_tree
ORDER BY snapshot_date DESC
"""
RATES = [
    ("first_rate", "Конверсия в первую покупку", "Впервые купили", "#7556be"),
    ("retention_rate", "Удержание покупателей", "Сохранили активность", "#3378c4"),
    ("return_rate", "Возврат после паузы", "Возобновили покупки", "#218d86"),
]


FIELD_LABELS = {
    "cutoff": "Срез · 00:00 UTC",
    "current_window": "Текущие 28 суток",
    "prior_window": "Предыдущие 28 суток",
    "active": "Покупатели",
    "net": "Изменение базы",
    "previous": "Купили в прошлом окне",
    "new_users": "Впервые купили",
    "kept": "Сохранили активность",
    "returned": "Вернулись",
    "lost": "Утратили активность",
    "audience": "Посетители без прежних покупок",
    "inactive": "Покупатели после паузы",
    "new_share": "Доля базы",
    "kept_share": "Доля базы",
    "returned_share": "Доля базы",
    "new_pct": "Купили впервые",
    "kept_pct": "Купили снова",
    "return_pct": "Возобновили покупки",
}


def create_source(database, owner):
    from superset.connectors.sqla.models import SqlaTable

    dataset = db.session.query(SqlaTable).filter_by(
        database_id=database.id, schema=SCHEMA, table_name=SOURCE
    ).one_or_none()
    if dataset is None:
        dataset = SqlaTable(table_name=SOURCE, database=database, schema=SCHEMA, owners=[owner])
        db.session.add(dataset)
    dataset.sql = DISPLAY_SQL
    dataset.main_dttm_col = "snapshot_date"
    db.session.flush()
    dataset.fetch_metadata()
    for column in dataset.columns:
        if column.column_name in FIELD_LABELS:
            column.verbose_name = FIELD_LABELS[column.column_name]
    return dataset


def tree_filter(dataset_id, tree_ids, trend_ids, latest):
    return {
        "id": "NATIVE_FILTER-buyerTreeDay",
        "name": "Дата среза дерева",
        "type": "NATIVE_FILTER",
        "filterType": "filter_select",
        "description": "На выбранную дату пересчитывается дерево. Линии показывают всю историю.",
        "targets": [{"datasetId": dataset_id, "column": {"name": "snapshot_key"}}],
        "controlValues": {"multiSelect": False, "searchAllOptions": True, "sortAscending": False,
                          "enableEmptyFilter": False, "inverseSelection": False},
        "defaultDataMask": {
            "extraFormData": {"filters": [{"col": "snapshot_key", "op": "IN", "val": [latest]}]},
            "filterState": {"value": [latest], "label": latest}, "ownState": {},
        },
        "cascadeParentIds": [],
        "scope": {"rootPath": ["ROOT_ID"], "excluded": trend_ids},
        "chartsInScope": tree_ids, "tabsInScope": [],
    }


def install():
    app = create_app()
    with app.test_request_context():
        from superset.models.core import Database
        from superset.models.dashboard import Dashboard
        from superset.models.slice import Slice

        owner = app.appbuilder.sm.find_user(username="admin")
        g.user = owner
        database = db.session.query(Database).filter_by(database_name="ecommerce").one()
        with database.get_sqla_engine(schema=SCHEMA) as engine, engine.connect() as conn:
            sample = conn.execute(text(DISPLAY_SQL)).mappings().first()
        dataset = create_source(database, owner)
        dashboard = db.session.query(Dashboard).filter_by(slug=SLUG).one_or_none()
        if dashboard is None:
            dashboard = Dashboard(dashboard_title=TITLE, slug=SLUG, owners=[owner], published=False)
            db.session.add(dashboard)
        existing = {chart.slice_name: chart for chart in dashboard.slices}
        charts = {}

        def add(key, title, kind, description, **options):
            chart = existing.get(title)
            if chart is None:
                chart = Slice(slice_name=title, owners=[owner])
                db.session.add(chart)
            chart.datasource_type = "table"
            chart.datasource_id = dataset.id
            chart.datasource_name = dataset.table_name
            chart.viz_type = kind
            chart.description = description
            chart.query_context = None
            db.session.flush()
            params = dict(viz_type=kind, slice_id=chart.id, datasource=f"{dataset.id}__table",
                          time_range="No filter", adhoc_filters=[], **options)
            chart.params = json.dumps(params, ensure_ascii=False)
            charts[key] = chart

        def add_table(key, title, description, columns):
            add(key, title, "table", description,
                query_mode="raw", all_columns=columns, groupby=[], metrics=[], row_limit=1,
                order_by_cols=[json.dumps(["snapshot_key", False])], order_desc=True,
                page_length=0, include_search=False, show_totals=False,
                show_cell_bars=False, allow_render_html=False)

        add_table("tree", "Как складывается база покупателей",
                  "Уникальные покупатели за 28 полных суток до даты среза.",
                  ["cutoff", "active", "net", "current_window"])
        add_table("first", "Первая покупка",
                  "Посетители текущего окна без прежней покупки × доля впервые купивших.",
                  ["new_users", "new_share", "audience", "new_pct"])
        add_table("kept", "Удержание",
                  "Покупатели прошлого окна × доля купивших и в текущем.",
                  ["kept", "kept_share", "previous", "kept_pct"])
        add_table("returned", "Вернулись после паузы",
                  "Покупали до прошлого окна и пропустили его × доля вернувшихся.",
                  ["returned", "returned_share", "inactive", "return_pct"])
        add_table("flow", "Изменение базы · было + впервые купили + вернулись − утратили активность = стало",
                  "Сравнение двух соседних окон по 28 полных суток.",
                  ["previous", "new_users", "returned", "lost", "active"])
        tree_keys = ["tree", "first", "kept", "returned", "flow"]
        for key, title, label, color in RATES:
            add(key, title, "echarts_timeseries_line", "Доля для каждого скользящего окна за всю историю.",
                metrics=[sum_metric(key, label)], groupby=[], x_axis="snapshot_date",
                time_grain_sqla="P1D", row_limit=1000, y_axis_format=".1%", x_axis_time_format="%d.%m",
                show_legend=False, rich_tooltip=True, show_value=False, truncateYAxis=False)

        rows = [
            [("tree", 12, 22)],
            [(key, 4, 28) for key in ("first", "kept", "returned")],
            [("flow", 12, 22)],
            [(key, 4, 36) for key, *_ in RATES],
        ]
        layout = build_position(rows, charts)
        layout["HEADER_ID"]["meta"]["text"] = TITLE
        dashboard.position_json = json.dumps(layout, ensure_ascii=False)
        css = (FILES / "buyer_tree.css").read_text()
        for key in tree_keys:
            css = css.replace(f"__{key.upper()}__", f".dashboard-chart-id-{charts[key].id}")
        dashboard.css = css
        dashboard.slices = list(charts.values())
        dashboard.json_metadata = json.dumps({
            "native_filter_configuration": [
                tree_filter(dataset.id, [charts[key].id for key in tree_keys],
                            [charts[key].id for key, *_ in RATES],
                            sample["snapshot_key"])
            ],
            "label_colors": {label: color for _, _, label, color in RATES},
            "timed_refresh_immune_slices": [], "refresh_frequency": 0, "cross_filters_enabled": False,
        }, ensure_ascii=False)
        db.session.commit()
        print(f"Dashboard {dashboard.id}, source {dataset.id}, charts {[c.id for c in charts.values()]}")
        print(dict(sample))


if __name__ == "__main__":
    install()
