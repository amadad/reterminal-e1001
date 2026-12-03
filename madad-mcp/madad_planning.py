"""Fit confirmed venue sessions, travel and meals into local calendar windows."""

from datetime import datetime, timedelta


def usable_events(calendar, outings, outbound_minutes=0):
    options = []
    for event in outings["scheduled"]:
        if not event["start"] or not event["end"]:
            continue
        opens, closes = map(datetime.fromisoformat, (event["start"], event["end"]))
        for w in calendar["windows"]:
            first, last = map(datetime.fromisoformat, (w["start"], w["end"]))
            arrival = first + timedelta(minutes=outbound_minutes)
            if event.get("drop_in") and event.get("visit_minutes"):
                start = max(arrival, opens)
                end = start + timedelta(minutes=event["visit_minutes"])
            else:
                start, end = opens, closes
            if arrival <= start < end <= min(last, closes):
                options.append(
                    {
                        **event,
                        "plan_start": start.isoformat(),
                        "plan_end": end.isoformat(),
                        "window_end": last.isoformat(),
                    }
                )
    return sorted(options, key=lambda e: e["plan_start"])


def fit_return(event, restaurants, return_legs, meal_minutes, has_return):
    """return_legs follows venue, restaurant 0, restaurant 1, ...; None is an unknown route."""
    end = datetime.fromisoformat(event["plan_end"])
    deadline = datetime.fromisoformat(event["window_end"])
    available = int((deadline - end).total_seconds() // 60)
    direct = return_legs[0]
    fits_direct = not has_return or (direct is not None and direct <= available)
    meals = []
    for place, back in zip(restaurants, return_legs[1:], strict=True):
        drive = place.get("drive_minutes")
        if drive is None or (has_return and back is None):
            continue
        meal_budget = available - drive - (back or 0)
        if meal_budget >= meal_minutes:
            finish = end + timedelta(minutes=drive + meal_minutes + (back or 0))
            meals.append(
                {
                    **place,
                    "minutes_left": meal_budget,
                    "return_minutes": back,
                    "finish_at": finish.isoformat(),
                    "slack_minutes": meal_budget - meal_minutes,
                }
            )
    if not (fits_direct or meals):
        return None
    return {
        **event,
        "meal_options": meals,
        "session_only_fits": fits_direct,
        "direct_return_minutes": direct,
        "session_finish_at": (end + timedelta(minutes=direct or 0)).isoformat()
        if fits_direct
        else None,
    }
