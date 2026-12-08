"""Shared look and feel: CSS, page headers, cards, badges and the leave meter."""

import base64
import html

import streamlit as st

from src.config import APP_NAME

_LOGO_FONT = "system-ui, -apple-system, Segoe UI, sans-serif"


def logo_svg(app_name: str) -> str:
    """Wordmark for the app name: a lettermark tile, the first word, and the rest in small caps.
    "Brightpath People Hub" -> [B] Brightpath / PEOPLE HUB."""
    words = app_name.split() or ["HR"]
    first, rest = words[0], " ".join(words[1:]).upper()
    # Rough text widths (bold 15px; 11px caps with letter spacing) so long names aren't cut off.
    width = round(44 + max(9.5 * len(first), 8.6 * len(rest)) + 6)
    name_y, rest_svg = 19, ""
    if rest:
        rest_svg = (
            f'<text x="44" y="34" font-family="{_LOGO_FONT}" font-size="11" font-weight="500" fill="#9dc8f7" '
            f'letter-spacing="1.2">{html.escape(rest)}</text>'
        )
    else:
        name_y = 25
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="40" viewBox="0 0 {width} 40">'
        '<rect x="2" y="4" width="32" height="32" rx="8" fill="#338ced"/>'
        f'<text x="18" y="27" text-anchor="middle" font-family="{_LOGO_FONT}" font-size="19" font-weight="800" '
        f'fill="#ffffff">{html.escape(first[0].upper())}</text>'
        f'<text x="44" y="{name_y}" font-family="{_LOGO_FONT}" font-size="15" font-weight="700" fill="#ffffff">'
        f"{html.escape(first)}</text>"
        f"{rest_svg}</svg>"
    )


LOGO_SVG = logo_svg(APP_NAME)
LOGO_IMG = (
    f'<img alt="{html.escape(APP_NAME)}" height="40" src="data:image/svg+xml;base64,'
    + base64.b64encode(LOGO_SVG.encode()).decode()
    + '">'
)

# Chart and status colors (validated palette; status colors always ship with an icon and a label).
BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
# Matches Streamlit's own UI font, so chart labels look like the rest of the page.
FONT = '"Source Sans 3", "Source Sans Pro", system-ui, -apple-system, "Segoe UI", sans-serif'

CSS = """
<style>
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1360px; }
h1, h2, h3 { letter-spacing: -0.01em; }
[data-testid="stSidebarHeader"] { padding-bottom: 0.5rem; }
[data-testid="stSidebarNavSeparator"] { border-color: #23385f; }

/* Page header */
.ph { display: flex; align-items: flex-end; justify-content: space-between; gap: 1rem;
      margin: 0 0 1.25rem 0; padding-bottom: 1rem; border-bottom: 1px solid #e1e6ef; }
.ph .eyebrow { font-size: 0.75rem; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;
               color: #2370cd; margin-bottom: 0.25rem; }
.ph h1 { font-size: 1.75rem; font-weight: 700; margin: 0; padding: 0; line-height: 1.2; color: #191919; }
.ph .sub { color: #5b6472; margin-top: 0.35rem; font-size: 0.95rem; }
.ph .aside { color: #5b6472; font-size: 0.85rem; text-align: right; white-space: nowrap; }

/* Cards: any container created with key "card-..." */
div[class*="st-key-card"] { background: #ffffff; border: 1px solid #e1e6ef; border-radius: 12px;
                            padding: 1.1rem 1.25rem 1.2rem; box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04); }
.card-title { font-size: 1rem; font-weight: 650; color: #191919; margin: 0 0 0.15rem 0; }
.card-sub { font-size: 0.82rem; color: #666666; margin: 0 0 0.6rem 0; }

/* Stat tiles */
[data-testid="stMetric"] { background: #ffffff; border-radius: 12px; padding: 0.9rem 1rem 0.8rem;
                           box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04); }
[data-testid="stMetricLabel"] p { font-size: 0.82rem; color: #5b6472; font-weight: 550; }
[data-testid="stMetricValue"] { font-size: 1.75rem; font-weight: 650; }

/* Leave meters */
.meter { margin: 0.2rem 0 0.9rem 0; }
.meter-row { display: flex; justify-content: space-between; align-items: baseline; font-size: 0.9rem; }
.meter-row .name { font-weight: 600; color: #191919; }
.meter-row .fig { color: #191919; font-variant-numeric: tabular-nums; }
.meter-row .fig small { color: #666666; font-size: 0.8rem; }
.meter-track { height: 8px; background: #e8eef7; border-radius: 4px; margin-top: 0.35rem; overflow: hidden; }
.meter-fill { height: 100%; background: #257de0; border-radius: 4px; }
.meter-note { font-size: 0.78rem; color: #666666; margin-top: 0.25rem; }

/* Recommendation tiles */
hr.soft { border: none; border-top: 1px solid #edf0f5; margin: 0.1rem 0 0.4rem 0; }
.rec-cite { font-size: 0.75rem; color: #2370cd; font-weight: 600; }

/* Profile chip in the sidebar */
.who { display: flex; gap: 0.7rem; align-items: center; padding: 0.75rem; border-radius: 12px;
       background: #1a2d52; margin-bottom: 0.5rem; }
.who .av { width: 40px; height: 40px; border-radius: 50%; background: #338ced; color: #fff; font-weight: 700;
           display: flex; align-items: center; justify-content: center; font-size: 0.95rem; flex: none; }
.who .nm { color: #ffffff; font-weight: 650; font-size: 0.95rem; line-height: 1.2; }
.who .tt { color: #9fb3d1; font-size: 0.78rem; line-height: 1.3; }
.role-pill { display: inline-block; font-size: 0.7rem; font-weight: 700; letter-spacing: 0.04em;
             padding: 0.1rem 0.5rem; border-radius: 999px; margin-top: 0.25rem; }
.role-employee { background: #d7e7fb; color: #0f4a96; }
.role-hr_admin { background: #ffe1cc; color: #8a3200; }
.role-auditor { background: #e3dcfb; color: #4a2fa8; }

/* Sign-in page */
.hero { background: linear-gradient(140deg, #0f1f3d 0%, #16346b 60%, #1b64be 100%); color: #e8eefa;
        border-radius: 18px; padding: 2.4rem 2.2rem; min-height: 520px; }
.hero h1 { color: #ffffff; font-size: 2.1rem; line-height: 1.15; margin: 1.6rem 0 0.8rem 0; }
.hero p { color: #c9d6ee; font-size: 1rem; }
.hero .feat { display: flex; gap: 0.75rem; margin-top: 1.1rem; align-items: flex-start; }
.hero .feat .ic { width: 34px; height: 34px; border-radius: 9px; background: rgba(255,255,255,0.12);
                  display: flex; align-items: center; justify-content: center; flex: none; font-size: 1.05rem; }
.hero .feat b { color: #ffffff; display: block; font-size: 0.95rem; }
.hero .feat span { color: #b7c7e3; font-size: 0.85rem; }
.fine { font-size: 0.78rem; color: #666666; }
#MainMenu, [data-testid="stAppDeployButton"] { display: none; }
</style>
"""


