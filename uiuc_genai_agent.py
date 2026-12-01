#!/usr/bin/env python3
"""
UIUC GenAI Events Scouring Agent
Fetches official UIUC WebTools calendar feeds, filters for GenAI/AI events
within the next 14 days, deduplicates by eventId, and outputs JSON + HTML.

Install dependencies:
    pip install requests beautifulsoup4 python-dateutil
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import re
import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

TZ = ZoneInfo("America/Chicago")

# Official UIUC WebTools Calendar IDs that host AI / GenAI events
UIUC_CALENDARS = {
    "8416": "CITL AI Horizons",
    "2568": "Grainger College of Engineering",
    "7097": "NCSA",
    "3462": "Research Park",
    "7604": "Research Seminars @ Illinois",
    "6991": "Illinois Master Calendar",
}

GENAI_TERMS = [
    r"\bgen(?:erative)?\s*ai\b", r"\bllm\b", r"\bllms\b",
    r"\blarge language model", r"\bchatgpt\b", r"\bclaude\b",
    r"\bgemini\b", r"\bcopilot\b", r"\bprompt", r"\bdiffusion\b",
    r"\bfoundation model", r"\bworld model", r"\bagentic\b",
    r"\bbuild(?:ing)?.*with ai\b",
]

BROADER_AI_TERMS = [
    r"\bartificial intelligence\b", r"\b(?:ai|ml)\b",
    r"\bmachine learning\b", r"\bdeep learning\b",
    r"\bneural\b", r"\bneuro-symbolic\b",
]


def classify_event(text: str, calendar_id: str) -> str | None:
    """Return 'genai', 'ai', or None based on keyword relevance."""
    lowered = text.lower()
    if calendar_id == "8416" or any(re.search(p, lowered) for p in GENAI_TERMS):
        return "genai"
    if any(re.search(p, lowered) for p in BROADER_AI_TERMS):
        return "ai"
    return None


def infer_format(location: str) -> str:
    loc = location.lower()
    has_online = any(k in loc for k in ("zoom", "online", "virtual", "teams"))
    has_room = bool(re.search(r"\b(room|hall|center|lab|csl|eceb|cif|armory|ncsa|enterpriseworks|\d{3,4})\b", loc))
    if has_online and has_room:
        return "Hybrid"
    if has_online:
        return "Online"
    return "In-Person"


def fetch_calendar_events(cal_id: str, source_name: str, start_dt: datetime, end_dt: datetime) -> list[dict]:
    """Fetch and parse a UIUC WebTools calendar JSON/HTML endpoint."""
    url = f"https://calendars.illinois.edu/list/{cal_id}"
    resp = requests.get(url, timeout=20, headers={"User-Agent": "UIUC-GenAI-Scour-Agent/1.0"})
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    found = []

    for link in soup.select("a[href*='eventId=']"):
        href = link.get("href", "")
        match = re.search(r"eventId=(\d+)", href)
        if not match:
            continue
        event_id = match.group(1)
        detail_url = f"https://calendars.illinois.edu/detail/{cal_id}?eventId={event_id}"

        container = link.find_parent(["li", "article", "div"])
        raw_text = container.get_text(" ", strip=True) if container else link.get_text(" ", strip=True)
        category = classify_event(raw_text, cal_id)
        if not category:
            continue

        # Pull detail page for exact date, location, host, and abstract
        detail_resp = requests.get(detail_url, timeout=15)
        if not detail_resp.ok:
            continue
        d_soup = BeautifulSoup(detail_resp.text, "html.parser")
        title_el = d_soup.select_one("h1, h2.event-title")
        title = title_el.get_text(strip=True) if title_el else link.get_text(strip=True)
        body_text = d_soup.get_text(" ", strip=True)

        # Parse date from page metadata or text
        date_match = re.search(
            r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+20\d{2}",
            body_text,
        )
        if not date_match:
            continue
        try:
            event_dt = date_parser.parse(date_match.group(0)).replace(tzinfo=TZ)
        except ValueError:
            continue

        if not (start_dt.date() <= event_dt.date() <= end_dt.date()):
            continue

        loc_el = d_soup.find(string=re.compile(r"Location", re.I))
        location = loc_el.find_next().get_text(" ", strip=True) if loc_el and loc_el.find_next() else "See official listing"

        found.append({
            "eventId": event_id,
            "title": title,
            "date": event_dt.strftime("%Y-%m-%d"),
            "dateLabel": event_dt.strftime("%a, %b %-d"),
            "location": location,
            "format": infer_format(location),
            "category": category,
            "source": source_name,
            "url": detail_url,
        })

    return found


def run_agent(days_ahead: int = 14) -> list[dict]:
    now = datetime.now(TZ)
    cutoff = now + timedelta(days=days_ahead)
    deduped: dict[str, dict] = {}

    for cal_id, name in UIUC_CALENDARS.items():
        try:
            for ev in fetch_calendar_events(cal_id, name, now, cutoff):
                eid = ev["eventId"]
                # Prefer 'genai' classification if seen on multiple calendars
                if eid not in deduped or ev["category"] == "genai":
                    deduped[eid] = ev
        except requests.RequestException as err:
            print(f"[WARN] Failed to scour {name} ({cal_id}): {err}")

    events = sorted(deduped.values(), key=lambda x: x["date"])
    with open("uiuc_genai_events.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "generated_at": now.isoformat(),
                "window_start": now.strftime("%Y-%m-%d"),
                "window_end": cutoff.strftime("%Y-%m-%d"),
                "count": len(events),
                "events": events,
            },
            f,
            indent=2,
        )
    print(f"Scoured {len(events)} UIUC AI/GenAI events between {now.date()} and {cutoff.date()}.")
    return events


if __name__ == "__main__":
    run_agent(days_ahead=14)