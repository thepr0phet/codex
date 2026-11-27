"""Natural-language date and time matching for task creation."""

import calendar
from datetime import datetime, time, timedelta
import re
from typing import Any


_WEEKDAYS = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}
_WEEKDAY_PATTERN = (
    r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)"
)
_MONTHS = {
    name.lower(): number
    for number, name in enumerate(calendar.month_name)
    if name
}
_MONTHS.update(
    {
        name.lower(): number
        for number, name in enumerate(calendar.month_abbr)
        if name
    }
)
_MONTHS["sept"] = 9
_MONTH_PATTERN = "|".join(
    re.escape(name)
    for name in sorted(_MONTHS, key=len, reverse=True)
)
_DATE_ONLY_HOUR = 8
_TIME_PATTERN = re.compile(
    r"(?<!\w)(?:(?:at|in\s+the)\s+)?"
    r"(?P<clock>"
    r"noon|midnight|morning|afternoon|evening|tonight|"
    r"(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*[ap]\.?m\.?|"
    r"(?:[01]?\d|2[0-3]):[0-5]\d"
    r")(?!\w)",
    re.IGNORECASE,
)
_RECURRENCE_PATTERNS = (
    re.compile(
        r"\b(?:every|each)\s+(?P<count>\d+|a|an|one|other)\s+"
        r"(?P<unit>days?|weeks?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:every|each)\s+(?P<kind>daily|day|weekdays?|weekly|"
        r"weekends?|monthly|month)"
        r"(?:\s+on\s+(?:the\s+)?(?P<month_day>\d{1,2})(?:st|nd|rd|th)?)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:every|each)\s+(?P<weekdays>{_WEEKDAY_PATTERN}"
        rf"(?:\s*(?:,|and|&)\s*{_WEEKDAY_PATTERN})*)\b",
        re.IGNORECASE,
    ),
)
_DATE_PATTERNS = (
    re.compile(
        r"\b(?:day\s+after\s+tomorrow|tomorrow|today)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bin\s+(?P<count>\d+|a|an|one)\s+"
        r"(?P<unit>minutes?|hours?|days?|weeks?|months?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?<!\w)(?:(?P<prefix>next|this)\s+)?"
        rf"(?P<weekday>{_WEEKDAY_PATTERN})(?!\w)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<!\w)(?:on\s+)?(?P<year>\d{4})-(?P<month>\d{1,2})-"
        r"(?P<day>\d{1,2})(?!\w)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?<!\w)(?:on\s+)?(?P<month>{_MONTH_PATTERN})\s+(?P<day>\d{{1,2}})"
        r"(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{4}))?(?!\w)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?<!\w)(?:on\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+"
        rf"(?P<month>{_MONTH_PATTERN})(?:,?\s+(?P<year>\d{{4}}))?(?!\w)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<!\w)(?:on\s+)?(?P<month>\d{1,2})/(?P<day>\d{1,2})"
        r"(?:/(?P<year>\d{4}))?(?!\w)",
        re.IGNORECASE,
    ),
)


def _count_value(value: str) -> int:
    if value.lower() in {"a", "an", "one"}:
        return 1
    if value.lower() == "other":
        return 2
    try:
        return int(value)
    except ValueError:
        return 0


def _recurrence_matches(text: str) -> list[tuple[re.Match[str], dict[str, Any]]]:
    matches: list[tuple[re.Match[str], dict[str, Any]]] = []
    for pattern in _RECURRENCE_PATTERNS:
        for match in pattern.finditer(text):
            if "count" in match.groupdict() and match.group("count"):
                count = _count_value(match.group("count"))
                if count < 1:
                    continue
                unit = match.group("unit").lower().rstrip("s")
                interval_days = count * (7 if unit == "week" else 1)
                if interval_days > 365:
                    continue
                matches.append(
                    (
                        match,
                        {
                            "kind": "interval",
                            "interval_days": interval_days,
                        },
                    )
                )
            elif "weekdays" in match.groupdict() and match.group("weekdays"):
                days = sorted(
                    {
                        _WEEKDAYS[day.lower()]
                        for day in re.findall(
                            _WEEKDAY_PATTERN, match.group("weekdays"), re.IGNORECASE
                        )
                    }
                )
                matches.append((match, {"kind": "weekly", "weekdays": days}))
            else:
                kind = match.group("kind").lower()
                if kind in {"daily", "day"}:
                    rule: dict[str, Any] = {"kind": "daily"}
                elif kind in {"weekday", "weekdays"}:
                    rule = {"kind": "weekly", "weekdays": [0, 1, 2, 3, 4]}
                elif kind in {"weekend", "weekends"}:
                    rule = {"kind": "weekly", "weekdays": [5, 6]}
                elif kind in {"weekly", "week"}:
                    rule = {"kind": "weekly", "weekdays": []}
                else:
                    rule = {"kind": "monthly"}
                    if match.group("month_day"):
                        month_day = int(match.group("month_day"))
                        if not 1 <= month_day <= 31:
                            continue
                        rule["day_of_month"] = month_day
                matches.append((match, rule))
    return matches