def inject_css() -> None:
    st.html(CSS)


def page_header(title: str, subtitle: str = "", eyebrow: str = "", aside: str = "") -> None:
    st.html(
        '<div class="ph"><div>'
        + (f'<div class="eyebrow">{html.escape(eyebrow)}</div>' if eyebrow else "")
        + f"<h1>{html.escape(title)}</h1>"
        + (f'<div class="sub">{html.escape(subtitle)}</div>' if subtitle else "")
        + "</div>"
        + (f'<div class="aside">{aside}</div>' if aside else "")
        + "</div>"
    )
    show_flash()


def card(key: str, **kwargs):
    """A white card. Use as a context manager: `with card("leave"): ...`."""
    return st.container(key=f"card-{key}", **kwargs)


def card_title(title: str, subtitle: str = "") -> None:
    st.html(
        f'<div class="card-title">{html.escape(title)}</div>'
        + (f'<div class="card-sub">{html.escape(subtitle)}</div>' if subtitle else "")
    )


def meter(name: str, value: float, total: float, unit: str = "days left", note: str = "") -> None:
    pct = 0 if total <= 0 else max(0.0, min(1.0, value / total)) * 100
    st.html(
        f'<div class="meter"><div class="meter-row"><span class="name">{html.escape(name)}</span>'
        f'<span class="fig"><b>{value:g}</b> <small>{html.escape(unit)}</small></span></div>'
        f'<div class="meter-track" role="img" aria-label="{html.escape(name)}: {value:g} of {total:g}">'
        f'<div class="meter-fill" style="width:{pct:.0f}%"></div></div>'
        + (f'<div class="meter-note">{html.escape(note)}</div>' if note else "")
        + "</div>"
    )


STATUS_BADGE = {
    "Open": ":blue-badge[:material/radio_button_unchecked: Open]",
    "In Progress": ":violet-badge[:material/pending: In progress]",
    "Resolved": ":green-badge[:material/check_circle: Resolved]",
}
SLA_BADGE = {
    "Met": ":green-badge[:material/check: SLA met]",
    "On track": ":gray-badge[:material/schedule: On track]",
    "Due soon": ":orange-badge[:material/alarm: Due soon]",
    "Overdue": ":red-badge[:material/error: Overdue]",
    "Breached": ":orange-badge[:material/warning: Resolved late]",
}
PRIORITY_BADGE = {
    "Low": ":gray-badge[Low]",
    "Normal": ":gray-badge[Normal]",
    "High": ":orange-badge[:material/priority_high: High]",
    "Urgent": ":red-badge[:material/bolt: Urgent]",
}


def role_pill(role: str, label: str) -> str:
    return f'<span class="role-pill role-{html.escape(role)}">{html.escape(label.upper())}</span>'


def fmt_dt(iso: str | None, with_time: bool = True) -> str:
    if not iso:
        return "—"
    from datetime import datetime

    dt = datetime.fromisoformat(iso)
    return dt.strftime("%d %b %Y, %H:%M") if with_time else dt.strftime("%d %b %Y")


FLASH_KEY = "flash_message"


def flash(message: str) -> None:
    """Show a success message on the next run (survives st.rerun())."""
    st.session_state[FLASH_KEY] = message


def show_flash() -> None:
    if message := st.session_state.pop(FLASH_KEY, None):
        st.success(message, icon=":material/check_circle:")
