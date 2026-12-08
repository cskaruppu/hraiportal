"""Altair chart builders with one consistent style: thin rounded marks, hairline grid, hover tooltips."""

import altair as alt
import pandas as pd
import streamlit as st

from src.ui.theme import AXIS, BLUE, FONT, GRID, INK, INK_2, ORANGE


def _style(chart: alt.TopLevelMixin, height: int) -> alt.TopLevelMixin:
    return (
        chart.properties(height=height)
        .configure(background="transparent", font=FONT, padding={"left": 2, "right": 8, "top": 6, "bottom": 2})
        .configure_view(stroke=None)
        .configure_axis(
            labelColor=INK_2,
            titleColor=INK_2,
            gridColor=GRID,
            domainColor=AXIS,
            tickColor=AXIS,
            labelFontSize=12,
            titleFontSize=12,
            titleFontWeight="normal",
            gridWidth=1,
        )
        .configure_legend(
            labelColor=INK_2,
            titleColor=INK_2,
            labelFontSize=12,
            orient="top",
            direction="horizontal",
            symbolType="square",
            symbolSize=110,
            title=None,
            padding=0,
            offset=6,
        )
    )


def show(chart: alt.TopLevelMixin) -> None:
    st.altair_chart(chart, width="stretch", theme=None)


def ranked_bars(
    df: pd.DataFrame, label: str, value: str, value_title: str, fmt: str = ",.0f", extra_tooltip: list | None = None
) -> alt.TopLevelMixin:
    """Horizontal bars, largest first, one hue, value printed at each bar's tip (so no value axis)."""
    max_v = float(df[value].max()) if len(df) else 1.0
    base = alt.Chart(df).encode(
        y=alt.Y(
            f"{label}:N",
            sort="-x",
            title=None,
            axis=alt.Axis(domain=False, ticks=False, labelPadding=8, labelLimit=170, labelColor=INK),
        ),
        x=alt.X(f"{value}:Q", title=None, axis=None, scale=alt.Scale(domain=[0, max_v * 1.15 or 1])),
        tooltip=[
            alt.Tooltip(f"{label}:N", title=label.replace("_", " ").title()),
            alt.Tooltip(f"{value}:Q", title=value_title, format=fmt),
            *(extra_tooltip or []),
        ],
    )
    bars = base.mark_bar(color=BLUE, cornerRadiusEnd=4, size=18)
    text = base.mark_text(align="left", baseline="middle", dx=6, color=INK, fontSize=12).encode(
        text=alt.Text(f"{value}:Q", format=fmt)
    )
    return _style(bars + text, max(110, 34 * len(df)))


def daily_trend(df: pd.DataFrame, date: str, value: str, value_title: str, height: int = 230) -> alt.TopLevelMixin:
    """One series over time: 2px line, 10% area wash, hover crosshair with tooltip."""
    hover = alt.selection_point(fields=[date], nearest=True, on="pointerover", empty=False, clear="pointerout")
    x = alt.X(f"{date}:T", title=None, axis=alt.Axis(format="%d %b", grid=False, tickCount=6, labelAngle=0))
    y = alt.Y(f"{value}:Q", title=None, axis=alt.Axis(tickCount=4, domain=False, ticks=False))
    base = alt.Chart(df).encode(x=x, y=y)
    area = base.mark_area(color=BLUE, opacity=0.1, interpolate="linear")
    line = base.mark_line(color=BLUE, strokeWidth=2, interpolate="linear", strokeCap="round", strokeJoin="round")
    rule = (
        alt.Chart(df)
        .mark_rule(color=AXIS)
        .encode(
            x=f"{date}:T",
            opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=[
                alt.Tooltip(f"{date}:T", title="Date", format="%a %d %b"),
                alt.Tooltip(f"{value}:Q", title=value_title),
            ],
        )
        .add_params(hover)
    )
    dot = base.mark_point(filled=True, size=70, color=BLUE, stroke="#ffffff", strokeWidth=2).encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0))
    )
    return _style(area + line + rule + dot, height)


def stacked_daily(
    df: pd.DataFrame, date: str, value: str, series: str, order: list[str], height: int = 240
) -> alt.TopLevelMixin:
    """Daily columns split into up to two named parts (slot 1 blue, slot 2 orange), legend on top."""
    colors = alt.Scale(domain=order, range=[BLUE, ORANGE][: len(order)])
    chart = (
        alt.Chart(df)
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3, stroke="#ffffff", strokeWidth=1)
        .encode(
            x=alt.X(
                f"yearmonthdate({date}):O",
                title=None,
                axis=alt.Axis(
                    labelExpr="day(datum.value) == 1 ? timeFormat(datum.value, '%d %b') : ''",
                    labelAngle=0,
                    ticks=False,
                    domainColor=AXIS,
                ),
            ),
            y=alt.Y(f"sum({value}):Q", title=None, axis=alt.Axis(tickCount=4, domain=False, ticks=False)),
            color=alt.Color(f"{series}:N", scale=colors, sort=order),
            order=alt.Order(f"{series}_rank:Q", sort="ascending"),
            tooltip=[
                alt.Tooltip(f"yearmonthdate({date}):T", title="Date", format="%a %d %b"),
                alt.Tooltip(f"{series}:N", title="Outcome"),
                alt.Tooltip(f"sum({value}):Q", title="Questions"),
            ],
        )
        .transform_calculate(**{f"{series}_rank": f"indexof({order!r}, datum.{series})"})
    )
    return _style(chart.properties(width="container"), height)