def _date_matches(
    text: str, excluded: list[tuple[int, int]]
) -> list[tuple[re.Match[str], str]]:
    found: list[tuple[re.Match[str], str]] = []
    seen: set[tuple[int, int]] = set()
    for index, pattern in enumerate(_DATE_PATTERNS):
        for match in pattern.finditer(text):
            span = match.span()
            if span in seen or any(start <= span[0] and span[1] <= end for start, end in excluded):
                continue
            seen.add(span)
            found.append((match, str(index)))
    return found


def _add_months(value: datetime, count: int) -> datetime:
    month_index = value.year * 12 + value.month - 1 + count
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _resolve_date(match: re.Match[str], now: datetime) -> datetime | None:
    groups = match.groupdict()
    if groups.get("count") is not None:
        count = _count_value(groups["count"])
        if not 1 <= count <= 36_500:
            return None
        unit = groups["unit"].lower().rstrip("s")
        if unit == "minute":
            return now + timedelta(minutes=count)
        if unit == "hour":
            return now + timedelta(hours=count)
        if unit == "day":
            return now + timedelta(days=count)
        if unit == "week":
            return now + timedelta(weeks=count)
        if unit == "month" and count > 1_200:
            return None
        return _add_months(now, count)
    if groups.get("weekday") is not None:
        weekday = _WEEKDAYS[groups["weekday"].lower()]
        prefix = (groups.get("prefix") or "").lower()
        if prefix == "this":
            monday = now.date() - timedelta(days=now.weekday())
            target_date = monday + timedelta(days=weekday)
        else:
            offset = (weekday - now.weekday()) % 7
            if offset == 0 or prefix == "next":
                offset += 7
            target_date = now.date() + timedelta(days=offset)
        return datetime.combine(target_date, time(_DATE_ONLY_HOUR))
    if groups.get("month") and groups.get("day"):
        month_value = groups["month"]
        month = (
            int(month_value)
            if month_value.isdigit()
            else _MONTHS.get(month_value.lower())
        )
        if month is None:
            return None
        has_year = bool(groups.get("year"))
        year = int(groups["year"]) if has_year else now.year
        day = int(groups["day"])
        try:
            parsed = datetime(year, month, day, _DATE_ONLY_HOUR)
        except ValueError:
            return None
        if not has_year and parsed.date() < now.date():
            return parsed.replace(year=year + 1)
        return parsed
    phrase = match.group(0).strip().lower()
    if phrase == "today":
        target_date = now.date()
    elif phrase == "tomorrow":
        target_date = now.date() + timedelta(days=1)
    elif phrase == "day after tomorrow":
        target_date = now.date() + timedelta(days=2)
    else:
        return None
    return datetime.combine(target_date, time(_DATE_ONLY_HOUR))


def _parse_clock(value: str) -> tuple[int, int] | None:
    clock = re.sub(r"[.\s]", "", value.lower())
    if clock == "noon":
        return 12, 0
    if clock == "midnight":
        return 0, 0
    if clock == "morning":
        return 8, 0
    if clock == "afternoon":
        return 14, 0
    if clock == "evening":
        return 18, 0
    if clock == "tonight":
        return 20, 0
    match = re.fullmatch(r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?P<ampm>[ap]m)?", clock)
    if match is None:
        return None
    hour = int(match.group("hour"))
    minute = int(match.group("minute") or 0)
    ampm = match.group("ampm")
    if ampm:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    elif match.group("minute") is None or hour > 23:
        return None
    return hour, minute


def _next_recurring_start(
    now: datetime,
    rule: dict[str, Any],
    hour: int,
    minute: int,
) -> datetime:
    kind = rule["kind"]
    if kind == "interval":
        return datetime.combine(
            now.date() + timedelta(days=rule["interval_days"]), time(hour, minute)
        )
    if kind == "daily":
        candidate = datetime.combine(now.date(), time(hour, minute))
        return candidate if candidate > now else candidate + timedelta(days=1)
    if kind == "weekly":
        weekdays = rule["weekdays"] or [now.weekday()]
        for offset in range(8):
            target_date = now.date() + timedelta(days=offset)
            candidate = datetime.combine(target_date, time(hour, minute))
            if target_date.weekday() in weekdays and candidate > now:
                return candidate
    if kind == "monthly":
        day = rule.get("day_of_month", now.day)
        for offset in range(14):
            month_index = now.year * 12 + now.month - 1 + offset
            year, month_zero = divmod(month_index, 12)
            month = month_zero + 1
            target_day = min(day, calendar.monthrange(year, month)[1])
            candidate = datetime(year, month, target_day, hour, minute)
            if candidate > now:
                return candidate
    raise ValueError("Could not determine the next recurring task time")


def _clean_task_name(text: str, spans: list[tuple[int, int]]) -> str:
    characters = list(text)
    for start, end in spans:
        characters[start:end] = " " * (end - start)
    result = re.sub(r"\s+", " ", "".join(characters))
    result = re.sub(r"\(\s*\)|\[\s*\]|\{\s*\}", "", result)
    result = re.sub(r"\s+([,.;!?])", r"\1", result)
    return result.strip(" \t\r\n,;:!?-–—()[]{}")


def _as_local_input(value: datetime) -> str | None:
    if value.second or value.microsecond:
        value = value.replace(second=0, microsecond=0) + timedelta(minutes=1)
    timestamp = value.timestamp()
    round_trip = datetime.fromtimestamp(timestamp).replace(second=0, microsecond=0)
    if round_trip != value:
        return None
    return value.strftime("%Y-%m-%dT%H:%M")


def parse_natural_task_schedule(
    task_name: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return a schedule only when one supported, unambiguous phrase is found."""
    if not isinstance(task_name, str) or not task_name.strip():
        return None
    current = now or datetime.now()
    recurrence_matches = _recurrence_matches(task_name)
    if len(recurrence_matches) > 1:
        return None
    recurrence = recurrence_matches[0] if recurrence_matches else None
    recurrence_spans = [recurrence[0].span()] if recurrence else []
    dates = _date_matches(task_name, recurrence_spans)
    if len(dates) > 1:
        return None
    time_matches = list(_TIME_PATTERN.finditer(task_name))
    if len(time_matches) > 1:
        return None
    time_match = time_matches[0] if time_matches else None
    clock = _parse_clock(time_match.group("clock")) if time_match else None
    if time_match and clock is None:
        return None
    hour, minute = clock or (_DATE_ONLY_HOUR, 0)

    if recurrence:
        if dates:
            return None
        rule = dict(recurrence[1])
        if rule["kind"] == "weekly" and not rule["weekdays"]:
            rule["weekdays"] = [current.weekday()]
        try:
            scheduled = _next_recurring_start(current, rule, hour, minute)
        except (KeyError, ValueError):
            return None
        schedule_action = "recurring"
    elif dates:
        date_match, _ = dates[0]
        date_unit = date_match.groupdict().get("unit", "").lower().rstrip("s")
        if clock is not None and date_unit in {"minute", "hour"}:
            return None
        scheduled = _resolve_date(date_match, current)
        if scheduled is None:
            return None
        if clock is not None:
            scheduled = scheduled.replace(hour=hour, minute=minute)
        elif date_unit in {"minute", "hour"}:
            scheduled = scheduled.replace(second=0, microsecond=0)
        else:
            scheduled = scheduled.replace(
                hour=_DATE_ONLY_HOUR, minute=0, second=0, microsecond=0
            )
        schedule_action = "once"
    elif time_match:
        scheduled = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if scheduled <= current:
            scheduled += timedelta(days=1)
        schedule_action = "once"
    else:
        return None

    spans = [date_match.span() for date_match, _ in dates]
    if recurrence:
        spans.append(recurrence[0].span())
    if time_match:
        spans.append(time_match.span())
    cleaned_name = _clean_task_name(task_name, spans)
    if not cleaned_name:
        return None
    local_input = _as_local_input(scheduled)
    if local_input is None:
        return None

    result: dict[str, Any] = {
        "task_name": cleaned_name,
        "schedule_action": schedule_action,
        "schedule_at": local_input,
    }
    if recurrence:
        result.update(
            {
                "recurrence_kind": recurrence[1]["kind"],
                "interval_days": recurrence[1].get("interval_days", 1),
                "weekdays": recurrence[1].get("weekdays", []),
                "day_of_month": recurrence[1].get("day_of_month", current.day),
            }
        )
    return result
