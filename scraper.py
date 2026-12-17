import argparse
import copy
from html import unescape
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

import classroom
import score_match
from score_match import assignment_score_identity, pair_score_entries
from class_match import (  # noqa: F401
    _norm_course_name,
    _period_value,
    assignments_for_class,
    class_log_position,
    course_match_key,
    extract_period_from_label,
    match_class_groups,
)
import glance
import insights

load_dotenv()

BASE_URL = "https://tustinusd.aeries.net"
EMAIL = os.getenv("AERIES_EMAIL", "")
PASSWORD = os.getenv("AERIES_PASSWORD", "")
PACIFIC = ZoneInfo("America/Los_Angeles")
DEFAULT_HTTP_TIMEOUT = 60
LOGIN_TIMEOUT_ATTEMPTS = 3
LOGIN_RETRY_DELAY_SEC = 2
_LOGIN_TIMEOUTS = (requests.exceptions.ReadTimeout, requests.exceptions.ConnectTimeout)

# Month-day cutovers for TUSD 6-12 gradebook term selection (overridable in school_calendar.json)
_DEFAULT_TERM_CUTOVERS = {
    "q1_last_md": "10-12",
    "fall_last_md": "01-04",
    "q3_last_md": "03-15",
}


class ScrapeError(Exception):
    """Fatal config/login error; CLI exits 1."""


class TimeoutSession(requests.Session):
    """requests.Session that always applies a timeout unless the caller set one."""

    def __init__(self, timeout=DEFAULT_HTTP_TIMEOUT):
        super().__init__()
        self._default_timeout = timeout

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self._default_timeout)
        return super().request(method, url, **kwargs)


def pacific_now():
    return datetime.now(PACIFIC)


def pacific_today():
    """School-day calendar date in Pacific time (not UTC)."""
    return pacific_now().date()


def pacific_today_dt():
    """Naive midnight Pacific today, for due-date math against naive Aeries dates."""
    return datetime.combine(pacific_today(), datetime.min.time())

TUSD_CALENDAR_URL = "https://www.tustin.k12.ca.us/about-us/calendars-school-year"
CALENDAR_FILE = Path(__file__).parent / "school_calendar.json"

STUDENTS = []
for i in range(1, 10):
    student_sn = os.getenv(f"STUDENT_{i}_SN")
    if not student_sn:
        break
    STUDENTS.append({
        "sn": student_sn,
        "name": os.getenv(f"STUDENT_{i}_NAME", f"Student {i}"),
        "school_code": os.getenv(f"STUDENT_{i}_SCHOOL_CODE", "95"),
    })

OUTPUT_FILE = Path(__file__).parent / "grades_data.json"
HISTORY_FILE = Path(__file__).parent / "grade_history.json"
FAMILY_DATA_URL = os.getenv("FAMILY_DATA_URL", "").rstrip("/")
FAMILY_PIN = os.getenv("FAMILY_PIN", "")
HISTORY_MISSING_NAMES_CAP = 8
HISTORY_ITEM_DAYS = 14
HISTORY_ITEM_CAP = 12
# family-data rejects a history snapshot whose JSON.stringify length is over 20,000 (MAX_SNAPSHOT
# in grades.js) and the whole PUT fails. One day's score map is trimmed to keep that snapshot
# under this. Older days keep their maps; nothing here deletes a stored day.
SNAPSHOT_MAX_CHARS = 19_000
PCT_HISTORY_UI_POINTS = 30
TREND_DELTA_THRESHOLD = 2.0  # percentage points over 7d for improve/slip labels
UNGRADED_STREAK_WEEKDAYS = 5
EVENING_SNAPSHOT_HOUR = 19  # 7pm Pacific and later; the ~8pm scrape is the one that sticks

# Official TUSD 6–12 quarter end dates (not on the public first/last calendar page)
_TUSD_6_12_QUARTERS_2026_27 = {
    "q1_end": "2026-10-09",
    "q2_end": "2026-12-18",
    "q3_end": "2027-03-12",
    "q4_end": "2027-05-28",
}
_QUARTER_END_KEYS = ("q1_end", "q2_end", "q3_end", "q4_end")

# Fallback if school_calendar.json missing / unreadable
_DEFAULT_SCHOOL_YEARS = [
    {"id": "2025-26", "first_day": "2025-08-13", "last_day": "2026-05-29"},
    {
        "id": "2026-27",
        "first_day": "2026-08-13",
        "last_day": "2027-05-28",
        "quarters": dict(_TUSD_6_12_QUARTERS_2026_27),
    },
    {"id": "2027-28", "first_day": "2027-08-12", "last_day": "2028-05-26"},
]


def downsample_pct_history(points, max_points=PCT_HISTORY_UI_POINTS):
    """Keep first/last and evenly sample middle so sparklines span the full term."""
    if not points or len(points) <= max_points:
        return list(points or [])
    if max_points < 2:
        return points[-1:]
    n = len(points)
    indices = {0, n - 1}
    for i in range(1, max_points - 1):
        idx = round(i * (n - 1) / (max_points - 1))
        indices.add(idx)
    return [points[i] for i in sorted(indices)]


def env_truthy(name):
    """Return True/False if env var is set to a boolean-ish value, else None."""
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return None
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _parse_iso_date_str(s):
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _month_day_to_date(token, year_hint):
    """Parse 'Aug 13' / 'Aug 13, Wednesday' / 'May 29, 2026' with a year hint."""
    token = re.sub(r"\s+", " ", (token or "").strip())
    token = re.sub(r",?\s*(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b", "", token, flags=re.I)
    token = token.strip(" ,")
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(token, fmt).date()
        except ValueError:
            pass
    for fmt in ("%b %d", "%B %d"):
        try:
            d = datetime.strptime(token, fmt)
            return date(year_hint, d.month, d.day)
        except ValueError:
            pass
    return None


def parse_tusd_school_years_html(html):
    """Extract first/last instructional days from TUSD school-year calendar page."""
    if not html:
        return []
    text = BeautifulSoup(html, "html.parser").get_text("\n", strip=True)
    years = []
    # Split on "YYYY-YY School Year Calendar"
    chunks = re.split(r"(\d{4}-\d{2})\s*School Year Calendar", text)
    # chunks: [pre, id1, body1, id2, body2, ...]
    for i in range(1, len(chunks) - 1, 2):
        year_id = chunks[i].strip()
        body = chunks[i + 1]
        # Year span e.g. 2025-26 → start year 2025, end year 2026
        try:
            start_y = int(year_id.split("-")[0])
            end_y = start_y + 1
        except ValueError:
            continue

        first = None
        last = None
        # Line before FIRST DAY OF SCHOOL
        m_first = re.search(
            r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?)"
            r"[^\n]{0,30}\n\s*FIRST DAY OF SCHOOL",
            body,
            re.I,
        )
        if m_first:
            first = _month_day_to_date(m_first.group(1), start_y)

        m_last = re.search(
            r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?)"
            r"[^\n]{0,30}\n\s*LAST DAY OF SCHOOL",
            body,
            re.I,
        )
        if m_last:
            last = _month_day_to_date(m_last.group(1), end_y)

        if first and last:
            years.append({
                "id": year_id,
                "first_day": first.isoformat(),
                "last_day": last.isoformat(),
            })
    return years


def fetch_tusd_school_years(timeout=20):
    """Download TUSD public calendar; return year list or []."""
    try:
        resp = requests.get(
            TUSD_CALENDAR_URL,
            timeout=timeout,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (compatible; aeries-dashboard/1.0; "
                    "+https://github.com/davidcasas82/aeries-dashboard)"
                )
            },
        )
        if resp.status_code != 200:
            return []
        return parse_tusd_school_years_html(resp.text)
    except requests.RequestException:
        return []


def _year_fingerprint(year):
    q = (year or {}).get("quarters") or {}
    return (
        (year or {}).get("id"),
        (year or {}).get("first_day"),
        (year or {}).get("last_day"),
        tuple(q.get(k) for k in _QUARTER_END_KEYS),
    )


def _merge_calendar_year(existing, incoming):
    """Remote/file first+last win; keep curated quarter ends the public page omits."""
    merged = dict(existing or {})
    incoming = incoming or {}
    for key, val in incoming.items():
        if key == "quarters" and not val:
            continue
        if val is not None and val != "":
            merged[key] = val
    if (existing or {}).get("quarters") and not incoming.get("quarters"):
        merged["quarters"] = existing["quarters"]
    return merged


def load_school_calendar(refresh=True):
    """Load school years from school_calendar.json, optionally refresh from TUSD."""
    data = {
        "district": "Tustin Unified School District",
        "source_url": TUSD_CALENDAR_URL,
        "years": [dict(y) for y in _DEFAULT_SCHOOL_YEARS],
    }
    default_by_id = {y["id"]: y for y in _DEFAULT_SCHOOL_YEARS}
    if CALENDAR_FILE.exists():
        try:
            file_data = json.loads(CALENDAR_FILE.read_text())
            if file_data.get("years"):
                data.update(file_data)
                data["years"] = [
                    _merge_calendar_year(default_by_id.get(y.get("id")), y)
                    for y in (data.get("years") or [])
                ]
        except (json.JSONDecodeError, OSError):
            pass

    if refresh and env_truthy("SKIP_CALENDAR_REFRESH") is not True:
        remote_years = fetch_tusd_school_years()
        if remote_years:
            # Merge by id (remote first/last win; curated quarters stay)
            by_id = {y["id"]: y for y in data.get("years") or []}
            for y in remote_years:
                by_id[y["id"]] = _merge_calendar_year(by_id.get(y["id"]), y)
            data["years"] = sorted(by_id.values(), key=lambda y: y.get("first_day") or "")
            data["source_url"] = TUSD_CALENDAR_URL
            # Only rewrite the committed file when year dates actually change.
            # CI should not churn updated_at on every scrape.
            prev_years = []
            if CALENDAR_FILE.exists():
                try:
                    prev_years = (json.loads(CALENDAR_FILE.read_text()) or {}).get("years") or []
                except (json.JSONDecodeError, OSError):
                    prev_years = []
            years_changed = (
                [_year_fingerprint(y) for y in data.get("years") or []]
                != [_year_fingerprint(y) for y in prev_years]
            )
            if years_changed and os.getenv("GITHUB_ACTIONS") != "true":
                data["updated_at"] = datetime.now(timezone.utc).date().isoformat()
                try:
                    CALENDAR_FILE.write_text(json.dumps(data, indent=2) + "\n")
                except OSError:
                    pass
    return data


def school_session_window(today=None, calendar=None):
    """Return the school-year dict containing today, or None if outside all windows (summer)."""
    today = today or pacific_today()
    if isinstance(today, datetime):
        today = today.date()
    calendar = calendar or load_school_calendar(refresh=False)
    for y in calendar.get("years") or []:
        first = _parse_iso_date_str(y.get("first_day"))
        last = _parse_iso_date_str(y.get("last_day"))
        if first and last and first <= today <= last:
            return y
    return None


def next_first_day(today=None, calendar=None):
    """Next first day of school on or after today (for UI messaging)."""
    today = today or pacific_today()
    if isinstance(today, datetime):
        today = today.date()
    calendar = calendar or load_school_calendar(refresh=False)
    candidates = []
    for y in calendar.get("years") or []:
        first = _parse_iso_date_str(y.get("first_day"))
        if first and first >= today:
            candidates.append(first)
    return min(candidates) if candidates else None


def year_quarters(year):
    """Official 6–12 quarter end dates for a school-year dict, or None if incomplete."""
    if not year:
        return None
    raw = year.get("quarters") or {}
    ends = {}
    for key in _QUARTER_END_KEYS:
        parsed = _parse_iso_date_str(raw.get(key))
        if not parsed and key == "q4_end":
            parsed = _parse_iso_date_str(year.get("last_day"))
        if not parsed:
            return None
        ends[key] = parsed
    return ends


def current_quarter_end(today, quarters):
    """Return (label, end_date) for the quarter containing today (inclusive ends)."""
    if not quarters:
        return None, None
    for i, key in enumerate(_QUARTER_END_KEYS, start=1):
        end = quarters[key]
        if today <= end:
            return f"Q{i}", end
    return "Q4", quarters["q4_end"]


def year_progress_facts(today=None, year=None, calendar=None):
    """Calendar-day year/quarter progress from school_calendar first/last + quarter ends.

    Days-left is (end - today).days — today exclusive, end inclusive.
    Day N of year is (today - first_day).days + 1.
    """
    today = today or pacific_today()
    if isinstance(today, datetime):
        today = today.date()
    if year is None:
        calendar = calendar or load_school_calendar(refresh=False)
        year = school_session_window(today=today, calendar=calendar)
    if not year:
        return {"in_session": False}
    first = _parse_iso_date_str(year.get("first_day"))
    last = _parse_iso_date_str(year.get("last_day"))
    if not first or not last:
        return {"in_session": False}
    in_session = first <= today <= last
    span = (last - first).days
    elapsed = (today - first).days
    if span <= 0:
        progress_pct = 0.0
    else:
        progress_pct = max(0.0, min(100.0, (elapsed / span) * 100.0))

    quarters = year_quarters(year)
    q_label, q_end = current_quarter_end(today, quarters)
    ticks = []
    if quarters and span > 0:
        starts = (
            ("Q1", first),
            ("Q2", quarters["q1_end"] + timedelta(days=1)),
            ("Q3", quarters["q2_end"] + timedelta(days=1)),
            ("Q4", quarters["q3_end"] + timedelta(days=1)),
        )
        for label, start in starts:
            ticks.append({
                "label": label,
                "date": start.isoformat(),
                "pct": max(0.0, min(100.0, ((start - first).days / span) * 100.0)),
            })

    return {
        "in_session": in_session,
        "year_id": year.get("id"),
        "first_day": first.isoformat(),
        "last_day": last.isoformat(),
        "day_of_year": elapsed + 1,
        "year_days_left": (last - today).days,
        "progress_pct": progress_pct,
        "quarter": q_label,
        "quarter_end": q_end.isoformat() if q_end else None,
        "quarter_days_left": (q_end - today).days if q_end else None,
        "quarters": {k: v.isoformat() for k, v in quarters.items()} if quarters else None,
        "ticks": ticks,
    }


def _nearest_school_year(today, calendar):
    """Active year, else upcoming, else most recently completed."""
    active = school_session_window(today=today, calendar=calendar)
    if active:
        return active
    upcoming = None
    completed = []
    for y in calendar.get("years") or []:
        first = _parse_iso_date_str(y.get("first_day"))
        last = _parse_iso_date_str(y.get("last_day"))
        if first and first > today:
            if upcoming is None or first < _parse_iso_date_str(upcoming.get("first_day")):
                upcoming = y
        elif last and last < today:
            completed.append((last, y))
    if upcoming:
        return upcoming
    if completed:
        completed.sort(key=lambda t: t[0], reverse=True)
        return completed[0][1]
    return None


def school_session_payload(calendar=None, today=None, paused=None, reason=None, extra=None):
    """Embed TUSD session + official 6–12 quarter ends for the dashboard header."""
    calendar = calendar or load_school_calendar(refresh=False)
    today = today or pacific_today()
    if isinstance(today, datetime):
        today = today.date()
    if paused is None:
        paused = is_calendar_summer_break(today=today, calendar=calendar)
    year = _nearest_school_year(today, calendar)
    nxt = next_first_day(today=today, calendar=calendar)
    payload = {
        "active": not paused,
        "reason": reason or ("TUSD school calendar" if paused else "in session"),
        "year_id": (year or {}).get("id"),
        "first_day": (year or {}).get("first_day"),
        "last_day": (year or {}).get("last_day"),
        "next_first_day": nxt.isoformat() if nxt else None,
        "calendar_source": calendar.get("source_url") or TUSD_CALENDAR_URL,
    }
    quarters = year_quarters(year) if year else None
    if quarters:
        payload["quarters"] = {k: v.isoformat() for k, v in quarters.items()}
    if extra:
        payload.update(extra)
    return payload


def _school_year_aeries_label(year_dict):
    """Turn calendar year dict into Aeries label like 2026-2027."""
    if not year_dict:
        return None
    first = _parse_iso_date_str(year_dict.get("first_day"))
    last = _parse_iso_date_str(year_dict.get("last_day"))
    if not first:
        return None
    end_y = last.year if last else first.year + 1
    return f"{first.year}-{end_y}"


# Days before first instructional day when we start showing *new* year attendance
# (schedules post early; last year's totals would otherwise stick around).
ATTENDANCE_UPCOMING_LEAD_DAYS = 30


def target_attendance_year_label(today=None, calendar=None):
    """Aeries-style year label (e.g. 2025-2026) for the school year we should display.

    - During a session: the active school year
    - Near / after the next first day (within ATTENDANCE_UPCOMING_LEAD_DAYS): upcoming year
      so early schedules don't still show last year's absences/tardies
    - Mid-summer otherwise: the year that most recently completed
    """
    today = today or pacific_today()
    if isinstance(today, datetime):
        today = today.date()
    calendar = calendar or load_school_calendar(refresh=False)

    active = school_session_window(today=today, calendar=calendar)
    if active:
        return _school_year_aeries_label(active)

    upcoming = None
    completed = []
    for y in calendar.get("years") or []:
        first = _parse_iso_date_str(y.get("first_day"))
        last = _parse_iso_date_str(y.get("last_day"))
        if not first:
            continue
        label = _school_year_aeries_label(y)
        if first > today:
            if upcoming is None or first < _parse_iso_date_str(upcoming.get("first_day")):
                upcoming = y
        elif last and last < today:
            completed.append((last, label))
        elif first <= today:
            # first day passed but outside last_day window shouldn't happen often
            completed.append((first, label))

    if upcoming:
        first = _parse_iso_date_str(upcoming.get("first_day"))
        if first and 0 <= (first - today).days <= ATTENDANCE_UPCOMING_LEAD_DAYS:
            return _school_year_aeries_label(upcoming)

    if completed:
        completed.sort(key=lambda t: t[0], reverse=True)
        return completed[0][1]

    if upcoming:
        return _school_year_aeries_label(upcoming)
    return None


def empty_attendance_for_year(year_label, reason="not_started"):
    """Zeros for a school year that has no Attendance History card yet."""
    return {
        "absences": 0,
        "tardies": 0,
        "excused": 0,
        "unexcused": 0,
        "days_enrolled": 0,
        "days_present": 0,
        "year": year_label,
        "school": None,
        "source": "default_empty",
        "year_source": reason,
        "not_started": True,
    }


def is_calendar_summer_break(today=None, calendar=None):
    """True when today is outside every instructional school-year window."""
    return school_session_window(today=today, calendar=calendar) is None


def is_summer_break(previous_data=None):
    """
    Pause Aeries scraping during summer (and forced break).

    Priority:
      1. SUMMER_BREAK env (GitHub variable / local) — explicit override
      2. TUSD school calendar (school_calendar.json ± live refresh)
      3. summer_break field on grades_data.json
    """
    env = env_truthy("SUMMER_BREAK")
    if env is not None:
        return env

    try:
        calendar = load_school_calendar(refresh=True)
        # Calendar is authoritative when available
        if calendar.get("years"):
            paused = is_calendar_summer_break(calendar=calendar)
            return paused
    except Exception as e:
        print(f"  WARNING: school calendar check failed ({e}); falling back")

    if previous_data is None:
        previous_data = {}
        if OUTPUT_FILE.exists():
            try:
                previous_data = json.loads(OUTPUT_FILE.read_text())
            except Exception:
                previous_data = {}
    return bool(previous_data.get("summer_break", False))


def student_log_label(index, student=None):
    """CI-safe label — never print names or student numbers."""
    return f"student {index}"


def slot_public_label(index):
    """Slot name safe for a failed run. Never a name or a student number."""
    if index == 1:
        return "older kid"
    if index == 2:
        return "younger kid"
    return f"student {index}"


def assignment_count(student_data):
    return sum(
        len(group.get("assignments") or [])
        for group in (student_data or {}).get("assignments_by_class") or []
    )


def student_grades_missing(student, in_session):
    classes = [
        row for row in (student or {}).get("classes") or []
        if isinstance(row, dict) and (row.get("course_name") or "").strip()
    ]
    if not classes:
        return True
    return bool(in_session) and assignment_count(student) == 0


def portal_looks_incomplete(student_data, prior, in_session=True):
    """Return a reason string when a scrape looks like portal HTML drift, else None."""
    if not in_session or not prior:
        return None
    classes = [
        c for c in (student_data or {}).get("classes") or []
        if (c.get("course_name") or "").strip()
    ]
    prior_classes = [
        c for c in (prior.get("classes") or [])
        if (c.get("course_name") or "").strip()
    ]
    if prior_classes and not classes:
        return "class list empty after a prior scrape with classes"
    prev_n = assignment_count(prior)
    now_n = assignment_count(student_data)
    if prev_n >= 10 and now_n < prev_n * 0.5:
        return f"assignment count dropped {prev_n} → {now_n}"
    return None


def redact_probe_text(text, student):
    """Strip configured identifiers from probe dumps (public Actions logs)."""
    out = text or ""
    for val in (student.get("name"), student.get("sn"), EMAIL):
        if val:
            out = out.replace(str(val), "[redacted]")
    return out


def _present_secret(name):
    return str(os.getenv(name) or "").strip()


def _missing_kid_secrets():
    """Slot labels for an empty kid name or student-number secret. Never the value."""
    missing = []
    for index in (1, 2):
        label = f"student {index}"
        if not _present_secret(f"STUDENT_{index}_NAME"):
            missing.append(f"name secret for {label}")
        if not _present_secret(f"STUDENT_{index}_SN"):
            missing.append(f"student number secret for {label}")
    return missing


def require_scrape_config():
    if not EMAIL or not PASSWORD:
        raise ScrapeError("AERIES_EMAIL and AERIES_PASSWORD must be set in .env")
    missing = _missing_kid_secrets()
    if missing:
        raise ScrapeError("missing " + " and ".join(missing))
    if not STUDENTS:
        raise ScrapeError("No students configured in .env (need STUDENT_1_SN at minimum)")


def _login_once():
    session = TimeoutSession()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    })

    login_url = f"{BASE_URL}/student/LoginParent.aspx"
    resp = session.get(login_url)
    if resp.status_code != 200:
        raise ScrapeError(f"Could not load login page (status {resp.status_code})")

    login_data = {
        "portalAccountUsername": EMAIL,
        "portalAccountPassword": PASSWORD,
        "checkCookiesEnabled": "true",
        "g-recaptcha-request-token": "",
        "submit": "",
    }

    resp = session.post(login_url, data=login_data, allow_redirects=True)

    if "LoginParent" in resp.url:
        error_match = re.search(r'class="[^"]*error[^"]*"[^>]*>([^<]+)', resp.text, re.IGNORECASE)
        detail = error_match.group(1).strip() if error_match else "still on login page after submit"
        raise ScrapeError(f"Login failed — {detail}")

    print("Logged in successfully")
    return session


def login():
    """Log into Aeries. Retry ReadTimeout/ConnectTimeout a few times, then fail."""
    for attempt in range(1, LOGIN_TIMEOUT_ATTEMPTS + 1):
        try:
            return _login_once()
        except _LOGIN_TIMEOUTS:
            if attempt >= LOGIN_TIMEOUT_ATTEMPTS:
                raise
            print(
                f"Login timed out (attempt {attempt}/{LOGIN_TIMEOUT_ATTEMPTS}); retrying..."
            )
            time.sleep(LOGIN_RETRY_DELAY_SEC)


def switch_student(session, school_code, student_sn):
    url = f"{BASE_URL}/student/ChangeStudent.aspx"
    params = {"SC": school_code, "SN": student_sn}
    resp = session.get(url, params=params, allow_redirects=True)
    final_url = resp.url or ""
    if "LoginParent" in final_url:
        raise ScrapeError("student switch returned the login page")
    if resp.status_code != 200:
        raise ScrapeError(f"student switch failed (status {resp.status_code})")
    field = BeautifulSoup(resp.text or "", "html.parser").find(
        id=re.compile(r"txtBackpackStudentID$")
    )
    if field is None:
        print("::warning::student switch could not confirm the active student (field not on page)")
        return _SwitchResult(False, resp.text or "")
    shown = str(field.get("value") or "").strip()
    if shown != str(student_sn):
        raise ScrapeError("student switch did not change the active student")
    return _SwitchResult(True)


class _SwitchResult:
    def __init__(self, confirmed, html=""):
        self.confirmed = confirmed
        self.html = html


_EXACT_ID_RE = re.compile(r"^student[-_ ]?id$", re.I)
_EXACT_NAME_RE = re.compile(r"^student[-_ ]?name$", re.I)
_BACKPACK_ID_RE = re.compile(r"txtBackpackStudentID$", re.I)
_SAFE_LOG_TOKEN = re.compile(r"^[A-Za-z0-9#._-]+$")
_NAME_CLASS_MARKERS = {
    "studentname": "StudentName",
    "student-name": "StudentName",
    "student_name": "StudentName",
}
_ID_CLASS_MARKERS = {
    "studentid": "student-id",
    "student-id": "student-id",
    "student_id": "student-id",
}
_SKIPPED_NAME_CLASSES = ("SchoolName", "StudentGrade")


def _class_list(el):
    return [str(token) for token in (el.get("class") or [])]


def _class_is(el, token):
    folded = token.casefold()
    return any(part.casefold() == folded for part in _class_list(el))


def _is_id_field(el):
    el_id = str(el.get("id") or "")
    if _BACKPACK_ID_RE.search(el_id) or _EXACT_ID_RE.match(el_id):
        return True
    return any(_EXACT_ID_RE.match(token) for token in _class_list(el))


def _is_portal_sn(el):
    for attr in ("id", "name"):
        folded = str(el.get(attr) or "").casefold()
        if "ctl00" in folded and folded.endswith("_sn"):
            return True
    return False


def _is_student_number(el):
    if _is_portal_sn(el):
        return True
    return bool(_BACKPACK_ID_RE.search(str(el.get("id") or "")))


def _is_name_field(el):
    el_id = str(el.get("id") or "")
    if _EXACT_NAME_RE.match(el_id):
        return True
    return any(_EXACT_NAME_RE.match(token) for token in _class_list(el))


def _walk_parents(el):
    node = el
    while node is not None and hasattr(node, "get"):
        yield node
        node = getattr(node, "parent", None)


def _in_student_menu(el):
    for node in _walk_parents(el):
        el_id = str(node.get("id") or "")
        if el_id.casefold() == "studentnamedropdownmenu":
            return True
        if any(token.casefold() == "studentnamedropdownoption" for token in _class_list(node)):
            return True
    return False


def _ancestor_id_is(el, ident):
    folded = ident.casefold()
    return any(str(node.get("id") or "").casefold() == folded for node in _walk_parents(el))


def _in_left_side(el):
    return any(_class_is(node, "LeftSide") for node in _walk_parents(el))


def _is_active_name_element(el):
    if not _is_name_field(el) or _in_student_menu(el):
        return False
    in_header = _ancestor_id_is(el, "StudentNameDropDown") or _ancestor_id_is(
        el, "AeriesFullPageStudentName"
    )
    if not in_header:
        return False
    if _in_left_side(el):
        return True
    parent = getattr(el, "parent", None)
    if parent is None or not hasattr(parent, "get"):
        return False
    parent_id = str(parent.get("id") or "").casefold()
    return parent_id in ("studentnamedropdown", "aeriesfullpagestudentname")


def _inside_skipped_label(node, stop):
    parent = getattr(node, "parent", None)
    while parent is not None and parent is not stop:
        if any(_class_is(parent, name) for name in _SKIPPED_NAME_CLASSES):
            return True
        parent = getattr(parent, "parent", None)
    return False


def _collapse_ws(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _name_text(el):
    chunks = []
    for node in el.descendants:
        if not isinstance(node, str):
            continue
        if _inside_skipped_label(node, el):
            continue
        chunks.append(str(node))
    return _collapse_ws(" ".join(chunks))


def _name_tokens(value):
    text = _collapse_ws(value).casefold()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    text = text.replace("_", " ")
    return [part for part in text.split() if part]


def _one_extra_middle(longer, shorter):
    if len(longer) != len(shorter) + 1 or len(shorter) < 2:
        return False
    if longer[0] == shorter[0] and longer[-1] == shorter[-1]:
        long_mid = longer[1:-1]
        short_mid = shorter[1:-1]
        if len(long_mid) != len(short_mid) + 1:
            return False
        for index in range(len(long_mid)):
            reduced = long_mid[:index] + long_mid[index + 1:]
            if reduced == short_mid:
                return True
        return False
    if len(shorter) != 2:
        return False
    if longer[:2] == list(reversed(shorter)):
        return True
    return longer[0] == shorter[-1] and longer[-1] == shorter[0]


def _names_equivalent(expected, actual):
    left = _name_tokens(expected)
    right = _name_tokens(actual)
    if not left or not right:
        return False
    if left == right:
        return True
    if len(left) == 2 and len(right) == 2 and left == list(reversed(right)):
        return True
    if len(right) == len(left) + 1 and _one_extra_middle(right, left):
        return True
    if len(left) == len(right) + 1 and _one_extra_middle(left, right):
        return True
    return False


def _normalized_exact_name(expected, actual):
    """Same name after case, spacing, and punctuation, including Last/First for two tokens.

    An extra middle token is not an exact match.
    """
    left = _name_tokens(expected)
    right = _name_tokens(actual)
    if not left or not right:
        return False
    if left == right:
        return True
    return len(left) == 2 and len(right) == 2 and left == list(reversed(right))


def _tokens_cover(expected, actual):
    need = _name_tokens(expected)
    have = _name_tokens(actual)
    if not need:
        return False
    remaining = list(have)
    for token in need:
        if token not in remaining:
            return False
        remaining.remove(token)
    return True


def _sibling_rows(student, others):
    current = str((student or {}).get("sn") or "").strip()
    source = STUDENTS if others is None else others
    rows = []
    for row in source or []:
        if not isinstance(row, dict):
            continue
        sn = str(row.get("sn") or "").strip()
        if not sn or sn == current:
            continue
        rows.append(row)
    return rows


def _other_sns(siblings):
    return {str(row.get("sn") or "").strip() for row in siblings if str(row.get("sn") or "").strip()}


def _safe_log_token(value, fallback):
    text = str(value or "")
    if _SAFE_LOG_TOKEN.fullmatch(text):
        return text
    return fallback


def _element_tag(el):
    return _safe_log_token(str(el.name or "").lower(), "element")


def _element_selector(el):
    pieces = [_element_tag(el)]
    el_id = str(el.get("id") or "")
    if _BACKPACK_ID_RE.search(el_id):
        pieces.append("#txtBackpackStudentID")
    elif _is_portal_sn(el):
        pieces.append("#ctl00_SN")
    elif _EXACT_NAME_RE.match(el_id):
        pieces.append("#StudentName")
    elif _EXACT_ID_RE.match(el_id):
        pieces.append("#student-id")
    seen = set(pieces)
    for token in _class_list(el):
        marker = _NAME_CLASS_MARKERS.get(token.casefold()) or _ID_CLASS_MARKERS.get(token.casefold())
        if not marker:
            continue
        piece = "." + marker
        if piece not in seen:
            pieces.append(piece)
            seen.add(piece)
    return _safe_log_token("".join(pieces), _element_tag(el))


def _name_location(el):
    if _in_student_menu(el):
        return "menu"
    if _is_active_name_element(el):
        return "active"
    return "other"


def _log_identity(page, el, location, length, flags):
    parts = [
        "identity",
        f"page={int(page)}",
        f"element={_element_tag(el)}",
        f"selector={_element_selector(el)}",
        f"location={_safe_log_token(location, 'other')}",
        f"len={int(length)}",
    ]
    for key, value in flags:
        parts.append(f"{_safe_log_token(key, 'flag')}={'true' if value else 'false'}")
    print(" ".join(parts))


def _field_token(el):
    value = _collapse_ws(el.get("value") or "")
    if value:
        return value
    return _collapse_ws(el.get_text(" ", strip=True))


_PUNCT_CLASS = {
    ",": "comma",
    ".": "period",
    "'": "apostrophe",
    "-": "hyphen",
    "/": "slash",
    "(": "open-paren",
    ")": "close-paren",
}


def _char_class(ch):
    if ch.isalpha():
        return "letter"
    if ch.isdigit():
        return "digit"
    if ch.isspace():
        return "space"
    return "punct"


def _header_shape(text):
    """Names-free shape of an active label: classes, token counts, punct positions."""
    collapsed = _collapse_ws(text)
    tokens = _name_tokens(collapsed)
    runs = []
    punct = []
    for index, ch in enumerate(collapsed):
        kind = _char_class(ch)
        if kind == "punct":
            punct.append(f"{index}:{_PUNCT_CLASS.get(ch, 'other')}")
        if runs and runs[-1][0] == kind:
            runs[-1][1] += 1
        else:
            runs.append([kind, 1])
    classes = ",".join(f"{kind}:{count}" for kind, count in runs) or "empty"
    lengths = ",".join(str(len(token)) for token in tokens) or "0"
    marks = ",".join(punct) or "none"
    return f"tokens={len(tokens)} token_lens={lengths} classes={classes} punct={marks}"


def _log_header_shape(page, el, text):
    print(
        "header-shape "
        f"page={int(page)} selector={_element_selector(el)} {_header_shape(text)}"
    )


_PLACEHOLDER_NAME = re.compile(r"^Student \d+$")


def _name_is_configured(student):
    name = str((student or {}).get("name") or "").strip()
    return bool(name) and _PLACEHOLDER_NAME.fullmatch(name) is None


def _label_relation(text, student, siblings):
    """other, both, or None. both means the label contains each kid's full name.

    An exact or normalized-exact match to the other kid is other, even when this
    kid's name is contained in that label.
    """
    for row in siblings:
        other = str(row.get("name") or "")
        if other and _normalized_exact_name(other, text):
            return "other"
    self_name = str((student or {}).get("name") or "")
    self_hit = _tokens_cover(self_name, text) or _names_equivalent(self_name, text)
    other_hit = False
    for row in siblings:
        other = str(row.get("name") or "")
        if other and (_names_equivalent(other, text) or _tokens_cover(other, text)):
            other_hit = True
            break
    if other_hit and self_hit:
        return "both"
    if other_hit:
        return "other"
    return None


def _name_state(texts, saw_element, student, siblings):
    if not texts:
        return "unreadable" if saw_element else "absent"
    relations = [_label_relation(text, student, siblings) for text in texts]
    if "other" in relations:
        return "other"
    if "both" in relations:
        return "both"
    expected = str((student or {}).get("name") or "").strip()
    if expected and all(_names_equivalent(expected, text) for text in texts):
        return "match"
    return "mismatch"


def _sn_verdict(tokens, student, siblings):
    present = [token for token in tokens if token]
    if not present:
        return "absent"
    sn = str((student or {}).get("sn") or "").strip()
    others = _other_sns(siblings)
    saw_self = False
    saw_foreign = False
    for token in present:
        if token in others:
            return "other"
        if sn and token == sn:
            saw_self = True
        else:
            saw_foreign = True
    if saw_self and not saw_foreign:
        return "match"
    return "foreign"


def _heading_verdict(soup, student, siblings, page):
    expected = _collapse_ws((student or {}).get("name") or "")
    if not expected:
        return "absent"
    for el in soup.find_all(["h1", "h2"]):
        if _is_name_field(el) or _in_student_menu(el):
            continue
        text = _collapse_ws(el.get_text(" ", strip=True))
        if not text:
            continue
        other = _label_relation(text, student, siblings) in ("other", "both")
        self_exact = text == expected
        if not self_exact and not other:
            continue
        _log_identity(
            page,
            el,
            "heading",
            len(text),
            (
                ("exact", self_exact),
                ("normalized", _names_equivalent(expected, text)),
                ("other_kid", other),
                ("token_subset", _tokens_cover(expected, text)),
            ),
        )
        if self_exact and not other:
            return "match"
        return "mismatch"
    return "absent"


def _page_verdict(sn_verdict, name_verdict, saw_menu, heading, name_configured=True):
    if sn_verdict == "other" or name_verdict == "other":
        return "mismatch"
    if name_verdict == "both" and not (name_configured and sn_verdict == "match"):
        return "mismatch"
    if sn_verdict == "match":
        if not name_configured and name_verdict == "mismatch":
            return "mismatch"
        return "match"
    if sn_verdict == "foreign":
        return "mismatch"
    if name_verdict == "match":
        return "match"
    if name_verdict == "mismatch":
        return "mismatch"
    if name_verdict == "unreadable":
        return "absent"
    if saw_menu:
        return "mismatch"
    return heading


def header_identity(html, student, siblings=None, page=0):
    soup = BeautifulSoup(html or "", "html.parser")
    if siblings is None:
        siblings = _sibling_rows(student, None)
    expected = _collapse_ws((student or {}).get("name") or "")
    sn = str((student or {}).get("sn") or "").strip()
    others = _other_sns(siblings)
    active_texts = []
    other_texts = []
    sn_tokens = []
    saw_menu = False
    saw_active_element = False
    saw_other_span = False
    for el in soup.find_all(True):
        if _is_student_number(el):
            token = _field_token(el)
            _log_identity(
                page,
                el,
                "id",
                len(token),
                (
                    ("numeric", bool(re.fullmatch(r"\d+", token)) if token else False),
                    ("equals_expected", bool(sn) and token == sn),
                    ("equals_other", token in others if token else False),
                ),
            )
            if token:
                sn_tokens.append(token)
            continue
        if _is_id_field(el):
            token = _field_token(el)
            equals_other = bool(token) and token in others
            if equals_other:
                saw_other_span = True
            _log_identity(
                page,
                el,
                "ignored",
                len(token),
                (
                    ("numeric", bool(re.fullmatch(r"\d+", token)) if token else False),
                    ("equals_expected", bool(sn) and token == sn),
                    ("equals_other", equals_other),
                ),
            )
            continue
        if not _is_name_field(el):
            continue
        text = _name_text(el)
        _log_identity(
            page,
            el,
            _name_location(el),
            len(text),
            (
                ("exact", bool(expected) and text == expected),
                ("normalized", _names_equivalent(expected, text)),
                ("other_kid", _label_relation(text, student, siblings) in ("other", "both")),
                ("token_subset", _tokens_cover(expected, text)),
            ),
        )
        if _in_student_menu(el):
            saw_menu = True
            continue
        if _is_active_name_element(el):
            saw_active_element = True
            _log_header_shape(page, el, text)
            if text:
                active_texts.append(text)
            continue
        if text:
            other_texts.append(text)
    if active_texts or saw_active_element:
        name_verdict = _name_state(active_texts, saw_active_element, student, siblings)
    elif other_texts:
        name_verdict = _name_state(other_texts, False, student, siblings)
    else:
        name_verdict = "absent"
    sn_verdict = _sn_verdict(sn_tokens, student, siblings)
    if saw_other_span:
        sn_verdict = "other"
    heading = "absent"
    if name_verdict == "absent" and sn_verdict == "absent" and not saw_menu:
        heading = _heading_verdict(soup, student, siblings, page)
    return _page_verdict(
        sn_verdict,
        name_verdict,
        saw_menu,
        heading,
        name_configured=_name_is_configured(student),
    )


def _course_set(classes):
    names = set()
    for row in classes or []:
        raw = str((row or {}).get("course_name") or "").strip()
        name = re.sub(r"\s+", " ", raw).casefold()
        if name:
            names.add(name)
    return names


def _class_set_confirms(classes, prior, siblings, other_priors):
    current = _course_set(classes)
    expected = _course_set((prior or {}).get("classes"))
    if not current or not expected or current != expected:
        return False
    if not siblings:
        return True
    priors = list(other_priors or [])
    if len(priors) != len(siblings):
        return False
    for row in priors:
        other_set = _course_set((row or {}).get("classes"))
        if not other_set or other_set == current:
            return False
    return True


def slot_identity_ok(pages, student, classes, prior, others=None, other_priors=None):
    siblings = _sibling_rows(student, others)
    verdicts = [
        header_identity(html, student, siblings, page=index)
        for index, html in enumerate(pages or [])
    ]
    if "mismatch" in verdicts:
        print("::warning::student identity header did not match this slot")
        return False
    if "match" in verdicts:
        return True
    if _class_set_confirms(classes, prior, siblings, other_priors):
        return True
    print("::warning::student identity class set did not match this slot")
    return False


def fetch_class_summary(session):
    url = f"{BASE_URL}/student/Widgets/ClassSummary/GetClassSummary"
    params = {"IsProfile": "True"}
    resp = session.get(url, params=params, allow_redirects=True)
    final_url = resp.url or ""
    if "LoginParent" in final_url:
        raise ScrapeError("class summary returned the login page")
    if resp.status_code != 200:
        raise ScrapeError(f"class summary failed (status {resp.status_code})")
    if "json" not in resp.headers.get("content-type", "").lower():
        raise ScrapeError("class summary was not JSON")
    try:
        return resp.json()
    except ValueError as exc:
        raise ScrapeError("class summary was not JSON") from exc


def _parse_att_summary_area(html):
    """Parse #AttendanceSummaryArea on Attendance.aspx (current-year totals)."""
    soup = BeautifulSoup(html, "html.parser")
    area = soup.find(id="AttendanceSummaryArea") or soup.find(
        class_=re.compile(r"AttendanceSummary", re.I)
    )
    if not area:
        return None
    text = re.sub(r"\s+", " ", area.get_text(" ", strip=True))
    # Year Days Enrolled: 0 Days Present: 0 Days Excused: 0 Days Unexcused: 0 Periods Tardy: 0 ...
    def grab(label):
        m = re.search(rf"{label}\s*:\s*(\d+)", text, re.I)
        return int(m.group(1)) if m else None

    enrolled = grab(r"Days\s+Enrolled")
    present = grab(r"Days\s+Present")
    excused = grab(r"Days\s+Excused")
    unexcused = grab(r"Days\s+Unexcused")
    tardies = grab(r"Periods\s+Tardy")
    if all(v is None for v in (enrolled, present, excused, unexcused, tardies)):
        return None
    absences = None
    if excused is not None or unexcused is not None:
        absences = (excused or 0) + (unexcused or 0)
    return {
        "absences": absences,
        "tardies": tardies,
        "excused": excused,
        "unexcused": unexcused,
        "days_enrolled": enrolled,
        "days_present": present,
        "year": None,
        "source": "Attendance.aspx#AttendanceSummaryArea",
        "raw": text[:200],
    }


def _parse_history_year_cards(html, prefer_year=None):
    """Parse Attendance History Summary cards.

    Cards look like:
      2025-2026 Legacy Magnet Academy (...) Program: Home School: Grade: 9
      Enrolled: 180 Present: 178 Absent: 2 ...

    prefer_year: Aeries label like '2025-2026' from TUSD calendar alignment.
    """
    soup = BeautifulSoup(html, "html.parser")
    page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))

    pattern = re.compile(
        r"(20\d{2}\s*[-–]\s*20\d{2})\s+"
        r"(.+?)\s+Program:\s*(\w*)\s*"
        r".{0,40}?"
        r"Enrolled:\s*(\d+)\s*Present:\s*(\d+)\s*Absen\w*:\s*(\d+)",
        re.I,
    )
    cards = []
    for m in pattern.finditer(page_text):
        year = re.sub(r"\s+", "", m.group(1).replace("–", "-"))
        school = m.group(2).strip()[:80]
        program = (m.group(3) or "").strip().upper()
        enrolled = int(m.group(4))
        present = int(m.group(5))
        absent = int(m.group(6))
        is_transfer = program in ("I", "H") or enrolled < 20
        cards.append({
            "year": year,
            "days_enrolled": enrolled,
            "days_present": present,
            "absences": absent,
            "school": school,
            "program": program,
            "is_transfer": is_transfer,
        })

    if not cards:
        for m in re.finditer(
            r"(20\d{2}\s*[-–]\s*20\d{2}).{0,160}?"
            r"Enrolled:\s*(\d+)\s*Present:\s*(\d+)\s*Absen\w*:\s*(\d+)",
            page_text,
            re.I,
        ):
            year = re.sub(r"\s+", "", m.group(1).replace("–", "-"))
            enrolled = int(m.group(2))
            cards.append({
                "year": year,
                "days_enrolled": enrolled,
                "days_present": int(m.group(3)),
                "absences": int(m.group(4)),
                "school": "",
                "program": "",
                "is_transfer": enrolled < 20,
            })

    if not cards:
        return None

    seen = set()
    unique = []
    for c in cards:
        key = (c["year"], c["days_enrolled"], c["absences"], c["days_present"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)

    full = [c for c in unique if not c["is_transfer"] and c["days_enrolled"] >= 100]
    pool = full or [c for c in unique if not c["is_transfer"]] or unique

    prefer_year = (prefer_year or "").replace("–", "-").replace(" ", "")
    best = None
    if prefer_year:
        for c in pool:
            if c["year"] == prefer_year:
                best = c
                break
        # Do not fall back to another year when a specific year was requested —
        # that is what kept last year's absences/tardies after schedules posted.
        if best is None:
            return None
    if best is None:
        pool.sort(key=lambda c: c["year"], reverse=True)
        best = pool[0]

    year_compact = best["year"]
    # Period tardy totals for that year only (T = tardy, V = excused tardy in TUSD)
    tardies = 0
    for m in re.finditer(
        rf"\b[TV]\s+{re.escape(year_compact)}\s+(?:EXTARDY|TARDY)\b.{{0,60}}?Total:\s*(\d+)",
        page_text,
        re.I,
    ):
        tardies += int(m.group(1))

    return {
        "absences": best["absences"],
        "tardies": tardies if tardies else 0,
        "excused": None,
        "unexcused": None,
        "days_enrolled": best["days_enrolled"],
        "days_present": best["days_present"],
        "year": best["year"],
        "school": best.get("school"),
        "source": "AttendanceHistory.aspx",
        "year_source": "calendar" if prefer_year and best["year"] == prefer_year else "latest_card",
    }


def parse_attendance_html(html, source_hint="", prefer_year=None):
    """Extract absence/tardy counts from Attendance or AttendanceHistory HTML."""
    if not html:
        return None

    prefer_year = prefer_year or target_attendance_year_label()
    prefer_norm = (prefer_year or "").replace("–", "-").replace(" ", "")

    # Live summary strip — only trust when it matches the year we want (or no prefer)
    summary = _parse_att_summary_area(html)
    if summary and (summary.get("days_enrolled") or 0) > 0:
        sy = (summary.get("year") or "").replace("–", "-").replace(" ", "")
        if sy and prefer_norm and sy != prefer_norm:
            pass  # wrong year (common mid-summer); fall through to history
        elif sy:
            summary["year"] = sy
            return summary
        elif prefer_norm and school_session_window() is not None:
            # Unlabelled strip during active session only
            summary["year"] = prefer_year
            return summary
        elif not prefer_norm:
            summary["year"] = summary.get("year") or prefer_year
            return summary

    history = _parse_history_year_cards(html, prefer_year=prefer_year)
    if history and history.get("days_enrolled") is not None:
        return history

    return None


def fetch_attendance(session, prefer_year=None):
    """Return attendance for the calendar-aligned school year."""
    prefer_year = prefer_year or target_attendance_year_label()
    if prefer_year:
        print(f"  Attendance target year: {prefer_year}")

    hist = session.get(
        f"{BASE_URL}/student/AttendanceHistory.aspx",
        allow_redirects=True,
        timeout=90,
    )
    if hist.status_code == 200 and "LoginParent" not in hist.url and "NotFound" not in hist.url:
        parsed = parse_attendance_html(hist.text, "history", prefer_year=prefer_year)
        if parsed and parsed.get("absences") is not None:
            return parsed

    att = session.get(
        f"{BASE_URL}/student/Attendance.aspx",
        allow_redirects=True,
        timeout=60,
    )
    if att.status_code != 200 or "LoginParent" in att.url:
        print("  Attendance pages unavailable")
        if prefer_year:
            print(f"  No attendance data for {prefer_year} — using empty baseline")
            return empty_attendance_for_year(prefer_year, reason="portal_unavailable")
        return None
    parsed = parse_attendance_html(att.text, "attendance", prefer_year=prefer_year)
    if not parsed:
        if prefer_year:
            print(f"  No attendance card for {prefer_year} yet — using empty baseline")
            return empty_attendance_for_year(prefer_year, reason="year_not_in_history")
        print("  Attendance page loaded but no counts parsed")
        return {
            "absences": None,
            "tardies": None,
            "parse_failed": True,
            "year": prefer_year,
            "source": "Attendance.aspx",
        }
    return parsed


def refresh_attendance_only():
    """Login and update attendance on existing grades_data (works in summer)."""
    require_scrape_config()
    if not OUTPUT_FILE.exists():
        raise ScrapeError(f"{OUTPUT_FILE} not found — run a full scrape first")
    try:
        data = json.loads(OUTPUT_FILE.read_text())
    except json.JSONDecodeError as e:
        raise ScrapeError(f"Could not parse {OUTPUT_FILE}: {e}")

    cal = load_school_calendar(refresh=True)
    prefer_year = target_attendance_year_label(calendar=cal)
    print(f"Refreshing attendance only (target year {prefer_year})...")

    session = login()
    students = data.get("students") or []
    by_sn = {str(s.get("sn")): s for s in students}

    for i, student in enumerate(STUDENTS, start=1):
        sn = str(student["sn"])
        label = student_log_label(i)
        print(f"  {label}...")
        try:
            switch_student(session, student["school_code"], student["sn"])
            att = fetch_attendance(session, prefer_year=prefer_year)
        except Exception as e:
            print(f"    WARNING: attendance failed for {label} ({e})")
            continue
        if att:
            print(f"    attendance parsed (year={att.get('year')})")
            if sn in by_sn:
                by_sn[sn]["attendance"] = att
            else:
                students.append({
                    "sn": student["sn"],
                    "name": student.get("name", f"Student {i}"),
                    "school_code": student["school_code"],
                    "classes": [],
                    "assignments_by_class": [],
                    "attendance": att,
                })
                by_sn[sn] = students[-1]
        else:
            print("    WARNING: no attendance parsed")

    for row in students:
        try:
            attach_student_view(row)
        except Exception as e:
            print(f"    WARNING: view rebuild skipped ({e})")

    data["students"] = students
    data["last_updated"] = datetime.now(timezone.utc).isoformat()
    paused = is_calendar_summer_break(calendar=cal)
    data["summer_break"] = paused
    data["school_session"] = school_session_payload(
        calendar=cal,
        paused=paused,
        reason="TUSD school calendar" if paused else "in session",
        extra={"attendance_year": prefer_year},
    )
    persist_grades(data)
    print(f"\nAttendance written to {OUTPUT_FILE}")


def probe_attendance():
    """Login and dump Attendance-related page structure for each student (debug)."""
    require_scrape_config()
    session = login()
    paths = [
        "/student/Attendance.aspx",
        "/student/AttendanceHistory.aspx",
        "/student/StudentAttendanceHistory.aspx",
        "/student/AttendanceSummary.aspx",
    ]
    for i, student in enumerate(STUDENTS, start=1):
        print(f"\n=== PROBE attendance: {student_log_label(i)} ===")
        switch_student(session, student["school_code"], student["sn"])
        for path in paths:
            resp = session.get(f"{BASE_URL}{path}", allow_redirects=True, timeout=60)
            safe_url = redact_probe_text(resp.url, student)
            print(f"\n-- {path} status={resp.status_code} final={safe_url} len={len(resp.text)}")
            if "LoginParent" in resp.url or "NotFound" in resp.url or "Error" in resp.url:
                print("  skip (login/error)")
                continue
            html = resp.text
            soup = BeautifulSoup(html, "html.parser")
            text = soup.get_text("\n", strip=True)
            # Prefer content after main "Attendance" heading if present
            idx = text.lower().rfind("would you like to take a tour")
            body = text[idx + 40 :] if idx >= 0 else text
            # Also try to find summary blocks
            print("--- body sample ---")
            print(redact_probe_text(body[:400], student))
            # Links containing attendance
            for a in soup.find_all("a", href=True):
                label = a.get_text(" ", strip=True)
                href = a["href"]
                if re.search(r"attend", href + " " + label, re.I) and label:
                    print(
                        f"  link: {redact_probe_text(label[:60], student)!r} -> "
                        f"{redact_probe_text(href[:90], student)}"
                    )
            # Title attributes / legends often hold totals
            for el in soup.find_all(attrs={"title": True})[:30]:
                t = el.get("title") or ""
                if re.search(r"absent|tardy|excused|total", t, re.I):
                    print(f"  title: {redact_probe_text(t[:120], student)!r}")
            # Any element with id/class containing attend
            for el in soup.find_all(True):
                cid = " ".join(filter(None, [el.get("id"), " ".join(el.get("class") or [])]))
                if re.search(r"attend|absent|tardy", cid, re.I):
                    snippet = el.get_text(" ", strip=True)[:100]
                    if snippet:
                        print(f"  node {cid[:60]!r}: {redact_probe_text(snippet, student)!r}")
            parsed = parse_attendance_html(html)
            print("--- parsed (redacted keys only) ---")
            parsed_summary = {
                k: ("present" if v is not None else None)
                for k, v in (parsed or {}).items()
            } if isinstance(parsed, dict) else None
            print(json.dumps(parsed_summary, indent=2))
            # Save a redacted length marker for calendar codes
            codes = re.findall(r'\bclass="[^"]*absent[^"]*"', html, re.I)
            print(f"  class*=absent attrs: {len(codes)}")
            codes2 = re.findall(r"title=\"[^\"]{0,80}\"", html)
            interesting = [
                redact_probe_text(c, student)
                for c in codes2
                if re.search(r"absent|tardy|code", c, re.I)
            ]
            print(f"  interesting titles: {interesting[:15]}")


def fetch_gradebook_summary(session):
    """Fetch GradebookSummary page; return list of (label_hint, series) pairs.

    Soft-fails to [] if the page structure changes — daily snapshots still work.
    """
    resp = session.get(f"{BASE_URL}/student/GradebookSummary.aspx")
    if resp.status_code != 200:
        return []

    # Course names often appear near chart setup: createScatterChart('ID', 'Name', 'S')
    chart_names = re.findall(
        r"createScatterChart\(\s*'[^']+'\s*,\s*'([^']+)'\s*,",
        resp.text,
    )

    series_list = []
    for match in re.finditer(
        r'var\s+\w+\s*=\s*(\[\s*\{\s*"overallDate"[\s\S]*?\]);', resp.text
    ):
        try:
            data = json.loads(match.group(1))
            if isinstance(data, list) and data:
                series_list.append(data)
        except json.JSONDecodeError:
            pass

    labeled = []
    for i, series in enumerate(series_list):
        hint = chart_names[i] if i < len(chart_names) else ""
        labeled.append((hint, series))
    return labeled


def normalize_aeries_series(raw_series):
    """Turn Aeries overallDate points into [{date, pct}, ...]."""
    points = []
    for pt in raw_series or []:
        if not isinstance(pt, dict):
            continue
        date_raw = pt.get("overallDate") or pt.get("date") or pt.get("Date")
        pct_raw = (
            pt.get("overallScore")
            or pt.get("overallPercent")
            or pt.get("score")
            or pt.get("percent")
            or pt.get("Percent")
            or pt.get("y")
        )
        if date_raw is None or pct_raw is None:
            continue
        pct = safe_float(pct_raw)
        if pct is None:
            continue
        # Normalize date to YYYY-MM-DD when possible
        date_str = str(date_raw).strip()
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
            try:
                date_str = datetime.strptime(date_str[:10], fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue
        points.append({"date": date_str, "pct": round(pct, 1)})
    points.sort(key=lambda p: p["date"])
    return points


def match_aeries_series_to_classes(classes, labeled_series):
    """Map course_name -> slim pct series from GradebookSummary when possible."""
    by_class = {}
    if not labeled_series:
        return by_class

    graded = [c for c in classes if c.get("percent")]
    used = set()

    for course in graded:
        name = course.get("course_name", "")
        name_norm = re.sub(r"[^a-z0-9]", "", name.lower())
        best_i = None
        best_len = 0
        for i, (hint, series) in enumerate(labeled_series):
            if i in used:
                continue
            hint_norm = re.sub(r"[^a-z0-9]", "", (hint or "").lower())
            if not hint_norm or not name_norm:
                continue
            if name_norm in hint_norm or hint_norm in name_norm:
                if len(hint_norm) > best_len:
                    best_i = i
                    best_len = len(hint_norm)
        if best_i is not None:
            used.add(best_i)
            points = normalize_aeries_series(labeled_series[best_i][1])
            if points:
                by_class[name] = points

    # Fallback: assign remaining series in order to unmatched graded classes
    remaining = [i for i in range(len(labeled_series)) if i not in used]
    unmatched = [c for c in graded if c.get("course_name") not in by_class]
    for course, i in zip(unmatched, remaining):
        points = normalize_aeries_series(labeled_series[i][1])
        if points:
            by_class[course.get("course_name", "")] = points

    return by_class


_GRADEBOOK_TERM_PATTERN = re.compile(
    r"(1st\s+Semester|2nd\s+Semester|First\s+Semester|Second\s+Semester|"
    r"Semester\s+[12]|Trimester\s+[123]|"
    r"1st\s+Quarter|2nd\s+Quarter|3rd\s+Quarter|4th\s+Quarter|"
    r"First\s+Quarter|Second\s+Quarter|Third\s+Quarter|Fourth\s+Quarter|"
    r"Fall|Spring|Summer|Winter|Year|Q[1-4]|S[12])\b",
    re.I,
)

_GRADEBOOK_TERM_ALIASES = {
    "first semester": "1st semester",
    "second semester": "2nd semester",
    "semester 1": "1st semester",
    "semester 2": "2nd semester",
    "s1": "1st semester",
    "s2": "2nd semester",
    "first quarter": "q1",
    "1st quarter": "q1",
    "second quarter": "q2",
    "2nd quarter": "q2",
    "third quarter": "q3",
    "3rd quarter": "q3",
    "fourth quarter": "q4",
    "4th quarter": "q4",
    "trimester 1": "t1",
    "trimester 2": "t2",
    "trimester 3": "t3",
}


def normalize_gradebook_term(term):
    t = re.sub(r"\s+", " ", (term or "").strip().lower())
    return _GRADEBOOK_TERM_ALIASES.get(t, t)


def _md_tuple(token, default):
    raw = token or default
    try:
        month, day = str(raw).split("-")
        return int(month), int(day)
    except (ValueError, AttributeError):
        month, day = default.split("-")
        return int(month), int(day)


def preferred_gradebook_terms(today=None, calendar=None):
    """Ordered term keys for the current TUSD 6-12 season (Fall first half, Spring second)."""
    today = today or pacific_today()
    if isinstance(today, datetime):
        today = today.date()
    if calendar is None:
        try:
            calendar = load_school_calendar(refresh=False)
        except Exception:
            calendar = {}
    cut = {**_DEFAULT_TERM_CUTOVERS, **((calendar or {}).get("term_cutovers") or {})}
    q1_m, q1_d = _md_tuple(cut.get("q1_last_md"), "10-12")
    fall_m, fall_d = _md_tuple(cut.get("fall_last_md"), "01-04")
    q3_m, q3_d = _md_tuple(cut.get("q3_last_md"), "03-15")
    month, day = today.month, today.day
    if month >= 7:
        terms = ["fall", "1st semester", "year"]
        if month < q1_m or (month == q1_m and day <= q1_d):
            terms.extend(["q1", "t1"])
        else:
            terms.append("q2")
        return terms
    if month < fall_m or (month == fall_m and day <= fall_d):
        return ["fall", "1st semester", "q2", "year"]
    terms = ["spring", "2nd semester", "year"]
    if month < q3_m or (month == q3_m and day <= q3_d):
        terms.extend(["q3", "t2"])
    else:
        terms.extend(["q4", "t3"])
    return terms


def parse_gradebook_option_label(label):
    """Parse '2- PE 8- Spring  1/6/2026...' / '5- Alg- Fall' dropdown labels."""
    raw = (label or "").strip()
    text = re.sub(r"[<>]+", " ", raw)
    text = re.sub(r"\s+", " ", text).strip()
    period = extract_period_from_label(text) or extract_period_from_label(raw)

    dates = []
    for m in re.finditer(r"(\d{1,2}/\d{1,2}/\d{2,4})", text):
        token = m.group(1)
        parsed_date = None
        for fmt in ("%m/%d/%Y", "%m/%d/%y"):
            try:
                parsed_date = datetime.strptime(token, fmt).date()
                break
            except ValueError:
                continue
        if parsed_date:
            dates.append(parsed_date)

    term_m = _GRADEBOOK_TERM_PATTERN.search(text)
    term = term_m.group(1) if term_m else None
    name = text
    if term:
        name_m = re.match(
            rf"\d+\s*-\s*(.+?)\s*-\s*{re.escape(term)}\b",
            text,
            re.I,
        )
        if name_m:
            name = name_m.group(1).strip()
        else:
            name = _GRADEBOOK_TERM_PATTERN.split(text, maxsplit=1)[0]
            name = re.sub(r"^\d+\s*-\s*", "", name).strip(" -")

    return {
        "label": raw,
        "name": name or raw,
        "period": period,
        "term": term,
        "term_key": normalize_gradebook_term(term) if term else None,
        "start_date": dates[0] if dates else None,
        "end_date": dates[1] if len(dates) > 1 else None,
    }


def extract_class_name(label):
    """Extract clean class name from a GradebookDetails dropdown label."""
    parsed = parse_gradebook_option_label(label)
    return parsed.get("name") or label


def _assignment_group_entry(class_label, assignments, totals=None):
    parsed = parse_gradebook_option_label(class_label)
    entry = {
        "class_name": parsed.get("name") or extract_class_name(class_label),
        "period": parsed.get("period"),
        "term": parsed.get("term_key"),
        "assignments": assignments,
    }
    if totals:
        entry["totals"] = totals
    return entry


def option_in_school_session(parsed, session_year):
    """True/False if the option's start date is in session; None if unknown."""
    start = parsed.get("start_date") if parsed else None
    if not start or not session_year:
        return None
    first = _parse_iso_date_str(session_year.get("first_day"))
    last = _parse_iso_date_str(session_year.get("last_day"))
    if not first or not last:
        return None
    return first <= start <= last


def select_current_gradebook_options(option_tags, today=None, calendar=None):
    """Pick current-term GradebookDetails options (Fall in Aug–Dec, Spring in Jan–Jun).

    Last year's Spring entries stay in the Aeries dropdown after year start; do not
    scrape them into the new term. Year-long courses are included alongside the
    current season term.
    """
    today = today or pacific_today()
    calendar = calendar or load_school_calendar(refresh=False)
    session = school_session_window(today=today, calendar=calendar)
    preferred = preferred_gradebook_terms(today=today, calendar=calendar)

    parsed_opts = []
    selected_value = None
    for opt in option_tags:
        value = opt.get("value")
        label = opt.get_text(" ", strip=True)
        if value is None or not str(label).strip():
            continue
        parsed = parse_gradebook_option_label(label)
        parsed["value"] = value
        parsed["selected"] = opt.has_attr("selected")
        if parsed["selected"]:
            selected_value = value
        parsed_opts.append(parsed)

    empty_meta = {
        "reason": "no_options",
        "terms": [],
        "selected_value": selected_value,
        "preload_ok": False,
        "option_count": len(parsed_opts),
        "chosen_count": 0,
    }
    if not parsed_opts:
        return [], empty_meta

    in_session = []
    undated = []
    for parsed in parsed_opts:
        flag = option_in_school_session(parsed, session)
        if flag is False:
            continue
        if flag is True:
            in_session.append(parsed)
        else:
            undated.append(parsed)

    pool = in_session or undated
    if not pool:
        terms = []
        seen = set()
        for parsed in parsed_opts:
            key = parsed.get("term_key")
            if key and key not in seen:
                seen.add(key)
                terms.append(key)
        empty_meta.update({"reason": "no_current_term", "terms": terms})
        return [], empty_meta

    terms_found = []
    seen_terms = set()
    for parsed in pool:
        key = parsed.get("term_key")
        if key and key not in seen_terms:
            seen_terms.add(key)
            terms_found.append(key)

    chosen_term = next((term for term in preferred if term in seen_terms), None)
    if chosen_term:
        keep = {chosen_term, "year"} if chosen_term != "year" else {"year"}
        ordered = [parsed for parsed in pool if parsed.get("term_key") in keep]
        reason = f"term:{chosen_term}+year" if "year" in seen_terms and chosen_term != "year" else f"term:{chosen_term}"
    else:
        ordered = [parsed for parsed in pool if parsed.get("selected")] or list(pool)
        reason = "selected" if len(ordered) == 1 and ordered[0].get("selected") else "all_current"

    pairs = [(parsed["value"], parsed["label"]) for parsed in ordered]
    preload_ok = bool(
        selected_value and pairs and pairs[0][0] == selected_value
    )
    return pairs, {
        "reason": reason,
        "terms": terms_found,
        "selected_value": selected_value,
        "preload_ok": preload_ok,
        "option_count": len(parsed_opts),
        "chosen_count": len(pairs),
    }


def totals_parse_warning(label, parsed, classes):
    """GitHub Actions warning when no class footer parsed, else None."""
    if classes <= 0 or parsed:
        return None
    return (
        f"::warning::GradebookDetails totals parsed for 0/{classes} class(es) for {label}; "
        "category weights are unknown. Run the scrape workflow with "
        "probe_gradebook_totals=true to see the footer structure."
    )


def _parse_totals_logged(soup, ordinal, count):
    """parse_gradebook_totals, printing why each footer candidate was rejected (structure only)."""
    diagnostics = []
    totals = parse_gradebook_totals(soup, diagnostics)
    if not totals:
        for d in diagnostics:
            where = f" {d['container']}" if d.get("container") else ""
            print(f"  Totals footer class {ordinal}/{count}: rejected{where}: {d['reason']}")
    return totals


def fetch_all_assignments(session, summary_listed_classes=False, header_pages=None):
    """Fetch assignments for current-term classes via GradebookDetails postback."""
    entries = []
    for page in iter_gradebook_class_pages(
        session,
        summary_listed_classes=summary_listed_classes,
        header_pages=header_pages,
    ):
        soup = page["soup"]
        entries.append(_assignment_group_entry(
            page["label"],
            parse_assignment_rows(soup),
            _parse_totals_logged(soup, page["ordinal"], page["count"]),
        ))
    for entry in entries:
        finalize_gradebook_group(entry)
    return entries


def _post_gradebook_class(session, form_data):
    return session.post(
        f"{BASE_URL}/student/GradebookDetails.aspx",
        data=form_data,
        headers={
            "X-MicrosoftAjax": "Delta=true",
            "X-Requested-With": "XMLHttpRequest",
        },
    )


def _gradebook_postback_ok(resp):
    return resp.status_code == 200 and len(resp.text or "") > 500


def iter_gradebook_class_pages(session, summary_listed_classes=False, header_pages=None):
    """Yield one GradebookDetails page per current-term class.

    Each item: label, ordinal, count, soup, raw text, and is_async (an UpdatePanel delta).
    The opening document, which still has the page header, is appended to header_pages.
    """
    resp = session.get(f"{BASE_URL}/student/GradebookDetails.aspx")
    if header_pages is not None:
        header_pages.append(resp.text or "")
    final_url = resp.url or ""
    if "LoginParent" in final_url:
        raise ScrapeError("GradebookDetails returned the login page")
    if resp.status_code != 200:
        print(f"  GradebookDetails status {resp.status_code}")
        raise ScrapeError(f"GradebookDetails failed (status {resp.status_code})")

    soup = BeautifulSoup(resp.text, "html.parser")

    # Get form state
    all_inputs = {}
    for inp in soup.find_all("input", {"type": "hidden"}):
        name = inp.get("name", "")
        if name:
            all_inputs[name] = inp.get("value", "")

    class_select = soup.find("select", {"id": re.compile("dlGN")})
    if not class_select:
        print("  GradebookDetails: no class dropdown (dlGN)")
        if summary_listed_classes:
            raise ScrapeError("GradebookDetails has no class dropdown")
        return

    chosen, meta = select_current_gradebook_options(class_select.find_all("option"))
    print(
        f"  Gradebook dropdown: {meta.get('option_count', 0)} option(s), "
        f"terms={meta.get('terms')}, using {meta.get('reason')} "
        f"({meta.get('chosen_count', 0)} class(es))"
    )
    if not chosen:
        return

    count = len(chosen)
    dropped = []
    start_index = 0
    if meta.get("preload_ok"):
        yield {
            "label": chosen[0][1], "ordinal": 1, "count": count,
            "soup": soup, "text": resp.text, "is_async": False,
        }
        start_index = 1

    for ordinal, (class_value, class_label) in enumerate(chosen[start_index:], start=start_index + 1):

        form_data = dict(all_inputs)
        form_data["__EVENTTARGET"] = "ctl00$MainContent$subGBS$dlGN"
        form_data["__EVENTARGUMENT"] = ""
        form_data["ctl00$MainContent$subGBS$dlGN"] = class_value
        form_data["ctl00$TheMasterScriptManager"] = (
            "ctl00$MainContent$subGBS$upEverything|ctl00$MainContent$subGBS$dlGN"
        )
        form_data["__ASYNCPOST"] = "true"

        resp2 = _post_gradebook_class(session, form_data)
        if not _gradebook_postback_ok(resp2):
            print(f"::warning::GradebookDetails postback failed for class {ordinal}/{count}")
            resp2 = _post_gradebook_class(session, form_data)

        if _gradebook_postback_ok(resp2):
            yield {
                "label": class_label, "ordinal": ordinal, "count": count,
                "soup": BeautifulSoup(resp2.text, "html.parser"),
                "text": resp2.text, "is_async": True,
            }

            vs_match = re.search(r"__VIEWSTATE\|([^|]+)\|", resp2.text)
            if vs_match:
                all_inputs["__VIEWSTATE"] = vs_match.group(1)
            vsg_match = re.search(r"__VIEWSTATEGENERATOR\|([^|]+)\|", resp2.text)
            if vsg_match:
                all_inputs["__VIEWSTATEGENERATOR"] = vsg_match.group(1)
        else:
            dropped.append(ordinal)

    if dropped:
        print(f"::warning::partial gradebook scrape: {len(dropped)} class page(s) dropped")
        raise ScrapeError("partial gradebook scrape")


def parse_assignment_rows(soup):
    """Parse assignment-info rows from a BeautifulSoup object.

    Column layout (17 cells per row):
    [0]  # (with "Date Assigned: MM/DD/YYYY" embedded)
    [1]  Description
    [2]  Category
    [3]  Score fraction display (e.g. "5 / 5") or status code (NA / TX)
    [4]  Score earned
    [5]  "/" separator
    [6]  Score possible
    [7]  # Correct fraction display
    [8]  # Correct earned
    [9]  "/" separator
    [10] # Correct possible
    [11] Percentage (e.g. "100.00%")
    [12] Comment
    [13] Date Completed (MM/DD/YYYY)
    [14] Due Date (MM/DD/YYYY)
    [15] Grading Complete ("Yes" or "")
    [16] Documents

    Keep the raw Score cell text. Never coerce NA/TX to blank via safe_float.
    """
    rows = soup.find_all("tr", class_="assignment-info")
    assignments = []

    for row in rows:
        cells = row.find_all("td")
        if len(cells) < 15:
            continue

        # Assignment number and date assigned
        cell0_text = cells[0].get_text(separator=" ", strip=True)
        num_match = re.match(r"(\d+)", cell0_text)
        assign_num = num_match.group(1) if num_match else ""
        date_assigned_match = re.search(r"Date Assigned:\s*([\d/]+)", cell0_text)
        date_assigned = date_assigned_match.group(1) if date_assigned_match else ""

        # Score — raw text first so NA/TX stay visible
        score_display = cells[3].get_text(separator=" ", strip=True) if len(cells) > 3 else ""
        earned_raw = cells[4].get_text(strip=True) if len(cells) > 4 else ""
        possible_raw = cells[6].get_text(strip=True) if len(cells) > 6 else ""
        # Score cell only. Do not fall back to Max alone (pending rows would look scored).
        if score_display:
            score_raw = score_display
        elif earned_raw:
            score_raw = f"{earned_raw} / {possible_raw}".strip(" /") if possible_raw else earned_raw
        else:
            score_raw = ""
        points_earned = safe_float(earned_raw)
        points_possible = safe_float(possible_raw)

        # # Correct
        correct_display = cells[7].get_text(separator=" ", strip=True) if len(cells) > 7 else ""
        correct_earned_raw = cells[8].get_text(strip=True) if len(cells) > 8 else ""
        correct_possible_raw = cells[10].get_text(strip=True) if len(cells) > 10 else ""
        correct_raw = correct_display or ""
        correct_earned = safe_float(correct_earned_raw)
        correct_possible = safe_float(correct_possible_raw)

        # Percentage
        pct_text = cells[11].get_text(strip=True) if len(cells) > 11 else ""
        pct_match = re.search(r"([\d.]+)%", pct_text)
        percentage = float(pct_match.group(1)) if pct_match else None

        comment = cells[12].get_text(separator=" ", strip=True) if len(cells) > 12 else ""
        date_completed = cells[13].get_text(strip=True) if len(cells) > 13 else ""
        due_date = cells[14].get_text(strip=True) if len(cells) > 14 else ""
        grading_complete = (
            cells[15].get_text(strip=True) == "Yes" if len(cells) > 15 else False
        )
        documents = cells[16].get_text(separator=" ", strip=True) if len(cells) > 16 else ""

        extra_credit = (
            points_possible == 0
            and points_earned is not None
        )
        aeries_missing = bool(
            _MISSING_MARK_RE.search(score_display or "")
            or _has_missing_assignment_class(row)
            or any(_has_missing_assignment_class(el) for el in row.find_all(True))
        )

        assignment = {
            "number": assign_num,
            "description": cells[1].get_text(strip=True),
            "category": cells[2].get_text(strip=True),
            "score_raw": score_raw,
            "points_earned": points_earned,
            "points_possible": points_possible,
            "percentage": percentage,
            "correct_raw": correct_raw,
            "correct_earned": correct_earned,
            "correct_possible": correct_possible,
            "comment": comment,
            "documents": documents,
            "date_assigned": date_assigned,
            "date_completed": date_completed,
            "due_date": due_date,
            "grading_complete": grading_complete,
            "extra_credit": extra_credit,
            "aeries_missing": aeries_missing,
        }
        assignments.append(assignment)

    return assignments


SCORE_STATUS_CODES = ("NA", "TX", "EX", "NT")
_SCORE_STATUS_RE = re.compile(
    r"\b(" + "|".join(SCORE_STATUS_CODES) + r")\b",
    re.IGNORECASE,
)
# Aeries may render a per-assignment missing marker in the Score cell ("MI" / "Missing").
_MISSING_MARK_RE = re.compile(r"\b(MI|Missing)\b", re.IGNORECASE)


def _has_missing_assignment_class(el):
    return "MissingAssignment" in (el.get("class") or [])


# Past-due, unscored, not flagged missing for this long is worth a question to the teacher.
STALE_AWAITING_DAYS = 10
_TOTAL_ROW_RE = re.compile(r"^(total|overall|grand total)\b", re.IGNORECASE)
_MIN_MAX_NOTE_RE = re.compile(
    r"min(?:imum)?(?:\s+assignment)?(?:\s+(?:value|score|pct|percent(?:age)?))?"
    r"(?:\s+(?:of|is|:))?\s*(\d+(?:\.\d+)?)\s*%"
    r".{0,120}"
    r"max(?:imum)?(?:\s+assignment)?(?:\s+(?:value|score|pct|percent(?:age)?))?"
    r"(?:\s+(?:of|is|:))?\s*(\d+(?:\.\d+)?)\s*%",
    re.IGNORECASE | re.DOTALL,
)
_MAX_MIN_NOTE_RE = re.compile(
    r"max(?:imum)?(?:\s+assignment)?(?:\s+(?:value|score|pct|percent(?:age)?))?"
    r"(?:\s+(?:of|is|:))?\s*(\d+(?:\.\d+)?)\s*%"
    r".{0,120}"
    r"min(?:imum)?(?:\s+assignment)?(?:\s+(?:value|score|pct|percent(?:age)?))?"
    r"(?:\s+(?:of|is|:))?\s*(\d+(?:\.\d+)?)\s*%",
    re.IGNORECASE | re.DOTALL,
)


def safe_float(val):
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def score_status_code(*texts):
    """Return NA/TX/EX/NT if present in any Score-cell text; do not invent blanks."""
    for text in texts:
        if not text:
            continue
        match = _SCORE_STATUS_RE.search(str(text))
        if match:
            return match.group(1).upper()
    return None


def assignment_has_score_mark(assignment):
    """True when Aeries recorded a numeric score or a visible status code (NA/TX)."""
    if not assignment:
        return False
    if assignment.get("points_earned") is not None:
        return True
    return bool(score_status_code(assignment.get("score_raw")))


def _cell_text(cell):
    return cell.get_text(separator=" ", strip=True) if cell is not None else ""


def _norm_header(text):
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def _parse_pct_value(text):
    if text is None:
        return None
    match = re.search(r"(-?[\d.]+)\s*%", str(text))
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    return safe_float(str(text).strip().rstrip("%"))


def _weight_in_header(text):
    match = re.search(r"\((\s*-?[\d.]+)\s*%\s*\)", text or "")
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


_ASSIGNMENT_LIST_RE = re.compile(r"description|due date|grading complete|date assigned")
_WEIGHT_HEADER_RE = re.compile(r"(?:perc(?:ent(?:age)?)?|pct|%)\s*(?:of\s*)?(?:the\s*)?grade|^weight")
_FOOTER_HINT_RE = re.compile(
    r"category|(?:perc(?:ent)?|pct|%)\s*(?:of\s*)?grade|summative|formative|weight", re.IGNORECASE
)
_GRID_IDENT_RE = re.compile(r"grid|table|totals?", re.IGNORECASE)
_GRID_ROW_CLASS_RE = re.compile(r"^row$|[-_]row$|[a-z]Row$|^row[-_]", re.IGNORECASE)
_CATEGORY_HEADER_FALLBACK = ("", "name", "type", "assignment type")
REASON_ASSIGNMENT_LIST = "headers look like the assignment list"
REASON_NO_HEADER = "no header row"


def _element_ident(el):
    parts = [el.name or "?"]
    if el.get("id"):
        parts.append("#" + str(el.get("id")))
    classes = el.get("class") or []
    if classes:
        parts.append("." + ".".join(classes))
    return "".join(parts)


def _is_grid_row(el):
    if (el.get("role") or "").lower() == "row":
        return True
    return any(_GRID_ROW_CLASS_RE.search(c) for c in el.get("class") or [])


def _is_grid_div(el):
    """A div laid out as a table: role=grid/table, or a grid/table/totals id or class with rows."""
    if getattr(el, "name", None) != "div":
        return False
    role = (el.get("role") or "").lower()
    ident = f"{el.get('id') or ''} {' '.join(el.get('class') or [])}"
    if role not in ("grid", "table", "treegrid") and not _GRID_IDENT_RE.search(ident):
        return False
    return any(_is_grid_row(r) for r in el.find_all(True))


def _totals_candidates(soup):
    return soup.find_all(lambda el: el.name == "table" or _is_grid_div(el))


def _colspan(cell):
    try:
        return max(1, min(int(cell.get("colspan") or 1), 20))
    except (TypeError, ValueError):
        return 1


def _container_rows(container):
    """Rows of a <table> (not its nested tables) or a grid div, as lists of (text, colspan)."""
    if container.name == "table":
        rows = [tr for tr in container.find_all("tr") if tr.find_parent("table") is container]
        return [
            [(_cell_text(c), _colspan(c)) for c in tr.find_all(["th", "td"], recursive=False)]
            for tr in rows
        ]
    rows = [r for r in container.find_all(True) if _is_grid_row(r)]
    leaves = [r for r in rows if not any(_is_grid_row(d) for d in r.find_all(True))]
    return [[(_cell_text(c), 1) for c in r.find_all(True, recursive=False)] for r in leaves]


def _expand_cells(cells):
    out = []
    for text, span in cells:
        out.append(text)
        out.extend([""] * (span - 1))
    return out


def _merge_header_rows(parent, child):
    """Two-row header: a spanning 'Summative (100%)' over 'Pts | Max | Perc' reads as one row."""
    child_texts = [text for text, _ in child]
    merged = []
    for text, span in parent:
        if span > 1:
            for _ in range(span):
                sub = child_texts.pop(0) if child_texts else ""
                merged.append(f"{text} {sub}".strip())
        else:
            merged.append(text)
    return merged


def _classify_totals_headers_reason(headers):
    """Return (layout, column index map, reject reason). Layout is None when rejected."""
    norms = [_norm_header(h) for h in headers]
    if not any(norms):
        return None, {}, REASON_NO_HEADER
    if _ASSIGNMENT_LIST_RE.search(" | ".join(norms)):
        return None, {}, REASON_ASSIGNMENT_LIST

    def has(h, *words):
        return any(w in h for w in words)

    idx = {}
    for i, h in enumerate(norms):
        key = None
        if "category" in h:
            key = "category"
        elif _WEIGHT_HEADER_RE.search(h):
            key = "weight"
        elif "summative" in h or "formative" in h:
            side = "summative" if "summative" in h else "formative"
            if has(h, "pts", "points"):
                key = f"{side}_pts"
            elif has(h, "max", "possible"):
                key = f"{side}_max"
            elif has(h, "perc", "percent", "pct", "%"):
                key = f"{side}_perc"
        elif "overall" in h and has(h, "perc", "percent", "pct", "%"):
            key = "overall_perc"
        elif h in ("points", "pts") or h.endswith("pts"):
            key = "points"
        elif h in ("max", "max pts", "points possible", "possible"):
            key = "max"
        elif h in ("perc", "percent", "%", "percentage", "pct") or (
            has(h, "perc", "percent") and "grade" not in h and "overall" not in h
        ):
            key = "perc"
        elif h in ("mark", "letter"):
            key = "mark"
        if key and key not in idx:
            idx[key] = i

    if "summative_perc" in idx and "formative_perc" in idx:
        layout = "summative_formative"
    elif "weight" in idx:
        layout = "percent_of_grade"
    elif ("summative_perc" in idx) != ("formative_perc" in idx):
        return None, {}, "only one of Summative/Formative Perc columns"
    else:
        return None, {}, "no Perc of Grade or Summative/Formative Perc column"
    if "category" not in idx and norms[0] in _CATEGORY_HEADER_FALLBACK:
        idx["category"] = 0
    if "category" not in idx:
        return None, {}, "no Category column"
    return layout, idx, None


def _classify_totals_headers(headers):
    """Return layout name and column index map, or (None, {})."""
    layout, idx, _ = _classify_totals_headers_reason(headers)
    return layout, idx


def _find_totals_header(rows):
    """First header-like row: (row index, headers, layout, idx, reason). Index is None when rejected.

    Header rows may be th or td, in thead or tbody, and may not be the first row.
    """
    hint_reason = None
    first_reason = None
    for i, cells in enumerate(rows):
        if len(cells) < 2:
            continue
        if any(span > 1 for _, span in cells) and i + 1 < len(rows):
            merged = _merge_header_rows(cells, rows[i + 1])
            m_layout, m_idx, _ = _classify_totals_headers_reason(merged)
            if m_layout:
                return i + 1, merged, m_layout, m_idx, None
        headers = _expand_cells(cells)
        layout, idx, reason = _classify_totals_headers_reason(headers)
        if layout:
            return i, headers, layout, idx, None
        if first_reason is None:
            first_reason = reason
        if hint_reason is None and _FOOTER_HINT_RE.search(" ".join(t for t in headers if len(t) < 60)):
            hint_reason = reason
    return None, [], None, {}, hint_reason or first_reason or REASON_NO_HEADER


def _header_cells(table):
    if table is None:
        return []
    rows = _container_rows(table)
    i, headers, _, _, _ = _find_totals_header(rows)
    if i is not None:
        return headers
    return _expand_cells(rows[0]) if rows else []


def _looks_like_footer(container, rows):
    if re.search(r"total|categor|weight", _element_ident(container), re.IGNORECASE):
        return True
    for cells in rows[:6]:
        if any(len(t) < 60 and _FOOTER_HINT_RE.search(t) for t, _ in cells):
            return True
    return False


def parse_min_max_assignment_scale(soup):
    """Store min/max assignment scale only when a footer note says it is in effect."""
    if soup is None:
        return None, None
    text = soup.get_text(" ", strip=True) if hasattr(soup, "get_text") else str(soup)
    if not re.search(r"in effect|assignment (?:value|score|scale)|scale min", text, re.I):
        # Require wording that the scale is actually on, not a random 50%/100% elsewhere
        if not re.search(r"min(?:imum)?(?:\s+assignment).{0,40}\d+\s*%", text, re.I):
            return None, None
    match = _MIN_MAX_NOTE_RE.search(text)
    if match:
        return safe_float(match.group(1)), safe_float(match.group(2))
    match = _MAX_MIN_NOTE_RE.search(text)
    if match:
        return safe_float(match.group(2)), safe_float(match.group(1))
    return None, None


def _select_totals_footer(soup, diagnostics=None):
    """Best footer container as (container, headers, layout, idx, body rows), or None.

    Rejected footer candidates land in diagnostics as {"container", "reason"}.
    The assignment list is not a footer candidate and is never reported.
    """
    ranked = []
    candidates = _totals_candidates(soup)
    for container in candidates:
        rows = _container_rows(container)
        header_i, headers, layout, idx, reason = _find_totals_header(rows)
        body = []
        if layout:
            for cells in rows[header_i + 1:]:
                texts = _expand_cells(cells)
                if not texts or _classify_totals_headers_reason(texts)[0]:
                    continue
                body.append(texts)
            ci = idx["category"]
            if not any(ci < len(t) and t[ci].strip() for t in body):
                layout, reason = None, "no category rows under the header"
        if not layout:
            if diagnostics is not None and reason != REASON_ASSIGNMENT_LIST and _looks_like_footer(container, rows):
                diagnostics.append({"container": _element_ident(container), "reason": reason})
            continue
        score = 2 if re.search(r"total", _element_ident(container), re.IGNORECASE) else 1
        ranked.append((score, container, headers, layout, idx, body))
    if not ranked:
        if diagnostics is not None and not diagnostics:
            tables = sum(1 for c in candidates if c.name == "table")
            diagnostics.append({
                "container": "",
                "reason": f"no footer candidate among {tables} table(s) and {len(candidates) - tables} grid div(s)",
            })
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked[0][1:]


def parse_gradebook_totals(soup, diagnostics=None):
    """Parse the GradebookDetails Totals footer. Soft-fail (None) if absent.

    Each category carries weight_basis: "category" when weight_pct is that category's own
    Perc of Grade, "bucket" when it is the Summative/Formative bucket weight. In the
    summative/formative layout one name can appear twice, once per kind.
    """
    if soup is None:
        return None
    try:
        picked = _select_totals_footer(soup, diagnostics)
        if not picked:
            return None
        _, headers, layout, idx, body_rows = picked
        min_pct, max_pct = parse_min_max_assignment_scale(soup)

        def col(texts, key):
            i = idx.get(key)
            if i is None or i >= len(texts):
                return ""
            return texts[i]

        categories = []
        overall_perc = None
        overall_mark = ""
        summative_weight = _weight_in_header(headers[idx["summative_perc"]]) if "summative_perc" in idx else None
        formative_weight = _weight_in_header(headers[idx["formative_perc"]]) if "formative_perc" in idx else None

        for texts in body_rows:
            name = col(texts, "category").strip()
            if not name:
                continue
            is_total = bool(_TOTAL_ROW_RE.match(name))

            if layout == "percent_of_grade":
                weight = _parse_pct_value(col(texts, "weight"))
                points = safe_float(col(texts, "points"))
                maximum = safe_float(col(texts, "max"))
                perc = _parse_pct_value(col(texts, "perc"))
                mark = col(texts, "mark")
                empty = (points in (0, None) and maximum in (0, None))
                if is_total:
                    overall_perc = perc if perc is not None else overall_perc
                    overall_mark = mark or overall_mark
                    continue
                categories.append({
                    "name": name,
                    "kind": None,
                    "weight_pct": weight,
                    "weight_basis": "category",
                    "points": points,
                    "max": maximum,
                    "perc": perc,
                    "mark": mark,
                    "empty": empty,
                })
            else:
                s_pts = safe_float(col(texts, "summative_pts"))
                s_max = safe_float(col(texts, "summative_max"))
                s_perc = _parse_pct_value(col(texts, "summative_perc"))
                f_pts = safe_float(col(texts, "formative_pts"))
                f_max = safe_float(col(texts, "formative_max"))
                f_perc = _parse_pct_value(col(texts, "formative_perc"))
                o_perc = _parse_pct_value(col(texts, "overall_perc"))
                mark = col(texts, "mark")
                if is_total:
                    # The Total row's type Perc is the bucket score, not the weight
                    overall_perc = o_perc if o_perc is not None else overall_perc
                    overall_mark = mark or overall_mark
                    continue
                s_empty = s_pts in (0, None) and s_max in (0, None)
                f_empty = f_pts in (0, None) and f_max in (0, None)
                sides = []
                if not s_empty or s_perc is not None:
                    sides.append(("summative", s_pts, s_max, s_perc, s_empty))
                if not f_empty or f_perc is not None:
                    sides.append(("formative", f_pts, f_max, f_perc, f_empty))
                if not sides:
                    # Nothing on either side yet: only the name can say which bucket it is
                    lname = name.lower()
                    kind = "summative" if "summative" in lname else "formative" if "formative" in lname else None
                    sides.append((kind, 0.0, 0.0, None, True))
                for kind, pts, mx, perc, empty in sides:
                    categories.append({
                        "name": name,
                        "kind": kind,
                        "weight_pct": (
                            summative_weight if kind == "summative"
                            else formative_weight if kind == "formative"
                            else None
                        ),
                        "weight_basis": "bucket",
                        "points": pts,
                        "max": mx,
                        "perc": perc,
                        "mark": mark,
                        "empty": empty,
                    })

        if layout == "summative_formative" and not categories:
            # No per-category rows landed: synthesize buckets from weights alone
            for kind, weight in (("summative", summative_weight), ("formative", formative_weight)):
                if weight is not None:
                    categories.append({
                        "name": kind.capitalize(),
                        "kind": kind,
                        "weight_pct": weight,
                        "weight_basis": "bucket",
                        "points": None,
                        "max": None,
                        "perc": None,
                        "mark": "",
                        "empty": True,
                    })

        totals = {
            "layout": layout,
            "categories": categories,
            "overall_perc": overall_perc,
            "overall_mark": overall_mark,
            "min_assignment_pct": min_pct,
            "max_assignment_pct": max_pct,
            "min_max_in_effect": min_pct is not None or max_pct is not None,
            "parse_ok": True,
        }
        if layout == "summative_formative":
            totals["summative_weight_pct"] = summative_weight
            totals["formative_weight_pct"] = formative_weight
        return totals
    except Exception as e:
        if diagnostics is not None:
            diagnostics.append({"container": "", "reason": f"parser error ({type(e).__name__})"})
        return None


def category_weight_map(totals):
    """Map normalized category name → weight_pct from the Totals footer."""
    weights = {}
    if not totals:
        return weights
    for cat in totals.get("categories") or []:
        name = (cat.get("name") or "").strip()
        if not name:
            continue
        weight = cat.get("weight_pct")
        if weight is None:
            continue
        # A name on both summative/formative sides keeps its larger weight, so it is
        # never called 0% when one side counts.
        for key in (_norm_course_name(name), name.lower()):
            if weights.get(key) is None or weight > weights[key]:
                weights[key] = weight
    if totals.get("layout") == "summative_formative":
        for kind in ("summative", "formative"):
            weight = totals.get(f"{kind}_weight_pct")
            if weight is not None:
                weights.setdefault(kind, weight)
    return weights


def lookup_category_weight(category, weights):
    """Same match order as the drawer tags (glance.footer_category_matches)."""
    if not category or not weights:
        return None
    hits = glance.footer_category_matches(
        category, [{"name": name, "weight_pct": w} for name, w in weights.items()]
    )
    found = [h["weight_pct"] for h in hits if h.get("weight_pct") is not None]
    return max(found) if found else None


def annotate_assignment_status(assignment, weights=None):
    """Set status / status_label from Score raw text + footer weights."""
    weights = weights or {}
    raw = (assignment.get("score_raw") or "").strip()
    code = score_status_code(raw)
    cat = (assignment.get("category") or "").strip()
    weight = lookup_category_weight(cat, weights)
    extra = bool(
        assignment.get("extra_credit")
        or (
            assignment.get("points_possible") == 0
            and assignment.get("points_earned") is not None
        )
    )
    assignment["extra_credit"] = extra

    if code:
        assignment["status"] = code.lower()
        assignment["status_label"] = code
        assignment["counts_toward_grade"] = False
        return assignment

    if assignment.get("points_earned") is None:
        if assignment.get("aeries_missing"):
            assignment["status"] = "missing"
            assignment["status_label"] = "marked missing in Aeries"
            assignment["counts_toward_grade"] = False
            return assignment
        # "Grading Completed" is a teacher bookkeeping flag; a blank is still unscored.
        if assignment_turned_in(assignment):
            assignment["status"] = "turned_in"
            assignment["status_label"] = "Turned in · waiting on a grade"
        else:
            assignment["status"] = "pending"
            assignment["status_label"] = "pending"
        assignment["counts_toward_grade"] = False
        return assignment

    if weight == 0:
        assignment["status"] = "zero_weight"
        assignment["status_label"] = "0% category (doesn't count)"
        assignment["counts_toward_grade"] = False
        return assignment

    if extra:
        assignment["status"] = "extra_credit"
        assignment["status_label"] = f"extra credit in {cat}" if cat else "extra credit"
        assignment["counts_toward_grade"] = True
        return assignment

    if cat:
        assignment["status"] = "counts"
        assignment["status_label"] = f"counts in {cat}"
    else:
        assignment["status"] = "counts"
        assignment["status_label"] = "counts"
    assignment["counts_toward_grade"] = True
    return assignment


def _clamp_pct(pct, min_pct, max_pct):
    if pct is None:
        return None
    if min_pct is not None:
        pct = max(pct, min_pct)
    if max_pct is not None:
        pct = min(pct, max_pct)
    return pct


def _category_perc_from_assignments(assignments, category_name, min_pct, max_pct):
    """Points-weighted category % from assignments; extra credit (max=0) adds to numerator."""
    earned = 0.0
    possible = 0.0
    extra = 0.0
    have = False
    want = _norm_course_name(category_name)
    for a in assignments or []:
        name = _norm_course_name(a.get("category"))
        if want and name and not (want in name or name in want):
            continue
        if score_status_code(a.get("score_raw")):
            continue
        pts = a.get("points_earned")
        mx = a.get("points_possible")
        if pts is None:
            continue
        have = True
        if mx == 0:
            extra += float(pts)
            continue
        if not mx:
            continue
        pct = a.get("percentage")
        if pct is None:
            pct = (float(pts) / float(mx)) * 100.0
        pct = _clamp_pct(pct, min_pct, max_pct)
        if pct is None:
            continue
        earned += (pct / 100.0) * float(mx)
        possible += float(mx)
    if not have or possible <= 0:
        return None
    return ((earned + extra) / possible) * 100.0


def rebuild_counted_percent(totals, assignments=None):
    """Rebuild class % from counted footer categories only. Empty 0/0 buckets drop out.

    Example: 70% Assessments 0/0 + 20% of 100 + 10% of 85 → 95%.
    Does not overwrite the official Aeries posted percent.
    """
    if not totals or not totals.get("categories"):
        return None
    min_pct = totals.get("min_assignment_pct")
    max_pct = totals.get("max_assignment_pct")
    layout = totals.get("layout")

    if layout == "summative_formative":
        buckets = {"summative": None, "formative": None}
        weights = {
            "summative": totals.get("summative_weight_pct"),
            "formative": totals.get("formative_weight_pct"),
        }
        for cat in totals["categories"]:
            kind = cat.get("kind")
            if kind not in buckets:
                continue
            if weights.get(kind) in (None, 0):
                continue
            if cat.get("empty") or (cat.get("points") in (0, None) and cat.get("max") in (0, None)):
                continue
            perc = cat.get("perc")
            if perc is None:
                perc = _category_perc_from_assignments(
                    assignments, cat.get("name"), min_pct, max_pct
                )
            if perc is None:
                continue
            # If several categories share a kind, points-weight them
            prev = buckets[kind]
            if prev is None:
                buckets[kind] = {
                    "perc": perc,
                    "points": cat.get("points") or 0,
                    "max": cat.get("max") or 0,
                }
            else:
                mx = (prev["max"] or 0) + (cat.get("max") or 0)
                pts = (prev["points"] or 0) + (cat.get("points") or 0)
                if mx > 0:
                    buckets[kind] = {"perc": (pts / mx) * 100.0, "points": pts, "max": mx}
                else:
                    buckets[kind] = {"perc": perc, "points": pts, "max": mx}
        counted = []
        for kind, data in buckets.items():
            weight = weights.get(kind)
            if weight in (None, 0) or not data:
                continue
            counted.append((weight, data["perc"]))
    else:
        counted = []
        for cat in totals["categories"]:
            name = cat.get("name") or ""
            if _TOTAL_ROW_RE.match(name):
                continue
            weight = cat.get("weight_pct")
            if weight is None or weight <= 0:
                continue
            pts = cat.get("points")
            mx = cat.get("max")
            perc = cat.get("perc")
            extra = mx == 0 and pts is not None and pts > 0
            if extra:
                # Extra-credit category (max 0) is a bonus, not a weighted slot
                continue
            if cat.get("empty") or (pts in (0, None) and mx in (0, None)):
                continue
            if perc is None:
                perc = _category_perc_from_assignments(assignments, name, min_pct, max_pct)
            if perc is None and pts is not None and mx:
                perc = (pts / mx) * 100.0
            if perc is None:
                continue
            counted.append((weight, perc))

    if not counted:
        return None
    total_w = sum(w for w, _ in counted)
    if total_w <= 0:
        return None
    return round(sum(w * p for w, p in counted) / total_w, 2)


def build_counted_insight(totals, assignments=None, posted_pct=None, posted_mark=None):
    """Family-facing counted-only mix from the footer. Never replaces posted %."""
    if not totals or not totals.get("parse_ok"):
        return None
    rebuild = rebuild_counted_percent(totals, assignments)
    cats = []
    extra_credit = False
    for cat in totals.get("categories") or []:
        name = cat.get("name") or ""
        if _TOTAL_ROW_RE.match(name):
            continue
        weight = cat.get("weight_pct")
        pts = cat.get("points")
        mx = cat.get("max")
        empty = bool(cat.get("empty") or (pts in (0, None) and mx in (0, None)))
        extra = mx == 0 and pts is not None and pts > 0
        if extra:
            extra_credit = True
        counts = bool(
            weight not in (None, 0)
            and not empty
            and not extra
        )
        reason = None
        if extra:
            reason = "extra_credit"
        elif weight == 0:
            reason = "zero_weight"
        elif empty:
            reason = "empty_0_0"
        cats.append({
            "name": name,
            "kind": cat.get("kind"),
            "weight_pct": weight,
            "weight_basis": cat.get("weight_basis") or (
                "bucket" if totals.get("layout") == "summative_formative" else "category"
            ),
            "perc": cat.get("perc"),
            "points": pts,
            "max": mx,
            "empty": empty,
            "counts": counts,
            "reason": reason,
        })
        if any(a.get("extra_credit") for a in (assignments or [])):
            extra_credit = True

    matches = None
    if posted_pct is not None and rebuild is not None:
        try:
            matches = abs(float(posted_pct) - float(rebuild)) < 0.51
        except (TypeError, ValueError):
            matches = None

    return {
        "layout": totals.get("layout"),
        "categories": cats,
        "rebuild_pct": rebuild,
        "posted_pct": posted_pct,
        "posted_mark": posted_mark or "",
        "matches_posted": matches,
        "min_assignment_pct": totals.get("min_assignment_pct"),
        "max_assignment_pct": totals.get("max_assignment_pct"),
        "extra_credit": extra_credit,
        "summative_weight_pct": totals.get("summative_weight_pct"),
        "formative_weight_pct": totals.get("formative_weight_pct"),
    }


def finalize_gradebook_group(entry):
    """Annotate assignment statuses and counted insight on one GradebookDetails group."""
    if not entry:
        return entry
    totals = entry.get("totals")
    weights = category_weight_map(totals)
    for assignment in entry.get("assignments") or []:
        annotate_assignment_status(assignment, weights)
    insight = build_counted_insight(totals, entry.get("assignments"))
    if insight:
        entry["counted_insight"] = insight
    return entry


def assignment_group_for_class(class_assignments, class_meta, classes=None):
    """Return the GradebookDetails group matching a ClassSummary row, or None.

    Same rule as assignments_for_class (see match_class_groups): the period decides when
    both sides have one, otherwise exact name first, then one unambiguous contains match.
    Pass the student's class rows as ``classes`` so a group another row claims is skipped.
    """
    if not class_assignments or not class_meta:
        return None
    groups, _ = match_class_groups(class_assignments, class_meta, classes)
    return groups[0] if groups else None


def attach_gradebook_insights(classes, class_assignments):
    """Copy footer + counted insight onto class rows. Never overwrite percent/mark."""
    for group in class_assignments or []:
        finalize_gradebook_group(group)
    for class_meta in classes or []:
        group = assignment_group_for_class(class_assignments, class_meta, classes)
        if not group:
            continue
        if group.get("totals"):
            class_meta["gradebook_totals"] = group["totals"]
        # posted_pct is always the ClassSummary number — never a homemade rebuild
        insight = build_counted_insight(
            group.get("totals"),
            group.get("assignments"),
            posted_pct=safe_float(class_meta.get("percent")),
            posted_mark=class_meta.get("mark") or "",
        )
        if insight:
            group["counted_insight"] = insight
            class_meta["counted_insight"] = insight
        # Official class number is ClassSummary Percent / CurrentMark only
        class_meta.pop("rebuild_pct", None)
    return classes


def _class_row_richness(cls):
    """Score how much grade signal a class row carries (for Aeries duplicate merge)."""
    score = 0
    pct = str(cls.get("percent") or "").strip()
    mark = str(cls.get("mark") or "").strip()
    if pct:
        score += 2
        try:
            if float(pct) > 0:
                score += 2
        except (TypeError, ValueError):
            pass
    if mark:
        score += 3
    if cls.get("missing_count"):
        score += 1
    if str(cls.get("missing_assignments") or "").strip():
        score += 1
    if str(cls.get("trend") or "").strip():
        score += 1
    return score


def dedupe_class_summary_rows(classes):
    """Merge duplicate ClassSummary rows (same period + course), keep richest grade data.

    Aeries sometimes returns two widgets for one section at year start — one empty
    schedule row and one with a phantom 0% gradebook.
    """
    if not classes:
        return []
    best = {}
    order = []
    for cls in classes:
        key = (
            cls.get("period"),
            re.sub(r"\s+", " ", (cls.get("course_name") or "").strip().lower()),
        )
        if key not in best:
            best[key] = cls
            order.append(key)
            continue
        prev = best[key]
        if _class_row_richness(cls) > _class_row_richness(prev):
            best[key] = cls
    return [best[k] for k in order]


def parse_class_summary(raw_data):
    if not raw_data:
        return []

    classes = []
    for course in raw_data:
        row = {
            "period": course.get("Period"),
            "course_name": course.get("CourseName", ""),
            "teacher": course.get("TeacherName", ""),
            "percent": course.get("Percent", ""),
            "mark": course.get("CurrentMark", ""),
            "mark_and_score": course.get("CurrentMarkAndScore", ""),
            "missing_count": course.get("NumMissingAssignments", 0),
            "missing_assignments": course.get("MissingAssignments", ""),
            "trend": course.get("Trend", ""),
            "room": course.get("RoomNumber", ""),
            "school_name": course.get("SchoolName", ""),
        }
        row["missing_count"] = aeries_missing_count(row)
        classes.append(row)
    return dedupe_class_summary_rows(classes)


def class_has_real_grade(class_meta, assignments=None):
    """True when the portal has a meaningful posted grade (not schedule-only / phantom 0%).

    Aeries often posts 0% with an empty CurrentMark before a class grade exists.
    Scored assignments do not make that placeholder a real class grade. A letter
    mark, a percent above 0, or a 0% with Aeries-flagged missing work does.
    `assignments` is accepted so call sites can pass the same evidence the UI has.
    """
    mark = str(class_meta.get("mark") or "").strip()
    if mark:
        return True
    pct_raw = class_meta.get("percent")
    if pct_raw in (None, ""):
        return False
    try:
        pct = float(pct_raw)
    except (TypeError, ValueError):
        return False
    if pct > 0:
        return True
    # 0% + empty mark is a placeholder unless Aeries also flags missing work
    if class_meta.get("missing_count"):
        return True
    return False


def is_phantom_zero_grade(class_meta, assignments=None):
    """Posted 0% + empty mark that the tile hides as no grade yet."""
    mark = str(class_meta.get("mark") or "").strip()
    if mark:
        return False
    pct_raw = class_meta.get("percent")
    if pct_raw in (None, ""):
        return False
    try:
        pct = float(pct_raw)
    except (TypeError, ValueError):
        return False
    if pct != 0:
        return False
    return not class_has_real_grade(class_meta, assignments)


def parse_due_date(date_str):
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%m/%d/%Y")
    except ValueError:
        return None


def parse_trend_html(trend_html):
    """Extract forecast direction and percentages from Aeries trend HTML."""
    if not trend_html:
        return None

    direction = "same"
    for label, css_class in (
        ("up", "gradebook-trend-up"),
        ("down", "gradebook-trend-down"),
        ("same", "gradebook-trend-same"),
    ):
        if re.search(rf"(?<![\w-]){re.escape(css_class)}(?![\w-])", trend_html, re.IGNORECASE):
            direction = label
            break

    title_match = re.search(r'title="([^"]+)"', trend_html)
    forecast = None
    recent_avg = None
    if title_match:
        title = title_match.group(1).replace("&#37;", "%")
        forecast_match = re.search(
            r"Forecasted value of ([\d.]+)%", title, re.IGNORECASE
        )
        recent_match = re.search(
            r"average of the last four overall scores ([\d.]+)%", title, re.IGNORECASE
        )
        if forecast_match:
            forecast = float(forecast_match.group(1))
        if recent_match:
            recent_avg = float(recent_match.group(1))

    return {
        "direction": direction,
        "forecast_pct": forecast,
        "recent_four_avg_pct": recent_avg,
    }


# ── Grade history (multi-day memory across scrapes) ──────────────────────────


def family_data_configured():
    return bool(FAMILY_DATA_URL and FAMILY_PIN)


def family_unlock():
    response = requests.post(
        f"{FAMILY_DATA_URL}/auth/unlock",
        json={"pin": FAMILY_PIN, "keepUnlocked": False},
        timeout=30,
    )
    response.raise_for_status()
    token = response.json().get("token")
    if not token:
        raise ScrapeError("family-data unlock did not return a token")
    return token


def family_request(method, path, token, payload=None):
    response = requests.request(
        method,
        f"{FAMILY_DATA_URL}{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
        json=payload,
        timeout=60,
    )
    response.raise_for_status()
    if not response.content:
        return {}
    return response.json()


class _GradeHistory(dict):
    """History dict that remembers whether this run has a complete copy.

    `complete` is false only when there is no local grade_history.json and the
    history GET failed. It is an attribute, so it is never written to the file
    or the upload.
    """

    def __init__(self, mapping=None, *, complete):
        super().__init__(mapping or {})
        self.complete = complete


def history_upload_rows(history, today=None):
    """Today's snapshot per student, plus any row this run just stripped.

    Assignment lists live on the last 14 days. A row that just aged past that
    is uploaded once, already stripped, so the stored copy drops the list too.
    Rows that were already stripped are not sent again. Returns None when
    there is nothing to add. Callers then omit history. An empty history
    object is not sent.
    """
    if not isinstance(history, dict):
        return None
    day = today or pacific_today()
    today_iso = day.isoformat() if hasattr(day, "isoformat") else str(day)
    just_stripped = history.get("_just_stripped") or {}
    students_out = {}
    for sn, entry in (history.get("students") or {}).items():
        if not isinstance(entry, dict):
            continue
        wanted = {today_iso}
        wanted.update(just_stripped.get(str(sn)) or [])
        by_date = {}
        for snap in entry.get("snapshots") or []:
            if isinstance(snap, dict) and snap.get("date") in wanted:
                by_date[snap["date"]] = snap
        if not by_date:
            continue
        students_out[str(sn)] = {
            "name": entry.get("name", ""),
            "snapshots": [by_date[day_key] for day_key in sorted(by_date)],
        }
    if not students_out:
        return None
    return {"students": students_out}


def publish_family_data(latest=None, history=None):
    """POST latest, and today's history rows when this run has a complete history.

    A failed history GET with no local copy leaves history out of the body.
    Older days are not re-sent, except a row this run just stripped past 14 days.
    """
    if not family_data_configured():
        return
    if latest is None and OUTPUT_FILE.exists():
        latest = json.loads(OUTPUT_FILE.read_text())
    upload_history = None
    # None means "no history object was passed"; the local file is the copy.
    # An incomplete object means the GET failed, so do not fall back to a file
    # and do not upload the partial rows scraped into that object.
    if history is None or getattr(history, "complete", True):
        if history is None and HISTORY_FILE.exists():
            history = json.loads(HISTORY_FILE.read_text())
        if isinstance(history, dict):
            upload_history = history_upload_rows(history)
    if latest is None:
        print("family-data: skip publish (no latest payload)")
        return
    token = family_unlock()
    body = {"latest": latest}
    if upload_history is not None:
        body["history"] = upload_history
    family_request("POST", "/v1/grades", token, body)
    print("family-data: published latest" + (" and today's history" if upload_history is not None else ""))


# family-data rejects `latest` above MAX_LATEST (900k chars) with a 413. Aim a
# little under it so UTF-16 length differences cannot tip a run over.
FAMILY_LATEST_MAX_CHARS = 900_000
FAMILY_LATEST_TARGET_CHARS = 860_000


# Fields the grade-notes runner reads off a gradebook row (upcoming work). The
# dashboard does not read these once `view` is present; it reads the view.
_PUBLISHED_ASSIGNMENT_FIELDS = (
    "number",
    "description",
    "category",
    "score_raw",
    "points_earned",
    "points_possible",
    "percentage",
    "due_date",
    "date_assigned",
    "date_completed",
    "grading_complete",
    "extra_credit",
    "aeries_missing",
    "comment",
)


def _compact_assignment(assignment):
    """Gradebook row without the Classroom stamp. Scores stay, including an explicit null."""
    compact = {}
    for key in _PUBLISHED_ASSIGNMENT_FIELDS:
        if key not in assignment:
            continue
        value = assignment[key]
        if key in ("points_earned", "points_possible", "percentage"):
            compact[key] = value
            continue
        if value in ("", None, False):
            continue
        compact[key] = value
    return compact


def _compact_gradebook(student):
    groups = []
    for group in student.get("assignments_by_class") or []:
        if not isinstance(group, dict):
            continue
        groups.append({
            "class_name": group.get("class_name") or "",
            "period": group.get("period"),
            "term": group.get("term"),
            "assignments": [
                _compact_assignment(row)
                for row in group.get("assignments") or []
                if isinstance(row, dict)
            ],
        })
    return groups


def _view_is_publishable(student):
    """True when the page will render this student from the view.

    Same gate as profilesFromView: a view whose classes array is non-empty.
    An empty classes list falls through to the raw gradebook, so that copy stays.
    """
    view = student.get("view")
    if not isinstance(view, dict):
        return False
    classes = view.get("classes")
    return isinstance(classes, list) and len(classes) > 0


def _log_payload_sections(data, label):
    """Char counts by section. Counts only — never names, numbers, or scores."""
    students = [s for s in (data or {}).get("students") or [] if isinstance(s, dict)]
    keys = (
        "classroom",
        "assignments_by_class",
        "view",
        "classes",
        "class_trends",
        "insight_facts",
        "attendance",
    )
    totals = dict.fromkeys(keys, 0)
    for student in students:
        for key in keys:
            value = student.get(key)
            if value is not None:
                totals[key] += classroom.json_chars(value)
    parts = " ".join(f"{key}={totals[key]}" for key in keys)
    print(
        f"  Payload {label}: {classroom.json_chars(data)} chars, "
        f"{len(students)} students, {parts}"
    )


def _drop_duplicate_gradebook_copy(data):
    """Replace the second full gradebook and drop the raw Classroom block.

    On the payload stored 2026-12-07 the fitter's Classroom trims were already
    finished and insight facts were already gone, and `latest` was still
    882,350 chars. The part those trims never touch:

    - view: 391,126 chars. The page reads this (grades, due dates, every
      assignment, Classroom context, glance work).
    - assignments_by_class: 184,075 chars. The same rows again, including the
      Classroom stamp.
    - classes and class_trends: about 42,000 chars.

    That is the ~630 KB outside the Classroom blocks. `view` is the large
    field, and it grows because every new gradebook row is copied into it.
    The raw gradebook is a second copy of those same rows. Keep the view.
    Replace the raw copy with the score, due-date, and category fields the
    grade-notes runner matches on. Drop the raw Classroom block once the view
    has been built from it. Do not touch history snapshots.
    """
    replaced = 0
    for student in data.get("students") or []:
        if not isinstance(student, dict) or not _view_is_publishable(student):
            continue
        student.pop("classroom", None)
        student["assignments_by_class"] = _compact_gradebook(student)
        if isinstance(student.get("view"), dict):
            student["view"].pop("glance", None)
        replaced += 1
    return replaced


def family_publish_payload(data, today=None):
    """Deep copy, then fit. The scrape object stays complete for the scored log."""
    published = copy.deepcopy(data)
    fit_payload_for_family_data(published, today=today)
    return published


def fit_payload_for_family_data(data, today=None):
    """Fit `latest` under family-data's cap without raising it.

    Replaces the duplicate gradebook first (see `_drop_duplicate_gradebook_copy`),
    then trims any Classroom block that is still on a student with no view.
    """
    _log_payload_sections(data, "scraped")
    replaced = _drop_duplicate_gradebook_copy(data)
    if replaced:
        print(
            f"  Payload: replaced the duplicate gradebook on {replaced} student(s); "
            "the view still has every assignment"
        )
    size = classroom.json_chars(data)
    if size <= FAMILY_LATEST_TARGET_CHARS:
        _log_payload_sections(data, "published")
        return size
    today = today or pacific_today_dt()
    blocks = [s.get("classroom") for s in data.get("students") or [] if isinstance(s.get("classroom"), dict)]
    print(f"  Payload: {size // 1000} KB is over the family-data cap; trimming Classroom blocks")
    for step, (name, fn) in enumerate(classroom.TRIM_STEPS):
        if size <= FAMILY_LATEST_TARGET_CHARS:
            break
        for block in blocks:
            fn(block, today)
            block["trimmed"] = list(dict.fromkeys((block.get("trimmed") or []) + [name]))
        size = classroom.json_chars(data)
        print(f"  Payload: {size // 1000} KB after '{name}'")
    if size > FAMILY_LATEST_TARGET_CHARS:
        dropped = [st.pop("insight_facts") for st in data.get("students") or [] if "insight_facts" in st]
        if dropped:
            size = classroom.json_chars(data)
            print(f"::warning::Payload: dropped insight facts to fit; {size // 1000} KB")
    if size > FAMILY_LATEST_MAX_CHARS:
        _log_payload_sections(data, "published")
        raise ScrapeError(
            f"latest payload is {size} chars after every Classroom trim; family-data caps it at {FAMILY_LATEST_MAX_CHARS}"
        )
    _log_payload_sections(data, "published")
    return size


def persist_grades(data, history=None):
    if history is not None:
        fit_history_snapshots(history)
        # Keep the full local file, including days that are not uploaded.
        # A failed fetch must not replace that file with today's rows only.
        if getattr(history, "complete", True):
            save_grade_history(history)
        else:
            print("family-data: history unavailable; skipping the history upload")
    # The local grades file stays complete so a failed next scrape can fall back to it.
    # family-data gets the slim latest copy. Scored-log and progress run after this and
    # still see the full in-memory students and, when history loaded, every local day.
    published = family_publish_payload(data)
    OUTPUT_FILE.write_text(json.dumps(data, indent=2))
    try:
        publish_family_data(latest=published, history=history)
    except Exception as exc:
        raise ScrapeError(f"family-data publish failed: {exc}") from exc


def publish_existing():
    if not OUTPUT_FILE.exists():
        raise ScrapeError(f"{OUTPUT_FILE} not found — nothing to publish")
    data = json.loads(OUTPUT_FILE.read_text())
    persist_grades(data, load_grade_history())


def _latest_document(remote):
    if not isinstance(remote, dict):
        return {}
    wrapped = remote.get("latest")
    if isinstance(wrapped, dict):
        return wrapped
    if isinstance(remote.get("students"), list):
        return remote
    return {}


def _read_grades_object(path):
    try:
        loaded = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    if isinstance(loaded, dict):
        return loaded
    return None


def _load_remote_previous_grades():
    if not family_data_configured():
        if OUTPUT_FILE.exists():
            return {}, False
        return {}, True
    try:
        token = family_unlock()
        remote = family_request("GET", "/v1/grades/latest", token)
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status == 404:
            print("family-data: no stored grades")
            return {}, True
        print(f"family-data: latest fetch skipped (status {status})")
        return {}, False
    except Exception as exc:
        print(f"family-data: latest fetch skipped ({type(exc).__name__})")
        return {}, False
    latest = _latest_document(remote)
    students = latest.get("students") if isinstance(latest, dict) else None
    if not isinstance(students, list):
        print("family-data: latest response has no students list")
        return {}, False
    if students:
        print("family-data: loaded latest from Worker")
    return latest, True


def load_previous_grades():
    if OUTPUT_FILE.exists():
        loaded = _read_grades_object(OUTPUT_FILE)
        if isinstance(loaded, dict):
            return loaded, True
    return _load_remote_previous_grades()


def load_grade_history():
    """Local grade_history.json, else the Worker.

    A local file with students is the copy this run keeps. With no local
    students, a successful GET is a complete history (empty when the Worker
    has no days yet). A failed GET leaves the history incomplete: callers
    must not upload it or save it over the local file.
    """
    data = {"students": {}}
    if HISTORY_FILE.exists():
        try:
            loaded = json.loads(HISTORY_FILE.read_text())
            if isinstance(loaded, dict):
                loaded.setdefault("students", {})
                data = loaded
        except (json.JSONDecodeError, OSError):
            data = {"students": {}}
    if data.get("students") or not family_data_configured():
        return _GradeHistory(data, complete=True)
    try:
        token = family_unlock()
        remote = family_request("GET", "/v1/grades/history", token)
        remote_hist = remote.get("history") if isinstance(remote, dict) else None
        if not isinstance(remote_hist, dict):
            remote_hist = {"students": {}}
        remote_hist.setdefault("students", {})
        if remote_hist.get("students"):
            print("family-data: loaded history from Worker")
        return _GradeHistory(remote_hist, complete=True)
    except Exception as exc:
        print(f"family-data: history fetch skipped ({exc})")
    return _GradeHistory(data, complete=False)


def save_grade_history(history):
    # _just_stripped is this run's upload note. It is not part of the file.
    payload = {key: value for key, value in history.items() if key != "_just_stripped"}
    HISTORY_FILE.write_text(json.dumps(payload, indent=2))


# ── Scored-items log (the first scrape that saw each score) ──────────────────

SCORED_LOG_PATH = "/v1/docs/aeries/scored-log"
PROGRESS_DOC_PATH = "/v1/docs/aeries/progress"
WORK_DOC_PATH = "/v1/docs/aeries/work"
SCORED_LOG_KEEP_DAYS = 120
# family-data caps a doc at 900k characters. Stay well under it.
SCORED_LOG_MAX_CHARS = 600_000


def scrape_slot(now):
    """Which daily scrape this is, from the Pacific hour."""
    hour = now.hour
    if hour >= EVENING_SNAPSHOT_HOUR:
        return "evening"
    if hour < 6:
        return "overnight"
    if hour >= 15:
        return "afternoon"
    return "daytime"


def _iso_day(text):
    parsed = parse_due_date((text or "").strip())
    return parsed.date().isoformat() if parsed else ""


def scored_items_for_student(student_data):
    """Every assignment with a numeric score, one row per class it sits in."""
    rows = []
    for class_meta in student_data.get("classes") or []:
        class_name = (class_meta.get("course_name") or "").strip()
        if not class_name:
            continue
        for assignment in assignments_for_class(student_data, class_meta):
            title = (assignment.get("description") or "").strip()
            if assignment.get("points_earned") is None or not title:
                continue
            rows.append({
                "class": class_name,
                "title": title,
                "key": _history_item_key(title),
                "category": (assignment.get("category") or "").strip(),
                "earned": assignment.get("points_earned"),
                "possible": assignment.get("points_possible"),
                "pct": assignment.get("percentage"),
                "counts": assignment.get("counts_toward_grade"),
                "assigned": _iso_day(assignment.get("date_assigned")),
                "due": _iso_day(assignment.get("due_date")),
                "completed": _iso_day(assignment.get("date_completed")),
            })
    return rows


def _same_due_and_points(entry, item):
    return bool(item["due"]) and entry.get("due", "") == item["due"] and entry.get("possible") == item["possible"]


def _match_scored_entries(entries, items):
    """Pair today's scored items with logged entries. Returns {item index: entry index}.

    Exact matches go first: class, title key, due date and points possible.
    Then a renamed item (same class, due date and points, old title gone today),
    then a points-possible edit (same class, title key and due date).
    A repeated title with a new due date is a new item.
    """
    taken = set()
    matched = {}
    today_keys = {(item["class"], item["key"]) for item in items}

    def claim(item_i, pred, unique):
        hits = [
            entry_i for entry_i, entry in enumerate(entries)
            if entry_i not in taken and entry["class"] == items[item_i]["class"] and pred(entry)
        ]
        if not hits or (unique and len(hits) > 1):
            return
        matched[item_i] = hits[0]
        taken.add(hits[0])

    for item_i, item in enumerate(items):
        claim(item_i, lambda e, it=item: (
            e["key"] == it["key"] and e.get("due", "") == it["due"] and e.get("possible") == it["possible"]
        ), unique=False)
    for item_i, item in enumerate(items):
        if item_i in matched:
            continue
        claim(item_i, lambda e, it=item: (
            e["key"] != it["key"] and _same_due_and_points(e, it) and (e["class"], e["key"]) not in today_keys
        ), unique=True)
        if item_i in matched:
            continue
        claim(item_i, lambda e, it=item: (
            bool(it["due"]) and e["key"] == it["key"] and e.get("due", "") == it["due"]
        ), unique=True)
    return matched


def update_scored_log(doc, student_key, items, now):
    """Fold one student's scored items into the log. Returns how many were new.

    A student's first run records what is already scored as the baseline.
    Logged entries are never removed here, so a quarter reset keeps them.
    """
    students = doc.setdefault("students", {})
    entry = students.get(student_key)
    baseline = entry is None
    if baseline:
        entry = {"baseline_at": now.isoformat(timespec="minutes"), "items": []}
    entries = [
        item for item in entry.get("items") or []
        if isinstance(item, dict) and {"class", "key"} <= item.keys()
    ]
    entry["items"] = entries
    matched = _match_scored_entries(entries, items)
    seen_at = now.isoformat(timespec="minutes")
    slot = scrape_slot(now)
    new = 0
    for item_i, item in enumerate(items):
        if item_i in matched:
            logged = entries[matched[item_i]]
            old_earned, old_possible = logged.get("earned"), logged.get("possible")
            new_earned, new_possible = item.get("earned"), item.get("possible")
            if old_earned is not None and (old_earned != new_earned or old_possible != new_possible):
                logged["prior_earned"] = old_earned
                logged["prior_possible"] = old_possible
            logged.update(title=item["title"], key=item["key"], possible=new_possible, earned=new_earned)
            continue
        entries.append({
            **{field: value for field, value in item.items() if value not in (None, "")},
            "first_seen": now.date().isoformat(),
            "first_seen_at": seen_at,
            "scrape": slot,
            "baseline": baseline,
        })
        new += 1
    entry["last_seen_at"] = seen_at
    students[student_key] = entry
    return new


def trim_scored_log(doc, today, keep_days=SCORED_LOG_KEEP_DAYS, max_chars=SCORED_LOG_MAX_CHARS):
    """Drop entries first seen more than keep_days ago, then the oldest until the doc fits."""
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    dropped = 0
    for entry in (doc.get("students") or {}).values():
        kept = [item for item in entry.get("items") or [] if item.get("first_seen", "") >= cutoff]
        dropped += len(entry.get("items") or []) - len(kept)
        entry["items"] = kept
    size = len(json.dumps(doc, separators=(",", ":")))
    if size > max_chars:
        oldest = sorted(
            (item.get("first_seen", ""), key, i)
            for key, entry in doc["students"].items()
            for i, item in enumerate(entry["items"])
        )
        gone = set()
        for _day, key, i in oldest:
            if size <= max_chars:
                break
            size -= len(json.dumps(doc["students"][key]["items"][i], separators=(",", ":"))) + 1
            gone.add((key, i))
        for key, entry in doc["students"].items():
            entry["items"] = [item for i, item in enumerate(entry["items"]) if (key, i) not in gone]
        dropped += len(gone)
    return dropped


def apply_scored_log(doc, fresh_students, now):
    """Update the log for every freshly scraped student. Returns the log line counts."""
    doc["schema"] = 1
    new = {}
    for label, student_key, student_data in fresh_students:
        new[label] = update_scored_log(doc, student_key, scored_items_for_student(student_data), now)
    dropped = trim_scored_log(doc, now.date())
    doc["updated_at"] = now.isoformat(timespec="minutes")
    total = sum(len(entry.get("items") or []) for entry in doc["students"].values())
    return {"new": new, "dropped": dropped, "total": total}


def publish_progress(latest_students, history, today=None):
    """PUT the progress view as its own doc. Not part of latest."""
    if not family_data_configured():
        return None
    import progress as progress_view

    token = family_unlock()
    logged = family_request("GET", SCORED_LOG_PATH, token)
    log = logged.get("doc") if isinstance(logged.get("doc"), dict) else {}
    doc = progress_view.build_progress(history, log, latest_students, today or pacific_today())
    current = family_request("GET", PROGRESS_DOC_PATH, token)
    version = int(current.get("version") or 0)
    saved = family_request("PUT", PROGRESS_DOC_PATH, token, {"doc": doc, "version": version})
    print(f"family-data: progress published, version {saved.get('version')}")
    return doc


def publish_work_doc(latest_students, today=None, scored_log=None, failed_sns=None, missing_checks=None):
    """PUT the modular work doc to /v1/docs/aeries/work. Not part of latest."""
    if not family_data_configured():
        return None
    import work_doc as work_view

    token = family_unlock()
    if scored_log is None:
        try:
            logged = family_request("GET", SCORED_LOG_PATH, token)
            scored_log = logged.get("doc") if isinstance(logged.get("doc"), dict) else {}
        except Exception:
            scored_log = {}
    current = family_request("GET", WORK_DOC_PATH, token)
    existing_doc = current.get("doc") if isinstance(current.get("doc"), dict) else None
    version = int(current.get("version") or 0)
    doc = work_view.build_work_doc(
        latest_students,
        today=today or pacific_today(),
        scored_log=scored_log,
        existing_doc=existing_doc,
        failed_sns=failed_sns,
    )
    size, trimmed = work_view.fit_work_doc(doc)
    saved = family_request("PUT", WORK_DOC_PATH, token, {"doc": doc, "version": version})
    trim_note = f", trimmed={trimmed}" if trimmed else ""
    print(f"family-data: work doc published, {size // 1000} KB{trim_note}, version {saved.get('version')}")
    log_missing_readback(token, latest_students, missing_checks)
    return doc


def publish_scored_log(fresh_students, now=None):
    """GET the log, fold in today's scores, PUT it back under the version we read."""
    if not family_data_configured() or not fresh_students:
        return None
    now = now or pacific_now()
    token = family_unlock()
    for attempt in (1, 2):
        remote = family_request("GET", SCORED_LOG_PATH, token)
        doc = remote.get("doc") if isinstance(remote.get("doc"), dict) else {}
        version = int(remote.get("version") or 0)
        counts = apply_scored_log(doc, fresh_students, now)
        try:
            saved = family_request("PUT", SCORED_LOG_PATH, token, {"doc": doc, "version": version})
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status == 409 and attempt == 1:
                print("  scored-log: version moved, reading it again")
                continue
            raise
        new = ", ".join(f"{label}: {n} new" for label, n in counts["new"].items())
        print(
            f"family-data: scored-log {scrape_slot(now)} scrape: {new}; "
            f"{counts['total']} kept, {counts['dropped']} dropped, "
            f"{len(json.dumps(doc, separators=(',', ':'))) // 1000} KB, version {saved.get('version')}"
        )
        return counts
    return None


def _parse_iso_date(date_str):
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def snapshot_missing_names(class_analytics_entry):
    """Top missing assignment names for history (by points, then name)."""
    missing = list(class_analytics_entry.get("missing_assignments") or [])
    missing.sort(
        key=lambda m: (
            -(m.get("points_possible") or 0),
            m.get("name") or "",
        )
    )
    names = []
    for m in missing[:HISTORY_MISSING_NAMES_CAP]:
        name = (m.get("name") or "").strip()
        if name:
            names.append(name)
    return names


def is_evening_snapshot(now=None):
    """True for the last scrape of the Pacific day (about 8pm)."""
    now = now or pacific_now()
    return now.hour >= EVENING_SNAPSHOT_HOUR


def _history_item_key(title):
    return score_match.title_key(title)


def _history_item_identity(title, due="", item_id=""):
    tkey = _history_item_key(title)
    if not tkey:
        return None
    return (tkey, str(due or "").strip(), str(item_id or "").strip())


def _key_in_keep_keys(key, tkey, keep_keys):
    if not keep_keys:
        return False
    if key in keep_keys or tkey in keep_keys:
        return True
    if not key:
        return False
    k_title, k_due, k_id = key
    if (k_title, k_due, "") in keep_keys:
        return True
    if k_id == "":
        return any(
            isinstance(other, tuple) and len(other) == 3 and other[0] == k_title and other[1] == k_due
            for other in keep_keys
        )
    return False


def _pair_class_items(now_items, prev_items):
    """Pair item dicts by (title, due, id), falling back to (title, due) when either side has no id."""
    pairs = []
    matched_now = set()
    matched_prev = set()

    for key in sorted(set(now_items) & set(prev_items)):
        pairs.append((key, now_items[key], prev_items[key]))
        matched_now.add(key)
        matched_prev.add(key)

    unmatched_prev_by_td = {}
    for pkey in sorted(prev_items):
        if pkey in matched_prev:
            continue
        unmatched_prev_by_td.setdefault((pkey[0], pkey[1]), []).append(pkey)

    for nkey in sorted(now_items):
        if nkey in matched_now:
            continue
        td = (nkey[0], nkey[1])
        candidates = [pk for pk in unmatched_prev_by_td.get(td, []) if pk not in matched_prev]
        chosen = None
        if nkey[2]:
            # New item has an id; fall back to a main-era prior item with no id.
            no_id = [pk for pk in candidates if pk[2] == ""]
            if len(no_id) == 1:
                chosen = no_id[0]
        else:
            # New item has no id; fall back to a unique prior item with same (title, due).
            if len(candidates) == 1:
                chosen = candidates[0]
        if chosen is not None:
            pairs.append((nkey, now_items[nkey], prev_items[chosen]))
            matched_now.add(nkey)
            matched_prev.add(chosen)

    for nkey in sorted(now_items):
        if nkey not in matched_now:
            pairs.append((nkey, now_items[nkey], None))
    for pkey in sorted(prev_items):
        if pkey not in matched_prev:
            pairs.append((pkey, None, prev_items[pkey]))
    pairs.sort(key=lambda item: item[0])
    return pairs


def _lookup_series_item(indexed, key):
    row = indexed.get(key)
    if row is not None:
        return row
    if not key:
        return None
    k_title, k_due, k_id = key
    if k_id:
        return indexed.get((k_title, k_due, ""))
    matches = [v for k, v in indexed.items() if k[0] == k_title and k[1] == k_due]
    return matches[0] if len(matches) == 1 else None


def snapshot_item_state(assignment):
    """open, turned_in, marked, or missing. A recorded score wins over a turn-in."""
    if assignment_has_score_mark(assignment):
        return "marked"
    classroom = assignment.get("classroom") or {}
    turned = assignment_turned_in(assignment) or classroom.get("state") in (
        "TURNED_IN",
        "RETURNED",
    )
    if turned:
        return "turned_in"
    if assignment.get("aeries_missing"):
        return "missing"
    return "open"


def _snapshot_due_iso(assignment):
    due = parse_due_date(assignment.get("due_date"))
    if not due:
        return ""
    return due.date().isoformat()


def snapshot_items_for_class(assignments, today, keep_keys=None):
    """Capped rows that a day-to-day diff can follow. Not the whole gradebook."""
    today_d = today.date() if isinstance(today, datetime) else today
    keep_keys = keep_keys or set()
    ranked = []
    for assignment in assignments or []:
        title = (assignment.get("description") or "").strip()
        if not title:
            continue
        state = snapshot_item_state(assignment)
        due = _snapshot_due_iso(assignment)
        due_d = _parse_iso_date(due)
        item_id = str(assignment.get("number") or assignment.get("id") or "").strip()
        tkey = _history_item_key(title)
        key = _history_item_identity(title, due, item_id)
        kept = _key_in_keep_keys(key, tkey, keep_keys)
        window = False
        if due_d is None:
            window = state in ("open", "turned_in", "missing")
        else:
            age = (today_d - due_d).days
            window = -14 <= age <= 21
        if not kept and not window and state != "missing":
            continue
        if not kept and state == "marked" and (due_d is None or (today_d - due_d).days > 14):
            continue
        row = {"title": title, "due": due, "state": state}
        if item_id:
            row["id"] = item_id
        code = score_status_code(assignment.get("score_raw"))
        if code:
            row["mark_code"] = code
        if state == "missing":
            rank = 0
        elif state == "open" and due_d and due_d < today_d:
            rank = 1
        elif state == "turned_in":
            rank = 2
        elif state == "open":
            rank = 3
        else:
            rank = 4
        ranked.append((rank, due or "9999", key, row))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    chosen = []
    seen = set()
    for _rank, _due, key, row in ranked:
        if key in seen:
            continue
        seen.add(key)
        chosen.append(row)
        if len(chosen) >= HISTORY_ITEM_CAP:
            break
    return chosen


def snapshot_scores_for_class(assignments):
    """{title key: [earned, possible, due, number]} for every numeric score.

    The title key is what older snapshots used. The assignment number, when Aeries
    has one, is how a later day recognizes the same row after a retitle. With no
    number, the category is stored so a day can fall back to category + due + points.
    due (YYYY-MM-DD or "") orders the trim when a snapshot runs long.
    """
    scores = {}
    for assignment in assignments or []:
        key = _history_item_key(assignment.get("description"))
        earned, possible = assignment.get("points_earned"), assignment.get("points_possible")
        if not key or earned is None or possible is None:
            continue
        due = _snapshot_due_iso(assignment)
        entry = [earned, possible, due]
        number = str(assignment.get("number") or "").strip()
        category = (assignment.get("category") or "").strip()
        if number:
            entry.append(number)
        elif category:
            entry.append("")
            entry.append(category)
        slot = key if key not in scores else f"{key}|{due}|{number}"
        scores[slot] = entry
    return scores


def snapshot_json_chars(snapshot):
    """JSON.stringify(snapshot).length as grades.js measures it: compact JSON, UTF-16 code units."""
    text = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-16-le")) // 2


def _score_entry_chars(key, value):
    return snapshot_json_chars({key: value}) - 1  # less the braces, plus the comma between entries


def fit_snapshot_scores(snapshot, limit=None):
    """Trim score maps until the snapshot fits under `limit`. Returns how many scores were dropped.

    Oldest-due scores go first (ties by class, then key, so the order never varies). If the snapshot
    still doesn't fit, every score map goes. A class that lost any scores is marked scores_trimmed, and
    its next move reads as unexplained. Nothing else in the snapshot changes.
    """
    limit = SNAPSHOT_MAX_CHARS if limit is None else limit
    size = snapshot_json_chars(snapshot)
    if size <= limit:
        return 0
    rows = {
        name: row for name, row in (snapshot.get("classes") or {}).items()
        if isinstance(row, dict) and isinstance(row.get("scores"), dict)
    }
    if not rows:
        return 0
    order = sorted(
        (
            str(value[2]) if isinstance(value, (list, tuple)) and len(value) > 2 and value[2] else "",
            name,
            key,
        )
        for name, row in rows.items()
        for key, value in row["scores"].items()
    )
    dropped = {}
    for _due, name, key in order:
        if size <= limit:
            size = snapshot_json_chars(snapshot)  # the estimate ignores the markers; check for real
            if size <= limit:
                break
        row = rows[name]
        size -= _score_entry_chars(key, row["scores"].pop(key))
        dropped[name] = dropped.get(name, 0) + 1
        row["scores_trimmed"] = row.get("scores_trimmed", 0) + 1
    for row in rows.values():
        if "scores" in row and not row["scores"]:
            row.pop("scores")
    size = snapshot_json_chars(snapshot)
    if size > limit:
        for name, row in rows.items():
            if "scores" in row:
                count = len(row.pop("scores"))
                dropped[name] = dropped.get(name, 0) + count
                row["scores_trimmed"] = row.get("scores_trimmed", 0) + count
        size = snapshot_json_chars(snapshot)
    total = sum(dropped.values())
    if total:
        print(f"  Snapshot {snapshot.get('date')}: trimmed {total} score(s) in {len(dropped)} class(es); {size} chars")
    return total


def fit_history_snapshots(history):
    """fit_snapshot_scores on every stored snapshot, so a score map can never fail the publish."""
    total = 0
    for entry in ((history or {}).get("students") or {}).values():
        for snap in (entry or {}).get("snapshots") or []:
            if isinstance(snap, dict):
                total += fit_snapshot_scores(snap)
    return total


def _class_item_index(class_row):
    indexed = {}
    for item in (class_row or {}).get("items") or []:
        key = _history_item_identity(
            item.get("title"),
            item.get("due") or "",
            item.get("id") or item.get("number") or "",
        )
        if key:
            indexed[key] = item
    return indexed


def _weekdays_after(start, end):
    """Weekdays strictly after start, through end."""
    if not start or not end or end <= start:
        return 0
    count = 0
    day = start
    while day < end:
        day = day.fromordinal(day.toordinal() + 1)
        if day.weekday() < 5:
            count += 1
    return count


def diff_change_events(today_snap, yesterday_snap, today=None):
    """Turned in, lapsed, newly missing, newly marked, and percent moves."""
    today_d = today or _parse_iso_date((today_snap or {}).get("date")) or pacific_today()
    if isinstance(today_d, datetime):
        today_d = today_d.date()
    events = []
    today_classes = (today_snap or {}).get("classes") or {}
    yesterday_classes = (yesterday_snap or {}).get("classes") or {}
    for name in sorted(set(today_classes) | set(yesterday_classes)):
        now = today_classes.get(name) or {}
        prev = yesterday_classes.get(name) or {}
        delta = _pct_delta(now.get("pct"), prev)
        if delta is not None and abs(delta) >= TREND_DELTA_THRESHOLD:
            events.append({
                "type": "pct_move",
                "class_name": name,
                "delta": delta,
                "pct": now.get("pct"),
            })
        # Percent-only prior days have no item list. Do not treat the backlog as new.
        if not isinstance(prev.get("items"), list):
            continue
        now_items = _class_item_index(now)
        prev_items = _class_item_index(prev)
        yesterday_d = _parse_iso_date((yesterday_snap or {}).get("date"))
        for _key, cur, old in _pair_class_items(now_items, prev_items):
            cur_state = (cur or {}).get("state")
            old_state = (old or {}).get("state")
            title = ((cur or old) or {}).get("title") or ""
            due = ((cur or old) or {}).get("due") or ""
            base = {"class_name": name, "title": title, "due": due}
            if cur_state == "turned_in" and old_state in ("open", "missing"):
                events.append({**base, "type": "turned_in"})
            elif cur_state == "missing" and old_state != "missing":
                events.append({**base, "type": "newly_missing"})
            elif cur_state == "marked" and old_state in ("open", "missing", "turned_in"):
                marked = {**base, "type": "marked"}
                code = (cur or {}).get("mark_code")
                if code:
                    marked["mark_code"] = code
                events.append(marked)
            elif cur_state == "open" and old_state == "open":
                # Once: yesterday saw it open, and the due date was not already past yesterday.
                old_due = _parse_iso_date((old or {}).get("due"))
                due_d = _parse_iso_date(due)
                if (
                    old_due
                    and due_d
                    and yesterday_d
                    and yesterday_d <= old_due
                    and due_d < today_d
                ):
                    events.append({**base, "type": "lapsed"})
    return events


def ungraded_streak_events(snapshots, today=None):
    """Turned in with no score for several school days. Silent until two weeks exist."""
    today_d = today or pacific_today()
    if isinstance(today_d, datetime):
        today_d = today_d.date()
    dated = []
    for snap in snapshots or []:
        day = _parse_iso_date(snap.get("date"))
        if day and day <= today_d:
            dated.append((day, snap))
    dated.sort(key=lambda pair: pair[0])
    if not dated:
        return []
    item_days = [
        day for day, snap in dated
        if any(
            isinstance(row, dict) and row.get("items")
            for row in (snap.get("classes") or {}).values()
        )
    ]
    if not item_days or (today_d - item_days[0]).days < HISTORY_ITEM_DAYS:
        return []
    events = []
    class_names = set()
    for _day, snap in dated:
        class_names.update((snap.get("classes") or {}).keys())
    for name in sorted(class_names):
        series = []
        for day, snap in dated:
            indexed = _class_item_index((snap.get("classes") or {}).get(name))
            if indexed:
                series.append((day, indexed))
        if not series:
            continue
        latest_day, latest = series[-1]
        if latest_day != today_d and (today_d - latest_day).days > 1:
            continue
        for key, item in latest.items():
            if item.get("state") != "turned_in":
                continue
            first = None
            broken = False
            for day, indexed in series:
                row = _lookup_series_item(indexed, key)
                if row is None:
                    continue
                if row.get("state") == "marked":
                    first = None
                    broken = True
                    continue
                if row.get("state") == "turned_in":
                    if first is None:
                        first = day
                    broken = False
                else:
                    first = None
            if broken or first is None:
                continue
            weekdays = _weekdays_after(first, today_d)
            if weekdays < UNGRADED_STREAK_WEEKDAYS:
                continue
            events.append({
                "type": "ungraded_streak",
                "class_name": name,
                "title": item.get("title") or "",
                "due": item.get("due") or "",
                "days": weekdays,
            })
    return events


_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SHORT_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _short_due_label(value):
    """Oct 2 from an ISO due date. Anything else is left as given, unless it hides an ISO date."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if _ISO_DATE_RE.fullmatch(raw):
        day = _parse_iso_date(raw)
        if day is None:
            return ""
        return f"{_SHORT_MONTHS[day.month - 1]} {day.day}"
    if _ISO_DATE_RE.search(raw):
        return ""
    return raw


def phrase_since_yesterday(events):
    """One short line: at most two named changes, then a count. No ISO dates."""
    bits = []
    for event in events or []:
        kind = event.get("type")
        title = (event.get("title") or "").strip()
        course = (event.get("class_name") or "").strip()
        if kind == "turned_in" and title and course:
            bits.append(f"{title} in {course} was turned in")
        elif kind == "newly_missing" and title and course:
            bits.append(f"{title} in {course} is newly missing")
        elif kind == "lapsed" and title and course:
            label = _short_due_label(event.get("due"))
            if label:
                bits.append(f"{title} in {course} was due {label} and is still open")
            else:
                bits.append(f"{title} in {course} was due and is still open")
        elif kind == "marked" and title and course:
            code = event.get("mark_code")
            if code:
                bits.append(f"{title} in {course} was marked {code}")
            else:
                bits.append(f"{title} in {course} was graded")
        elif kind == "pct_move" and course and event.get("delta") is not None:
            delta = event["delta"]
            way = "up" if delta > 0 else "down"
            bits.append(f"{course} is {way} {abs(delta):g} points")
        elif kind == "ungraded_streak" and title and course:
            bits.append(
                f"{title} in {course} has been turned in with no score for {event.get('days')} school days"
            )
    if not bits:
        return ""
    shown = bits[:2]
    text = "; ".join(shown)
    extra = len(bits) - len(shown)
    if extra:
        text += f", and {extra} more"
    return text[0].upper() + text[1:] + "."


def latest_since_yesterday(history, student_sn):
    """Sentence from the newest snapshot that recorded an evening note, possibly empty."""
    entry = (history.get("students") or {}).get(str(student_sn), {})
    snaps = list(entry.get("snapshots") or [])
    snaps.sort(key=lambda snap: snap.get("date") or "")
    for snap in reversed(snaps):
        if "change_note_date" in snap:
            return (snap.get("since_yesterday") or "").strip()
    return ""


def _strip_stale_snapshot_items(snaps):
    """Assignment lists live on the last 14 days. Score maps stay on every day.

    Returns the dates that lost a list on this call. Those rows are uploaded
    once so the stored copy drops the list too.
    """
    if not snaps:
        return []
    newest = _parse_iso_date(snaps[-1].get("date"))
    if not newest:
        return []
    stripped = []
    for snap in snaps:
        day = _parse_iso_date(snap.get("date"))
        if not day:
            continue
        age = (newest - day).days
        if age <= HISTORY_ITEM_DAYS:
            continue
        removed = False
        for class_row in (snap.get("classes") or {}).values():
            if not isinstance(class_row, dict):
                continue
            items = class_row.pop("items", None)
            if items:
                removed = True
        if removed and snap.get("date"):
            stripped.append(snap.get("date"))
    return stripped


def _pacific_date_from_captured(captured_at):
    if captured_at is None:
        return pacific_today()
    dt = captured_at
    if isinstance(dt, str):
        raw = dt.strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return pacific_today()
    if isinstance(dt, datetime):
        if dt.tzinfo is not None:
            return dt.astimezone(PACIFIC).date()
        return dt.date()
    return pacific_today()


def build_student_snapshot(student_data, class_analytics_list, captured_at=None, include_items=False, prior_items=None):
    """Compact daily snapshot for one student."""
    now = captured_at or datetime.now(timezone.utc)
    snap_date = _pacific_date_from_captured(captured_at)
    date_str = snap_date.isoformat()
    classes = {}
    # Include schedule-only rows so new-term days still have a baseline before grades post
    for class_meta in student_data.get("classes") or []:
        name = (class_meta.get("course_name") or "").strip()
        if not name:
            continue
        assignments = assignments_for_class(student_data, class_meta)
        real = class_has_real_grade(class_meta, assignments)
        classes[name] = {
            "period": class_meta.get("period"),
            "pct": safe_float(class_meta.get("percent")) if real else None,
            "mark": (class_meta.get("mark") or "").strip() if real else "",
            "missing_count": class_meta.get("missing_count") or 0,
            "missing_names": [],
            "aeries_trend": None,
        }
    for c in class_analytics_list or []:
        name = (c.get("course_name") or "").strip()
        if not name:
            continue
        trend = c.get("trend") or {}
        classes[name] = {
            "period": c.get("period"),
            "pct": c.get("current_grade_pct"),
            "mark": c.get("current_grade_mark") or "",
            "missing_count": len(c.get("missing_assignments") or []),
            "missing_names": snapshot_missing_names(c),
            "aeries_trend": trend.get("direction") if isinstance(trend, dict) else None,
        }
    if include_items:
        today = datetime(snap_date.year, snap_date.month, snap_date.day)
        prior_items = prior_items or {}
        for class_meta in student_data.get("classes") or []:
            name = (class_meta.get("course_name") or "").strip()
            if name not in classes:
                continue
            keep = prior_items.get(name) or set()
            assignments = assignments_for_class(student_data, class_meta)
            classes[name]["items"] = snapshot_items_for_class(assignments, today, keep_keys=keep)
            classes[name]["scores"] = snapshot_scores_for_class(assignments)
    snap = {
        "date": date_str,
        "captured_at": now.isoformat() if hasattr(now, "isoformat") else str(now),
        "classes": classes,
    }
    return snap


def upsert_student_snapshot(history, student_sn, student_name, snapshot, replace_items=True):
    """One snapshot per student per calendar day. Every day is kept.

    Morning and afternoon scrapes update percents but keep the evening item list
    and the Since yesterday sentence. The evening scrape replaces both.
    """
    students = history.setdefault("students", {})
    entry = students.setdefault(str(student_sn), {"name": student_name, "snapshots": []})
    entry["name"] = student_name or entry.get("name", "")
    snaps = entry.get("snapshots") or []
    date_str = snapshot.get("date")
    existing = next((snap for snap in snaps if snap.get("date") == date_str), None)
    if existing and not replace_items:
        merged = dict(snapshot)
        merged_classes = {}
        for name, class_row in (snapshot.get("classes") or {}).items():
            row = dict(class_row)
            old = (existing.get("classes") or {}).get(name) or {}
            for field in ("items", "scores", "scores_trimmed"):
                if field in old:
                    row[field] = old[field]
                else:
                    row.pop(field, None)
            merged_classes[name] = row
        merged["classes"] = merged_classes
        if "change_note_date" in existing:
            merged["change_note_date"] = existing["change_note_date"]
            merged["since_yesterday"] = existing.get("since_yesterday") or ""
            if existing.get("change_events") is not None:
                merged["change_events"] = existing["change_events"]
        snapshot = merged
    fit_snapshot_scores(snapshot)
    snaps = [snap for snap in snaps if snap.get("date") != date_str]
    snaps.append(snapshot)
    snaps.sort(key=lambda snap: snap.get("date") or "")
    stripped_dates = _strip_stale_snapshot_items(snaps)
    entry["snapshots"] = snaps
    if stripped_dates:
        noted = history.setdefault("_just_stripped", {})
        days = noted.setdefault(str(student_sn), [])
        for day in stripped_dates:
            if day not in days:
                days.append(day)
    return history


def _class_point_on_or_before(snapshots, course_name, target_date, min_age_days=0, as_of=None):
    """Most recent snapshot on or before target_date for a class.

    If min_age_days > 0, the snapshot must be at least that many days before as_of
    (so a 1-day-old point is not treated as a 7-day comparison).
    Returns (snapshot_date, class_dict) or (None, None).
    """
    as_of = as_of or pacific_today()
    best = None
    best_date = None
    for snap in snapshots:
        d = _parse_iso_date(snap.get("date"))
        if not d or d > target_date:
            continue
        if min_age_days and (as_of - d).days < min_age_days:
            continue
        cls = (snap.get("classes") or {}).get(course_name)
        if cls is None:
            continue
        best = cls
        best_date = d
    return best_date, best


def _pct_delta(current_pct, past_cls):
    if current_pct is None or not past_cls:
        return None
    past_pct = past_cls.get("pct")
    if past_pct is None:
        return None
    if _is_phantom_history_point(past_cls):
        return None
    return round(current_pct - past_pct, 1)


def _is_phantom_history_point(cls):
    """History row is a no-grade / phantom 0 placeholder, not a first real score."""
    if not cls or cls.get("pct") is None:
        return True
    try:
        pct = float(cls.get("pct"))
    except (TypeError, ValueError):
        return True
    if pct != 0:
        return False
    return not str(cls.get("mark") or "").strip()


def trend_label_from_delta(delta):
    if delta is None:
        return "insufficient_history"
    if delta >= TREND_DELTA_THRESHOLD:
        return "improving"
    if delta <= -TREND_DELTA_THRESHOLD:
        return "slipping"
    return "stable"


def build_history_context(student_sn, student_data, class_analytics_list, history):
    """Multi-day deltas and chronic missing for the UI."""
    entry = (history.get("students") or {}).get(str(student_sn), {})
    snapshots = list(entry.get("snapshots") or [])
    today = pacific_today()

    # Include today's in-memory analytics as the "current" point even before write
    current_by_class = {
        c["course_name"]: c for c in class_analytics_list if c.get("course_name")
    }

    if not snapshots and not current_by_class:
        return {
            "history_span_days": 0,
            "snapshot_count": 0,
            "classes": {},
            "movers": [],
        }

    first_date = _parse_iso_date(snapshots[0]["date"]) if snapshots else today
    span = (today - first_date).days if first_date else 0

    target_7 = today.fromordinal(today.toordinal() - 7)
    target_14 = today.fromordinal(today.toordinal() - 14)

    classes_ctx = {}
    movers = []

    for course_name, c in current_by_class.items():
        pct = c.get("current_grade_pct")
        missing_names = [
            (m.get("name") or "").strip()
            for m in (c.get("missing_assignments") or [])
            if (m.get("name") or "").strip()
        ]
        # Require ~5+ / ~10+ day-old points so short history isn't labeled as 7d/14d
        _, past_7 = _class_point_on_or_before(
            snapshots, course_name, target_7, min_age_days=5, as_of=today
        )
        _, past_14 = _class_point_on_or_before(
            snapshots, course_name, target_14, min_age_days=10, as_of=today
        )
        # Nearest older snapshot for chronic missing (any prior day)
        _, past_any = _class_point_on_or_before(
            snapshots, course_name, today.fromordinal(today.toordinal() - 1), as_of=today
        )

        delta_7 = _pct_delta(pct, past_7)
        delta_14 = _pct_delta(pct, past_14)

        ref_missing = past_7 or past_any or {}
        past_missing = set(ref_missing.get("missing_names") or [])
        now_missing = set(missing_names)
        chronic = sorted(past_missing & now_missing)
        resolved = sorted(past_missing - now_missing)
        # Newly flagged since the most recent prior snapshot (no prior snapshot -> nothing is "new")
        last_seen = set((past_any or {}).get("missing_names") or []) if past_any else None
        newly_missing = sorted(now_missing - last_seen) if last_seen is not None else []

        # Full series for span delta; downsampled series for UI sparklines.
        # Skip phantom 0% placeholders so first posted score is not a +95 jump.
        full_hist = []
        for snap in snapshots:
            cls = (snap.get("classes") or {}).get(course_name)
            if cls is None or cls.get("pct") is None:
                continue
            if _is_phantom_history_point(cls):
                continue
            full_hist.append({"date": snap.get("date"), "pct": cls.get("pct")})
        if pct is not None:
            today_str = today.strftime("%Y-%m-%d")
            if not full_hist:
                full_hist.append({"date": today_str, "pct": pct})
            elif full_hist[-1].get("date") == today_str:
                full_hist[-1] = {"date": today_str, "pct": pct}
            elif full_hist[-1].get("pct") != pct:
                full_hist.append({"date": today_str, "pct": pct})

        pct_history = downsample_pct_history(full_hist, PCT_HISTORY_UI_POINTS)

        delta_span = None
        span_window = None
        if len(full_hist) >= 2 and pct is not None:
            oldest_pct = full_hist[0].get("pct")
            oldest_date = _parse_iso_date(full_hist[0].get("date"))
            if oldest_pct is not None and oldest_date:
                age = (today - oldest_date).days
                if age >= 14:
                    delta_span = round(pct - oldest_pct, 1)
                    span_window = f"{age}d"

        label = trend_label_from_delta(
            delta_7 if delta_7 is not None else (
                delta_14 if delta_14 is not None else delta_span
            )
        )

        classes_ctx[course_name] = {
            "pct_now": pct,
            "pct_7d_ago": (past_7 or {}).get("pct"),
            "pct_14d_ago": (past_14 or {}).get("pct"),
            "delta_7d": delta_7,
            "delta_14d": delta_14,
            "delta_span": delta_span,
            "span_window": span_window,
            "missing_count_now": len(missing_names),
            "missing_count_7d_ago": (past_7 or {}).get("missing_count"),
            "chronic_missing": chronic[:HISTORY_MISSING_NAMES_CAP],
            "resolved_missing": resolved[:HISTORY_MISSING_NAMES_CAP],
            "newly_missing": newly_missing[:HISTORY_MISSING_NAMES_CAP],
            "trend_label": label,
            "pct_history": pct_history,
        }

        delta_for_mover = None
        mover_window = None
        for candidate, window in (
            (delta_7, "7d"),
            (delta_14, "14d"),
            (delta_span, span_window or "term"),
        ):
            if candidate is not None and abs(candidate) >= TREND_DELTA_THRESHOLD:
                delta_for_mover = candidate
                mover_window = window
                break
        if delta_for_mover is not None:
            movers.append({
                "class_name": course_name,
                "delta": delta_for_mover,
                "window": mover_window,
                "pct_now": pct,
            })

    movers.sort(key=lambda m: abs(m["delta"]), reverse=True)

    return {
        "history_span_days": span,
        "snapshot_count": len(snapshots),
        "classes": classes_ctx,
        "movers": movers[:6],
    }


def attach_ui_trend_fields(student_data, history_context, aeries_series_by_class=None):
    """Write slim trend fields onto student payload for the static dashboard."""
    aeries_series_by_class = aeries_series_by_class or {}
    classes_ctx = history_context.get("classes") or {}

    trend_summary = []
    for m in history_context.get("movers") or []:
        trend_summary.append({
            "class_name": m["class_name"],
            "delta": m["delta"],
            "window": m.get("window", "7d"),
            "pct_now": m.get("pct_now"),
            "direction": "up" if m["delta"] > 0 else "down",
        })
    # Fill remaining strip slots with next-largest measurable deltas
    if len(trend_summary) < 4:
        already = {t["class_name"] for t in trend_summary}
        scored = []
        for name, ctx in classes_ctx.items():
            if name in already:
                continue
            d = ctx.get("delta_7d")
            window = "7d"
            if d is None or d == 0:
                d14 = ctx.get("delta_14d")
                if d14 is not None and d14 != 0:
                    d, window = d14, "14d"
                elif ctx.get("delta_span") is not None:
                    d = ctx.get("delta_span")
                    window = ctx.get("span_window") or "term"
            if d is None or d == 0:
                continue
            scored.append((abs(d), name, d, window, ctx.get("pct_now")))
        scored.sort(reverse=True)
        for _, name, d, window, pct_now in scored:
            if len(trend_summary) >= 4:
                break
            trend_summary.append({
                "class_name": name,
                "delta": d,
                "window": window,
                "pct_now": pct_now,
                "direction": "up" if d > 0 else ("down" if d < 0 else "same"),
            })

    student_data["trend_summary"] = trend_summary[:4]
    student_data["history_span_days"] = history_context.get("history_span_days", 0)

    # Attach per-class pct_history onto matching class meta for UI
    class_history = {}
    for name, ctx in classes_ctx.items():
        hist = list(ctx.get("pct_history") or [])
        aeries = aeries_series_by_class.get(name) or []
        # Prefer multi-day scrape history; fall back to denser Aeries series for sparklines
        if len(hist) < 2 and len(aeries) >= 2:
            hist = aeries[-PCT_HISTORY_UI_POINTS:]
        class_history[name] = {
            "pct_history": hist,
            "delta_7d": ctx.get("delta_7d"),
            "delta_14d": ctx.get("delta_14d"),
            "delta_span": ctx.get("delta_span"),
            "span_window": ctx.get("span_window"),
            "trend_label": ctx.get("trend_label"),
        }
    # Classes only present in Aeries series
    for name, series in aeries_series_by_class.items():
        if name not in class_history and series:
            class_history[name] = {
                "pct_history": series[-PCT_HISTORY_UI_POINTS:],
                "delta_7d": None,
                "delta_14d": None,
                "trend_label": "insufficient_history",
            }

    student_data["class_trends"] = class_history
    return student_data


_MISSING_LINK_RE = re.compile(r"(?:^|[?&])Missing=1(?:&|$)", re.I)
# One filtered-list request per class, and no more than a full schedule.
MAX_MISSING_LIST_FETCHES = 12


def _missing_html_soup(html):
    raw = str(html or "")
    soup = BeautifulSoup(raw, "html.parser")
    if soup.find("a") is None and "&lt;" in raw:
        soup = BeautifulSoup(unescape(raw), "html.parser")
    return soup


def _marked_missing_link(el):
    if _has_missing_assignment_class(el):
        return True
    if any(_has_missing_assignment_class(node) for node in el.find_all(True)):
        return True
    return any(_has_missing_assignment_class(node) for node in el.parents)


def missing_list_href(html):
    """Href of the Missing=1 list. A class token on the anchor, a child, or a parent counts.

    A Missing=1 href with no class token still counts. The host check rejects anything
    that is not this portal.
    """
    soup = _missing_html_soup(html)
    fallback = ""
    for el in soup.find_all("a"):
        href = (el.get("href") or "").strip()
        if not href or not _MISSING_LINK_RE.search(href):
            continue
        if _marked_missing_link(el):
            return href
        if not fallback:
            fallback = href
    return fallback


def _link_text_count(html):
    """Highest digit in a MissingAssignment element's text, or 0 when the text has none."""
    soup = _missing_html_soup(html)
    best = 0
    found = False
    for el in soup.find_all(True):
        if not _has_missing_assignment_class(el):
            continue
        match = re.search(r"\d+", el.get_text(" ", strip=True))
        if match:
            found = True
            best = max(best, int(match.group(0)))
    return best if found else 0


def _stored_missing_count(class_meta):
    try:
        return int((class_meta or {}).get("missing_count") or 0)
    except (TypeError, ValueError):
        return 0


def _row_has_real_score(row):
    if (row or {}).get("points_earned") is not None:
        return True
    raw = str((row or {}).get("score_raw") or "").strip()
    if not raw:
        return False
    return re.fullmatch(r"(?:MI|Missing)", raw, re.IGNORECASE) is None


def _assignment_number(row):
    return str((row or {}).get("number") or "").strip()


def _norm_title(row):
    return re.sub(r"\s+", " ", str((row or {}).get("description") or "").strip()).casefold()


def _name_due_key(row):
    name = _norm_title(row)
    due = str((row or {}).get("due_date") or "").strip()
    if not name:
        return None
    return (name, due)


def _unscored_missing_flags(assignments):
    return sum(
        1 for row in assignments or []
        if row.get("aeries_missing") and row.get("points_earned") is None
    )


def _flag_listed_missing(assignments, listed):
    by_number = {}
    by_name = {}
    for row in assignments or []:
        number = _assignment_number(row)
        if number:
            by_number.setdefault(number, []).append(row)
        key = _name_due_key(row)
        if key:
            by_name.setdefault(key, []).append(row)
    matched = []
    used = set()
    number_disagreed = False
    for item in listed or []:
        hit = None
        number = _assignment_number(item)
        listed_name = _norm_title(item)
        if number:
            for row in by_number.get(number, []):
                if id(row) in used:
                    continue
                if listed_name and listed_name == _norm_title(row):
                    hit = row
                    break
                number_disagreed = True
        if hit is None:
            key = _name_due_key(item)
            if key:
                for row in by_name.get(key, []):
                    if id(row) not in used:
                        hit = row
                        break
        if hit is None:
            continue
        used.add(id(hit))
        hit["aeries_missing"] = True
        matched.append(hit)
    return matched, number_disagreed


def _warn_missing_count(slot, flagged, expected):
    print(f"::warning::missing assignments for {slot}: flagged {flagged} of {expected}")


def _missing_list_url(href):
    url = urljoin(f"{BASE_URL}/student/", href)
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold()
    allowed = (urlsplit(BASE_URL).hostname or "").casefold()
    if parts.scheme not in ("http", "https") or host != allowed:
        return None
    return url


def _fetch_missing_rows(session, href):
    try:
        url = _missing_list_url(href)
    except ValueError:
        return None
    if not url:
        return None
    resp = session.get(url, allow_redirects=True, timeout=DEFAULT_HTTP_TIMEOUT)
    final = resp.url or ""
    if resp.status_code != 200 or "LoginParent" in final:
        return None
    return parse_assignment_rows(BeautifulSoup(resp.text or "", "html.parser"))


def apply_missing_flags(session, classes, groups, student_index=None):
    """Flag gradebook rows that are on the Missing=1 list.

    A stored count of 0 does not skip a class that has a MissingAssignment link.
    Every class on the schedule is checked. One numbers-only line per class,
    then one total for the student. Returns the per-class checks the work-doc
    read-back compares against. At most MAX_MISSING_LIST_FETCHES requests.
    """
    student_label = f"student {student_index}" if student_index else "student ?"
    rows = list(classes or [])
    fetches = 0
    cap_warned = False
    checks = []
    total_flagged = 0
    for class_meta in rows:
        class_meta = class_meta or {}
        stored = _stored_missing_count(class_meta)
        html = class_meta.get("missing_assignments")
        link_count = _link_text_count(html)
        aeries_count = max(stored, link_count)
        slot = class_log_position(class_meta, rows)
        matched_groups, _periods = match_class_groups(groups, class_meta, rows)
        assignments = []
        for group in matched_groups:
            assignments.extend(group.get("assignments") or [])
        href = missing_list_href(html)
        listed = None
        if href:
            if fetches < MAX_MISSING_LIST_FETCHES:
                fetches += 1
                try:
                    listed = _fetch_missing_rows(session, href)
                except (requests.RequestException, ScrapeError):
                    listed = None
            elif not cap_warned:
                cap_warned = True
                print(f"::warning::missing list fetch cap {MAX_MISSING_LIST_FETCHES}")
        listed_n = len(listed) if listed else 0
        too_long = listed is not None and aeries_count > 0 and len(listed) > aeries_count
        unfiltered = (
            listed is not None
            and aeries_count <= 0
            and any(_row_has_real_score(row) for row in listed)
        )
        flagged = 0
        if listed and not too_long and not unfiltered:
            matched, number_disagreed = _flag_listed_missing(assignments, listed)
            if number_disagreed:
                print(
                    f"::warning::missing assignments for {slot}: "
                    "a list number did not match the assignment name"
                )
            for row in matched:
                annotate_assignment_status(row)
            flagged = _unscored_missing_flags(assignments)
            if aeries_count > 0 and flagged != aeries_count:
                _warn_missing_count(slot, flagged, aeries_count)
        elif aeries_count > 0:
            flagged = _unscored_missing_flags(assignments)
            _warn_missing_count(slot, flagged, aeries_count)
        elif unfiltered:
            print(f"::warning::missing assignments for {slot}: listed page was not a missing list")
        total_flagged += flagged
        print(
            f"missing check: {student_label} {slot} "
            f"aeries_count={aeries_count} link_count={link_count} "
            f"listed={listed_n} flagged={flagged}"
        )
        checks.append({
            "slot": slot,
            "period": class_meta.get("period"),
            "course_key": course_match_key(class_meta.get("course_name")),
            "listed": listed_n,
            "flagged": flagged,
        })
    print(f"missing check: {student_label} total flagged={total_flagged}")
    return checks


def aeries_missing_count(class_meta):
    return max(
        _stored_missing_count(class_meta),
        _link_text_count((class_meta or {}).get("missing_assignments")),
    )


def _missing_bucket_count(items, period, course_key):
    want_period = _period_value(period)
    count = 0
    for item in items or []:
        if not isinstance(item, dict) or item.get("bucket") != "missing":
            continue
        item_period = _period_value(item.get("period"))
        if want_period is not None and item_period is not None:
            if item_period == want_period:
                count += 1
            continue
        if course_key and course_match_key(item.get("class_name")) == course_key:
            count += 1
    return count


def _checks_from_students(students):
    built = []
    for index, student in enumerate(students or [], start=1):
        if not isinstance(student, dict):
            continue
        classes = [row for row in (student.get("classes") or []) if isinstance(row, dict)]
        built.append({
            "student_index": index,
            "student_pos": index,
            "classes": [
                {
                    "slot": class_log_position(row, classes),
                    "period": row.get("period"),
                    "course_key": course_match_key(row.get("course_name")),
                    "listed": 0,
                }
                for row in classes
            ],
        })
    return built


def log_missing_readback(token, students, checks=None):
    """GET the work doc just written and log missing-bucket counts by position.

    A class whose list had rows but whose read-back bucket is empty warns.
    The lines carry positions and counts only.
    """
    try:
        remote = family_request("GET", WORK_DOC_PATH, token)
    except Exception as exc:
        print(f"::warning::missing readback failed ({type(exc).__name__})")
        return
    doc = remote.get("doc") if isinstance(remote, dict) and isinstance(remote.get("doc"), dict) else {}
    remote_students = doc.get("students") if isinstance(doc.get("students"), list) else []
    if checks is None:
        checks = _checks_from_students(students)
    for check in checks or []:
        if not isinstance(check, dict):
            continue
        student_index = check.get("student_index")
        label = f"student {student_index}" if student_index else "student ?"
        pos = check.get("student_pos")
        entry = None
        if isinstance(pos, int) and 1 <= pos <= len(remote_students):
            entry = remote_students[pos - 1]
        raw_items = entry.get("items") if isinstance(entry, dict) else []
        items = raw_items if isinstance(raw_items, list) else []
        flagged_total = 0
        for cls in check.get("classes") or []:
            if not isinstance(cls, dict):
                continue
            slot = cls.get("slot") or "class"
            bucket = _missing_bucket_count(items, cls.get("period"), cls.get("course_key"))
            print(f"missing readback: {label} {slot} bucket={bucket}")
            try:
                listed = int(cls.get("listed") or 0)
            except (TypeError, ValueError):
                listed = 0
            try:
                flagged_total += int(cls.get("flagged") or 0)
            except (TypeError, ValueError):
                pass
            if listed > 0 and bucket == 0:
                print(f"::warning::missing readback: {label} {slot} listed={listed} bucket=0")
        bucket_total = sum(
            1 for item in items
            if isinstance(item, dict) and item.get("bucket") == "missing"
        )
        print(f"missing readback: {label} total bucket={bucket_total}")
        if flagged_total > bucket_total:
            print(
                f"::warning::missing readback: {label} "
                f"flagged={flagged_total} bucket={bucket_total}"
            )


def is_past_due_ungraded(assignment, today):
    due = parse_due_date(assignment.get("due_date"))
    if not due or due >= today:
        return False
    if assignment_has_score_mark(assignment):
        return False
    return assignment.get("points_earned") is None


def assignment_turned_in(assignment):
    """Aeries stamps Date Completed when work was handed in (often in class)."""
    return bool(str((assignment or {}).get("date_completed") or "").strip())


def select_missing_assignments(assignments, class_meta, today):
    """Missing is only a gradebook-row flag (MI / MissingAssignment).

    The ClassSummary widget often counts unscored past-due work as “missing”
    even when the teacher has not marked the row missing. Those rows are
    pending_grade (awaiting a score). Filling from the widget count is what
    turned blank LT4 projects into a red Missing list and a tonight to-do.
    """
    flagged = [
        a for a in assignments
        if a.get("aeries_missing") and a.get("points_earned") is None
    ]
    flagged.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min)
    return flagged


def is_missing_assignment(assignment, today, class_meta=None):
    """Compatibility wrapper; prefer select_missing_assignments for class context."""
    if class_meta is None:
        return False
    return assignment in select_missing_assignments([assignment], class_meta, today)


def assignments_for_period(student_data, period):
    return assignments_for_class(student_data, {"period": period, "course_name": ""})


def build_category_breakdown(assignments, totals=None):
    """Per-category assignment facts. NOT a class grade.

    Equal-average of assignment % is stored as assignment_avg_pct only.
    Footer weights and the counted rebuild live on counted_insight.
    """
    buckets = {}
    for a in assignments or []:
        if a.get("points_earned") is None or a.get("percentage") is None:
            continue
        if score_status_code(a.get("score_raw")):
            continue
        cat = (a.get("category") or "Other").strip() or "Other"
        buckets.setdefault(cat, []).append(a["percentage"])

    weights = category_weight_map(totals)
    footer_by_name = {}
    for cat in (totals or {}).get("categories") or []:
        footer_by_name[_norm_course_name(cat.get("name"))] = cat

    breakdown = {}
    for cat, pcts in buckets.items():
        footer = footer_by_name.get(_norm_course_name(cat)) or {}
        weight = lookup_category_weight(cat, weights)
        breakdown[cat] = {
            "assignment_avg_pct": round(sum(pcts) / len(pcts), 1),
            "count": len(pcts),
            "weight_pct": weight,
            "footer_perc": footer.get("perc"),
            "counts": weight not in (0,) and not footer.get("empty"),
            "not_a_class_grade": True,
        }
    # Include footer-only categories (empty 0/0, 0% weight) so the full mix is visible
    for cat in (totals or {}).get("categories") or []:
        name = (cat.get("name") or "").strip()
        if not name or name in breakdown or _TOTAL_ROW_RE.match(name):
            continue
        breakdown[name] = {
            "assignment_avg_pct": None,
            "count": 0,
            "weight_pct": cat.get("weight_pct"),
            "footer_perc": cat.get("perc"),
            "counts": bool(cat.get("weight_pct") not in (None, 0) and not cat.get("empty")),
            "empty": bool(cat.get("empty")),
            "not_a_class_grade": True,
        }
    return breakdown


def is_assessment_category(category):
    c = (category or "").lower()
    return any(k in c for k in ("assess", "test", "quiz", "exam", "unit"))


def compute_score_trajectory(assignments):
    """Compare avg of last 3 graded scores vs prior 3."""
    graded = [
        a for a in assignments
        if a.get("points_earned") is not None and a.get("percentage") is not None
    ]
    graded.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min)

    if len(graded) < 4:
        return "insufficient_data"

    recent = [a["percentage"] for a in graded[-3:]]
    prior = [a["percentage"] for a in graded[-6:-3]] if len(graded) >= 6 else [a["percentage"] for a in graded[:-3]]

    if not prior:
        return "insufficient_data"

    recent_avg = sum(recent) / len(recent)
    prior_avg = sum(prior) / len(prior)
    diff = recent_avg - prior_avg

    if diff >= 5:
        return "improving"
    if diff <= -5:
        return "slipping"
    return "flat"


def detect_performance_pattern(grade_pct, missing_count, category_breakdown, score_trajectory):
    """Rule-based tag for one class."""
    has_missing = missing_count > 0
    low_grade = grade_pct is not None and grade_pct < 80
    strong_grade = grade_pct is not None and grade_pct >= 90 and not has_missing

    assessment_avgs = []
    other_avgs = []
    for cat, info in (category_breakdown or {}).items():
        avg = info.get("assignment_avg_pct")
        if avg is None:
            avg = info.get("avg_pct")
        if avg is None:
            continue
        if is_assessment_category(cat):
            assessment_avgs.append(avg)
        else:
            other_avgs.append(avg)

    test_weakness = False
    if assessment_avgs and other_avgs:
        assess_avg = sum(assessment_avgs) / len(assessment_avgs)
        other_avg = sum(other_avgs) / len(other_avgs)
        if assess_avg < 75 and other_avg >= 80:
            test_weakness = True
        elif other_avg - assess_avg >= 12:
            test_weakness = True

    if strong_grade and score_trajectory != "slipping":
        return "on_track"
    if not low_grade and has_missing:
        return "completion_gap"
    if low_grade and has_missing:
        return "both"
    if test_weakness:
        return "test_weakness"
    if low_grade:
        return "low_performance"
    if score_trajectory == "slipping":
        return "slipping_trend"
    return "mixed"


def extract_grade_mix_flags(counted_insight, min_high_weight=20):
    """Empty high-weight buckets and 0% categories for grade-mix WHY facts."""
    empty_high = []
    zero_weight = []
    for cat in (counted_insight or {}).get("categories") or []:
        try:
            weight = float(cat["weight_pct"]) if cat.get("weight_pct") is not None else None
        except (TypeError, ValueError):
            weight = None
        if cat.get("empty") and weight not in (None, 0) and weight >= min_high_weight:
            empty_high.append({
                "name": cat.get("name"),
                "weight_pct": weight,
                "reason": cat.get("reason") or "empty_0_0",
            })
        if cat.get("reason") == "zero_weight" or weight == 0:
            zero_weight.append({
                "name": cat.get("name"),
                "weight_pct": 0 if weight is None else weight,
            })
    return empty_high, zero_weight


def infer_urgency_from_analytics(grade_pct, missing_count, trend, performance_pattern):
    if grade_pct is None:
        if missing_count > 0:
            return "watch", "missing_backlog"
        return "ok", "on_track"

    if grade_pct >= 90 and missing_count == 0 and performance_pattern == "on_track":
        return "strong", "on_track"
    if grade_pct >= 80 and missing_count == 0 and performance_pattern not in ("slipping_trend", "low_performance"):
        return "ok", "on_track"
    if grade_pct >= 80 and missing_count > 0:
        return "watch", "missing_backlog"
    if grade_pct < 80 and missing_count > 0:
        return "critical", "both"
    if grade_pct < 70:
        return "critical", "low_grade"
    if grade_pct < 80:
        return "critical", "low_grade"
    if trend and trend.get("direction") == "down":
        return "watch", "slipping_trend"
    return "ok", "on_track"


def _as_calendar_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _short_month_day(due):
    due_d = _as_calendar_date(due) or due
    return f"{due_d.strftime('%b')} {due_d.day}"


def _weekday_and_date(due):
    due_d = _as_calendar_date(due) or due
    return f"{due_d.strftime('%a')} {_short_month_day(due_d)}"


def _format_score_pair(earned, possible):
    def _fmt(n):
        if isinstance(n, float) and n.is_integer():
            return str(int(n))
        return f"{n:g}"

    return f"{_fmt(earned)}/{_fmt(possible)}"


def assignment_due_state(assignment, today, kind=None, is_missing=False):
    """today / upcoming / overdue / completed / pending — never weekday-only."""
    due = parse_due_date(assignment.get("due_date"))
    if not due:
        return None
    today_d = _as_calendar_date(today)
    due_d = _as_calendar_date(due)
    if today_d is None or due_d is None:
        return None
    days = (due_d - today_d).days
    scored = assignment_has_score_mark(assignment)
    missing = bool(
        is_missing
        or kind == "missing"
        or (assignment.get("aeries_missing") and not scored)
    )
    if scored:
        return "completed"
    if days == 0:
        return "today"
    if days > 0:
        return "upcoming"
    if missing:
        return "overdue"
    return "pending"


def assignment_due_label(assignment, today, kind=None, is_missing=False):
    """Parent-facing due copy. Never weekday-only ('due Tue')."""
    due = parse_due_date(assignment.get("due_date"))
    if not due:
        return None
    state = assignment_due_state(assignment, today, kind=kind, is_missing=is_missing)
    date_part = _short_month_day(due)
    weekday_date = _weekday_and_date(due)
    if state == "today":
        return "due today"
    if state == "upcoming":
        return f"due {weekday_date}"
    if state == "completed":
        earned = assignment.get("points_earned")
        possible = assignment.get("points_possible")
        if earned is not None and possible is not None:
            return _format_score_pair(earned, possible)
        pct = assignment.get("percentage")
        if pct is not None:
            return f"{pct:g}%"
        raw = str(assignment.get("score_raw") or "").strip()
        if raw:
            return raw
        return f"completed {date_part}"
    if state == "overdue":
        return f"overdue {date_part}"
    if state == "pending":
        cr = assignment.get("classroom") or {}
        turned = assignment_turned_in(assignment) or (
            isinstance(cr, dict) and cr.get("state") in ("TURNED_IN", "RETURNED")
        )
        if turned:
            return "Turned in · waiting on a grade"
        return f"Waiting on a grade · was due {weekday_date}"
    return None


def format_assignment_entry(assignment, today, kind):
    due = parse_due_date(assignment.get("due_date"))
    is_missing = kind == "missing"
    entry = {
        "name": assignment.get("description", ""),
        "category": assignment.get("category", ""),
        "due_date": assignment.get("due_date", ""),
        "points_possible": assignment.get("points_possible"),
    }
    state = assignment_due_state(assignment, today, kind=kind, is_missing=is_missing)
    label = assignment_due_label(assignment, today, kind=kind, is_missing=is_missing)
    if state:
        entry["due_state"] = state
    if label:
        entry["due_label"] = label
    if due:
        entry["due_weekday"] = due.strftime("%a")
        if kind == "missing":
            entry["days_overdue"] = (today - due).days
        elif kind == "upcoming":
            entry["days_until_due"] = (due - today).days
        elif kind == "pending":
            days_past = (today - due).days
            entry["days_past_due"] = days_past
            if days_past >= STALE_AWAITING_DAYS:
                entry["stale"] = True
    if assignment_turned_in(assignment):
        entry["turned_in"] = True
    if assignment.get("aeries_missing"):
        entry["aeries_missing"] = True
    if kind == "recent":
        entry["points_earned"] = assignment.get("points_earned")
        entry["percentage"] = assignment.get("percentage")
        if assignment.get("score_raw"):
            entry["score_raw"] = assignment.get("score_raw")
    if assignment.get("status"):
        entry["status"] = assignment.get("status")
        entry["status_label"] = assignment.get("status_label")
    teacher_comment = (assignment.get("comment") or "").strip()
    if teacher_comment:
        entry["teacher_comment"] = teacher_comment
    documents = (assignment.get("documents") or "").strip()
    if documents:
        entry["documents"] = documents
    if assignment.get("source") == "classroom":
        entry["source"] = "classroom"
    cr = assignment.get("classroom")
    if isinstance(cr, dict):
        compact = {}
        if cr.get("state") in ("TURNED_IN", "RETURNED"):
            entry["turned_in_classroom"] = True
        if cr.get("state_label"):
            compact["state_label"] = cr["state_label"]
        if cr.get("late"):
            compact["late"] = True
        if cr.get("turned_in_on"):
            compact["turned_in_on"] = cr["turned_in_on"]
        if cr.get("instructions"):
            compact["instructions"] = cr["instructions"][:300]
        if cr.get("link"):
            compact["link"] = cr["link"]
        if cr.get("state"):
            compact["state"] = cr["state"]
        if compact:
            entry["classroom"] = compact
    return entry


def analyze_class(class_meta, assignments, today):
    mark = class_meta.get("mark") or ""
    if class_has_real_grade(class_meta, assignments):
        grade_pct = safe_float(class_meta.get("percent"))
    else:
        grade_pct = None
        mark = ""

    missing = select_missing_assignments(assignments, class_meta, today)
    missing_ids = {id(a) for a in missing}
    pending_grade = [
        a for a in assignments
        if is_past_due_ungraded(a, today) and id(a) not in missing_ids
    ]
    pending_grade.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min)

    recoverable_points = sum(
        a.get("points_possible") or 0 for a in missing
    )

    recent = []
    upcoming = []
    for a in assignments:
        due = parse_due_date(a.get("due_date"))
        if not due:
            continue
        days_diff = (due - today).days
        if a.get("points_earned") is not None and days_diff >= -14:
            recent.append(a)
        elif 0 <= days_diff <= 14 and not assignment_has_score_mark(a):
            upcoming.append(a)

    recent.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min, reverse=True)
    upcoming.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min)

    totals = class_meta.get("gradebook_totals")
    counted_insight = class_meta.get("counted_insight")
    category_breakdown = build_category_breakdown(assignments, totals)
    score_trajectory = compute_score_trajectory(assignments)
    trend = parse_trend_html(class_meta.get("trend", ""))
    performance_pattern = detect_performance_pattern(
        grade_pct, len(missing), category_breakdown, score_trajectory
    )
    urgency, issue_type = infer_urgency_from_analytics(
        grade_pct, len(missing), trend, performance_pattern
    )
    due_today = [
        a for a in upcoming
        if parse_due_date(a.get("due_date"))
        and (parse_due_date(a.get("due_date")).date() - today.date()).days == 0
        and not assignment_turned_in(a)
    ]
    if due_today and urgency in ("ok", "strong"):
        urgency, issue_type = "watch", "due_today"

    overdue_days = []
    for a in missing:
        due = parse_due_date(a.get("due_date"))
        if due:
            overdue_days.append((today - due).days)
    oldest_missing_days = max(overdue_days) if overdue_days else None
    median_missing_days = None
    if overdue_days:
        ordered = sorted(overdue_days)
        mid = len(ordered) // 2
        median_missing_days = (
            ordered[mid]
            if len(ordered) % 2
            else round((ordered[mid - 1] + ordered[mid]) / 2)
        )

    phantom_zero = is_phantom_zero_grade(class_meta, assignments)
    empty_high, zero_weight = extract_grade_mix_flags(counted_insight)
    posted_vs_counted = {
        "posted_pct": grade_pct,
        "posted_mark": mark,
        "rebuild_pct": (counted_insight or {}).get("rebuild_pct"),
        "matches_posted": False if phantom_zero else (counted_insight or {}).get("matches_posted"),
        "official_is_posted": (not phantom_zero) and grade_pct is not None,
        "phantom_zero": phantom_zero,
    }

    return {
        "period": class_meta.get("period"),
        "course_name": class_meta.get("course_name", ""),
        "teacher": class_meta.get("teacher", ""),
        "current_grade_pct": grade_pct,
        "current_grade_mark": mark,
        "current_grade_source": "aeries_class_summary",
        "phantom_zero": phantom_zero,
        "posted_vs_counted": posted_vs_counted,
        "empty_high_weight_categories": empty_high,
        "zero_weight_categories": zero_weight,
        "trend": trend,
        "missing_assignments": [
            format_assignment_entry(a, today, "missing") for a in missing
        ],
        "pending_grade": [
            format_assignment_entry(a, today, "pending") for a in pending_grade[:8]
        ],
        "awaiting_count": len(pending_grade),
        "stale_awaiting_count": sum(
            1 for a in pending_grade
            if (parse_due_date(a.get("due_date")) is not None
                and (today - parse_due_date(a.get("due_date"))).days >= STALE_AWAITING_DAYS)
        ),
        "recoverable_points": round(recoverable_points, 1),
        "oldest_missing_days": oldest_missing_days,
        "median_missing_days": median_missing_days,
        "category_breakdown": category_breakdown,
        "counted_insight": counted_insight,
        "recent_scores": [
            format_assignment_entry(a, today, "recent") for a in recent[:8]
        ],
        "upcoming": [
            format_assignment_entry(a, today, "upcoming") for a in upcoming[:8]
        ],
        "performance_pattern": performance_pattern,
        "score_trajectory": score_trajectory,
        "suggested_urgency": urgency,
        "issue_type": issue_type,
    }


def attach_classroom_export(student_data, export, today=None):
    """Fold one student's Classroom export into their scraped data (no-op without an export)."""
    if not export:
        return None
    today = today or pacific_today_dt()
    try:
        return classroom.attach_classroom(student_data, export, today, assignments_for_class)
    except Exception as e:  # noqa: BLE001 - Classroom must never break the Aeries scrape
        print(f"  Classroom: could not attach export ({type(e).__name__})")
        return None


def attach_classroom_to_analysis(analyzed, student_data, class_meta, assignments, today):
    """Add Classroom facts to one class's analytics and let due-soon Classroom-only work
    into the tonight plan, tagged source=classroom so nobody mistakes it for Aeries."""
    context = classroom.class_context(student_data, class_meta, today, assignments=assignments)
    if not context:
        return analyzed
    extra = []
    for pseudo in classroom.pseudo_assignments(context):
        due = parse_due_date(pseudo.get("due_date"))
        if not due:
            continue
        days = (due - today).days
        if 0 <= days <= 14:
            extra.append(format_assignment_entry(pseudo, today, "upcoming"))
    if extra:
        merged = list(analyzed.get("upcoming") or []) + extra
        merged.sort(key=lambda e: parse_due_date(e.get("due_date")) or datetime.max)
        analyzed["upcoming"] = merged[:10]
        due_today = [e for e in extra if e.get("days_until_due") == 0]
        if due_today and analyzed.get("suggested_urgency") in ("ok", "strong"):
            analyzed["suggested_urgency"], analyzed["issue_type"] = "watch", "due_today"
    return analyzed


def build_class_analytics(student_data, history_context=None):
    """Pre-compute per-class facts for the tonight plan and the dashboard view."""
    today = pacific_today_dt()
    student_name = student_data.get("name", "Student")
    class_analytics = []
    history_context = history_context or {}
    hist_classes = history_context.get("classes") or {}

    for class_meta in student_data.get("classes", []):
        period = class_meta.get("period")
        assignments = assignments_for_class(student_data, class_meta)
        # Skip empty schedule rows; keep ungraded classes that already have posted work
        if not class_has_real_grade(class_meta, assignments) and not assignments:
            continue
        analyzed = analyze_class(class_meta, assignments, today)
        attach_classroom_to_analysis(analyzed, student_data, class_meta, assignments, today)
        # Fold multi-day history onto each class
        h = hist_classes.get(analyzed["course_name"]) or {}
        if h:
            analyzed["history"] = {
                "delta_7d": h.get("delta_7d"),
                "delta_14d": h.get("delta_14d"),
                "pct_7d_ago": h.get("pct_7d_ago"),
                "pct_14d_ago": h.get("pct_14d_ago"),
                "trend_label": h.get("trend_label"),
                "chronic_missing": h.get("chronic_missing") or [],
                "resolved_missing": h.get("resolved_missing") or [],
                "missing_count_7d_ago": h.get("missing_count_7d_ago"),
            }
        class_analytics.append(analyzed)

    total_recoverable = sum(c.get("recoverable_points", 0) for c in class_analytics)
    missing_class_count = sum(1 for c in class_analytics if c.get("missing_assignments"))
    low_grade_count = sum(
        1 for c in class_analytics
        if c.get("current_grade_pct") is not None and c["current_grade_pct"] < 80
    )

    if missing_class_count >= 2:
        dominant_theme = (
            f"missing_work_backlog in {missing_class_count} of "
            f"{len(class_analytics)} graded classes"
        )
    elif low_grade_count >= 2:
        dominant_theme = f"low_grades in {low_grade_count} classes"
    elif any(c.get("performance_pattern") == "test_weakness" for c in class_analytics):
        dominant_theme = "assessment_scores lagging behind other work"
    else:
        dominant_theme = "mixed or stable performance"

    wins = []
    for c in class_analytics:
        h = c.get("history") or {}
        if h.get("trend_label") == "improving" and h.get("delta_7d") is not None:
            wins.append({
                "class_name": c["course_name"],
                "grade": f"{c.get('current_grade_mark') or ''} {c['current_grade_pct']}%".strip(),
                "note": f"up {h['delta_7d']} pts vs ~1 week ago",
            })
        elif (
            c.get("current_grade_pct") is not None
            and c["current_grade_pct"] >= 85
            and not c.get("missing_assignments")
            and c.get("score_trajectory") != "slipping"
        ):
            wins.append({
                "class_name": c["course_name"],
                "grade": f"{c.get('current_grade_mark') or ''} {c['current_grade_pct']}%".strip(),
                "note": "no missing work, stable or improving",
            })

    tonight_plan = build_tonight_plan(class_analytics)

    urgency_rank = {"critical": 0, "watch": 1, "ok": 2, "strong": 3}
    classes_needing_focus = sorted(
        [
            {
                "class_name": c["course_name"],
                "urgency": c["suggested_urgency"],
                "issue_type": c["issue_type"],
                "recoverable_points": c.get("recoverable_points", 0),
            }
            for c in class_analytics
            if c["suggested_urgency"] in ("critical", "watch")
        ],
        key=lambda x: (
            urgency_rank.get(x["urgency"], 2),
            -x.get("recoverable_points", 0),
        ),
    )

    scheduled = sum(
        1
        for c in student_data.get("classes") or []
        if (c.get("course_name") or "").strip()
    )
    result = {
        "student_name": student_name,
        "date": today.strftime("%A, %B %d, %Y"),
        "timezone": "America/Los_Angeles",
        "as_of": pacific_today().isoformat(),
        "coverage": {
            "scheduled_classes": scheduled,
            "classes_with_portal_work": len(class_analytics),
        },
        "dominant_theme": dominant_theme,
        "total_recoverable_pts": round(total_recoverable, 1),
        "tonight_plan": tonight_plan,
        "classes_needing_focus": classes_needing_focus,
        "wins_hints": wins[:3],
        "classes": class_analytics,
        "data_scope": (
            "Aeries parent portal only — current grades, posted missing work, "
            "scored assignments, and short portal forecasts. Not a full picture of "
            "work done offline or not yet graded."
        ),
    }
    if student_data.get("classroom"):
        result["data_scope"] += (
            " Plus a nightly Google Classroom export (classroom fields): what each "
            "assignment asks, Classroom turn-in state, and work posted in Classroom "
            "that has not reached Aeries yet."
        )
        result["classroom_captured_at"] = (student_data["classroom"].get("captured_at") or "")
    if history_context:
        result["history_meta"] = {
            "history_span_days": history_context.get("history_span_days", 0),
            "snapshot_count": history_context.get("snapshot_count", 0),
            "movers": history_context.get("movers") or [],
        }
    return result


def build_tonight_plan(class_analytics, limit=3):
    """Heads-up list: due today, then Aeries-confirmed missing, then due tomorrow.

    Never pending_grade, and never anything Aeries shows as turned in — most of the
    kids' work happens in class, so a blank score is not a to-do.
    """
    items = []
    seen = set()

    def add(course, assignment, reason):
        name = (assignment.get("name") or "").strip()
        # Handed in per Aeries or per Classroom is never a to-do; the Classroom
        # panel flags "turned in but Aeries still shows missing" for the parent.
        if (
            not name
            or not course
            or assignment.get("turned_in")
            or assignment.get("turned_in_classroom")
            or assignment_has_score_mark(assignment)
        ):
            return
        cr = assignment.get("classroom") or {}
        item_id = str(assignment.get("number") or assignment.get("id") or (cr.get("id") if isinstance(cr, dict) else "") or "").strip()
        key = (_norm_course_name(course), name.lower(), str(assignment.get("due_date") or "").strip(), item_id)
        if key in seen:
            return
        seen.add(key)
        item = {
            "name": name,
            "class_name": course,
            "reason": reason,
            "due_date": assignment.get("due_date") or "",
        }
        if assignment.get("source") == "classroom":
            item["source"] = "classroom"
        items.append(item)

    def add_upcoming(days, reason):
        for c in class_analytics or []:
            course = (c.get("course_name") or "").strip()
            for a in c.get("upcoming") or []:
                if a.get("days_until_due") == days:
                    add(course, a, reason)
                    if len(items) >= limit:
                        return

    add_upcoming(0, "due_today")

    if len(items) < limit:
        for c in class_analytics or []:
            course = (c.get("course_name") or "").strip()
            for a in c.get("missing_assignments") or []:
                add(course, a, "missing")
                if len(items) >= limit:
                    break
            if len(items) >= limit:
                break

    if len(items) < limit:
        add_upcoming(1, "due_tomorrow")

    items = items[:limit]
    label = "; ".join(f"{i['name']} ({i['class_name']})" for i in items)
    return {"items": items, "label": label}


def _view_assignment(assignment, today, kind):
    """Fields the page and the glance cards render.

    Replaces the raw gradebook row instead of copying it. The old copy carried
    every portal column plus the full Classroom stamp into `view`, which is the
    field that grew past the cap. Instructions, excerpt, and description stay
    so the class sheet and the work card show the same text.
    """
    formatted = format_assignment_entry(assignment, today, kind)
    formatted["description"] = (
        (assignment or {}).get("description")
        or formatted.get("name")
        or ""
    )
    if (assignment or {}).get("number") not in (None, ""):
        formatted["number"] = assignment["number"]
    if (assignment or {}).get("comment"):
        formatted["comment"] = assignment["comment"]
    if (assignment or {}).get("extra_credit"):
        formatted["extra_credit"] = True
    if (assignment or {}).get("date_completed"):
        formatted["date_completed"] = assignment["date_completed"]
    cr = (assignment or {}).get("classroom")
    if isinstance(cr, dict):
        stamp = dict(formatted.get("classroom") or {})
        for key in ("state", "state_label", "late", "turned_in_on", "link",
                    "instructions", "description", "excerpt"):
            value = cr.get(key)
            if value not in (None, "", [], False):
                stamp[key] = value
        if stamp:
            formatted["classroom"] = stamp
    return formatted


def _urgency_reason(analyzed):
    missing_n = len(analyzed.get("missing_assignments") or [])
    mark = analyzed.get("current_grade_mark") or ""
    pct = analyzed.get("current_grade_pct")
    urgency = analyzed.get("suggested_urgency") or "ok"
    if pct is None and not mark:
        return f"{missing_n} missing" if missing_n else "No grade yet"
    pct_s = f"{round(pct)}%" if pct is not None else ""
    awaiting_n = analyzed.get("awaiting_count") or 0
    if missing_n == 0 and awaiting_n:
        posted = f"{mark} {pct_s}".strip() or "Posted grade"
        return f"Posted {posted} · {awaiting_n} waiting on a grade"
    if urgency == "watch":
        return f"{mark} {pct_s} · {missing_n} missing".strip()
    if urgency == "critical":
        return f"At risk · {missing_n} missing" if missing_n else "Needs improvement"
    if urgency == "strong":
        return "On track"
    return ""


def build_student_view(student_data, history_context=None):
    """Ready-to-render payload so the dashboard does not re-implement scrape rules."""
    today = pacific_today_dt()
    history_context = history_context or {}
    analytics = build_class_analytics(student_data, history_context=history_context)
    tonight = analytics.get("tonight_plan") or {}
    trends = student_data.get("class_trends") or {}
    analyzed_by = {
        (c.get("period"), _norm_course_name(c.get("course_name"))): c
        for c in analytics.get("classes") or []
    }

    classes_out = []
    for class_meta in student_data.get("classes") or []:
        name = (class_meta.get("course_name") or "").strip()
        if not name:
            continue
        assignments = assignments_for_class(student_data, class_meta)
        analyzed = analyzed_by.get(
            (class_meta.get("period"), _norm_course_name(name))
        )
        if analyzed is None:
            analyzed = analyze_class(class_meta, assignments, today)

        missing = select_missing_assignments(assignments, class_meta, today)
        missing_ids = {id(a) for a in missing}
        awaiting = [
            a for a in assignments
            if is_past_due_ungraded(a, today) and id(a) not in missing_ids
        ]
        awaiting_ids = {id(a) for a in awaiting}
        awaiting.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min)
        hist_cls = (history_context.get("classes") or {}).get(name) or {}
        upcoming = []
        recent = []
        for assignment in assignments:
            due = parse_due_date(assignment.get("due_date"))
            if not due:
                continue
            days_diff = (due - today).days
            if assignment.get("points_earned") is not None and days_diff >= -14:
                recent.append(assignment)
            elif 0 <= days_diff <= 14 and not assignment_has_score_mark(assignment):
                upcoming.append(assignment)
        upcoming_ids = {id(a) for a in upcoming}

        cr_context = classroom.class_context(
            student_data, class_meta, today, assignments=assignments
        )
        upcoming_keys = {
            (
                (a.get("description") or a.get("name") or "").strip().lower(),
                str(a.get("due_date") or "").strip(),
                str(a.get("number") or a.get("id") or ((a.get("classroom") or {}).get("id") if isinstance(a.get("classroom"), dict) else "") or "").strip(),
            )
            for a in upcoming
        }
        for pseudo in classroom.pseudo_assignments(cr_context):
            due = parse_due_date(pseudo.get("due_date"))
            if not due:
                continue
            days_diff = (due - today).days
            if 0 <= days_diff <= 14:
                pkey = (
                    (pseudo.get("description") or pseudo.get("name") or "").strip().lower(),
                    str(pseudo.get("due_date") or "").strip(),
                    str(((pseudo.get("classroom") or {}).get("id") if isinstance(pseudo.get("classroom"), dict) else "") or "").strip(),
                )
                if pkey not in upcoming_keys:
                    upcoming_keys.add(pkey)
                    upcoming.append(pseudo)

        recent.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min, reverse=True)
        upcoming.sort(key=lambda a: parse_due_date(a.get("due_date")) or datetime.min)

        def _assignment_bucket(a):
            aid = id(a)
            if aid in missing_ids:
                return "missing"
            if aid in awaiting_ids:
                return "pending"
            if aid in upcoming_ids:
                return "upcoming"
            if not assignment_has_score_mark(a):
                due = parse_due_date(a.get("due_date"))
                if due and due >= today:
                    return "upcoming"
            return "recent"

        tonight_name = ""
        for item in tonight.get("items") or []:
            if _norm_course_name(item.get("class_name")) == _norm_course_name(name):
                tonight_name = item.get("name") or ""
                break
        if not tonight_name:
            due_today = [
                a for a in upcoming
                if parse_due_date(a.get("due_date"))
                and (parse_due_date(a.get("due_date")).date() - today.date()).days == 0
                and not assignment_turned_in(a)
            ]
            if due_today:
                tonight_name = due_today[0].get("description") or ""
            elif missing:
                tonight_name = missing[0].get("description") or ""

        trend = trends.get(name) or {}
        analyzed["awaiting_count"] = len(awaiting)
        snap = _urgency_reason(analyzed)
        classes_out.append({
            "period": class_meta.get("period"),
            "course_name": name,
            "teacher": class_meta.get("teacher") or "",
            "room": class_meta.get("room") or "",
            "percent": class_meta.get("percent"),
            "mark": analyzed.get("current_grade_mark") or class_meta.get("mark") or "",
            "urgency": analyzed.get("suggested_urgency") or "ok",
            "snap": snap,
            "do_tonight": tonight_name,
            "missing_count": len(missing),
            "missing": [_view_assignment(a, today, "missing") for a in missing],
            "awaiting_count": len(awaiting),
            "awaiting": [_view_assignment(a, today, "pending") for a in awaiting],
            "stale_awaiting_count": analyzed.get("stale_awaiting_count") or 0,
            "newly_missing": list(hist_cls.get("newly_missing") or []),
            "upcoming": [_view_assignment(a, today, "upcoming") for a in upcoming],
            "recent": [_view_assignment(a, today, "recent") for a in recent],
            "assignments": [_view_assignment(a, today, _assignment_bucket(a)) for a in assignments],
            "pct_history": trend.get("pct_history") or [],
            "delta_7d": trend.get("delta_7d"),
            "delta_14d": trend.get("delta_14d"),
            "delta_span": trend.get("delta_span"),
            "span_window": trend.get("span_window"),
            "phantom_zero": analyzed.get("phantom_zero"),
            "counted_insight": class_meta.get("counted_insight"),
            "classroom": cr_context,
        })

    classroom_captured = ((student_data.get("classroom") or {}).get("captured_at") or "")
    last_checked = classroom_captured or (student_data.get("last_updated") or "")
    glance_obj = glance.build_glance(classes_out, today, last_checked_iso=last_checked)
    return {
        "tonight": tonight.get("items") or [],
        "tonight_label": (tonight.get("label") or "").strip(),
        "classes": classes_out,
        "classroom_captured_at": classroom_captured,
        "glance": glance_obj,
    }


RETIRED_GROK_FIELDS = ("ai_summary", "look_next_grok")
RETIRED_VIEW_FIELDS = ("headline", "wins", "generated_at")


def drop_retired_grok_fields(student_data):
    """Strip the retired Grok briefing fields from a stored student so they are never republished."""
    if not isinstance(student_data, dict):
        return student_data
    for key in RETIRED_GROK_FIELDS:
        student_data.pop(key, None)
    view = student_data.get("view")
    if isinstance(view, dict):
        for key in RETIRED_VIEW_FIELDS:
            view.pop(key, None)
        for row in view.get("classes") or []:
            if isinstance(row, dict):
                row.pop("story", None)
        if isinstance(view.get("glance"), dict):
            view["glance"].pop("look_next_grok", None)
    return student_data


def attach_student_view(student_data, history_context=None):
    student_data["view"] = build_student_view(student_data, history_context=history_context)
    return student_data


def annotate_assignment_due_fields(student_data, today=None):
    """Attach due_label / due_state onto portal assignment rows the UI also reads."""
    today = today or pacific_today_dt()
    for group in student_data.get("assignments_by_class") or []:
        class_meta = {}
        g_period = group.get("period")
        g_name = _norm_course_name(group.get("class_name"))
        for c in student_data.get("classes") or []:
            same_period = g_period is not None and c.get("period") == g_period
            same_name = g_name and _norm_course_name(c.get("course_name")) == g_name
            if same_period or same_name:
                class_meta = c
                break
        assignments = group.get("assignments") or []
        missing = select_missing_assignments(assignments, class_meta, today)
        missing_ids = {id(a) for a in missing}
        for a in assignments:
            if id(a) in missing_ids:
                kind = "missing"
            elif assignment_has_score_mark(a):
                kind = "recent"
            else:
                due = parse_due_date(a.get("due_date"))
                if due and due >= today:
                    kind = "upcoming"
                else:
                    kind = "pending"
            a["due_label"] = assignment_due_label(
                a, today, kind=kind, is_missing=(kind == "missing")
            )
            a["due_state"] = assignment_due_state(
                a, today, kind=kind, is_missing=(kind == "missing")
            )
    return student_data


def annotate_class_truth_flags(student_data):
    """Mark phantom-0 classes so every dashboard surface shares one truth."""
    for class_meta in student_data.get("classes") or []:
        assignments = assignments_for_class(student_data, class_meta)
        class_meta["phantom_zero"] = is_phantom_zero_grade(class_meta, assignments)
    return student_data


def previous_snapshot(history, student_sn, before_date):
    entry = (history.get("students") or {}).get(str(student_sn), {})
    best = None
    best_date = None
    for snap in entry.get("snapshots") or []:
        day = _parse_iso_date(snap.get("date"))
        if not day or day >= before_date:
            continue
        if best_date is None or day > best_date:
            best = snap
            best_date = day
    return best


def score_changes(prior_class_row, assignments, prior_date=None):
    """(new_keys, prior_scores): scores that are new or changed since the prior snapshot.

    With the prior's score map, a score is new when it doesn't pair with one scored then and changed
    when the points differ. Pairing uses the assignment number, then category + due + points, then
    the title, then a unique due + points. prior_scores holds the old [earned, possible]. Older
    snapshots only have the capped
    item list, so a score counts as new when that list had it unscored, or when it's missing from a list
    that would have shown it (due within HISTORY_ITEM_DAYS of the prior day, list under the cap).
    A changed score can't be seen without the map. A class whose map was trimmed (scores_trimmed)
    gets no changes here; attach_insight_facts flags its move as unexplained instead.
    """
    row = prior_class_row or {}
    new_keys, prior_scores = [], {}
    if row.get("scores_trimmed"):
        return new_keys, prior_scores
    scored = []
    for assignment in assignments or []:
        key = _history_item_key(assignment.get("description"))
        if key and assignment.get("points_earned") is not None and assignment.get("points_possible") is not None:
            scored.append((key, assignment))
    if isinstance(row.get("scores"), dict):
        before = score_match.score_entries(row["scores"])
        current = [assignment_score_identity(assignment) for _key, assignment in scored]
        paired = pair_score_entries(before, current)
        for index, (key, assignment) in enumerate(scored):
            prior_index = paired.get(index)
            if prior_index is None:
                new_keys.append(key)
                continue
            old = before[prior_index]
            if (old["earned"], old["possible"]) != (assignment.get("points_earned"), assignment.get("points_possible")):
                prior_scores[key] = (old["earned"], old["possible"])
        return new_keys, prior_scores
    if not isinstance(row.get("items"), list):
        return new_keys, prior_scores
    before = {_history_item_key(item.get("title")): item.get("state") for item in row["items"]}
    listed_in_full = len(row["items"]) < HISTORY_ITEM_CAP
    prior_d = _parse_iso_date(prior_date) if isinstance(prior_date, str) else prior_date
    for key, assignment in scored:
        state = before.get(key)
        if state in ("open", "turned_in", "missing"):
            new_keys.append(key)
        elif state is None and listed_in_full and prior_d:
            due = _parse_iso_date(_snapshot_due_iso(assignment))
            if due and abs((prior_d - due).days) <= HISTORY_ITEM_DAYS:
                new_keys.append(key)
    return new_keys, prior_scores


def attach_insight_facts(student_data, history, student_sn, today=None):
    """student_data["insight_facts"]: grade facts the insights writer may restate, by id."""
    today = today or pacific_today()
    entry = (history.get("students") or {}).get(str(student_sn)) or {}
    snapshots = entry.get("snapshots") or []
    prior = previous_snapshot(history, student_sn, today)
    classes = []
    prior_classes = (prior or {}).get("classes") or {}
    for class_meta in student_data.get("classes") or []:
        name = (class_meta.get("course_name") or "").strip()
        assignments = assignments_for_class(student_data, class_meta)
        if not name or not class_has_real_grade(class_meta, assignments):
            continue
        new_keys, prior_scores = score_changes(prior_classes.get(name), assignments, (prior or {}).get("date"))
        classes.append({
            "name": name,
            "pct": safe_float(class_meta.get("percent")),
            "mark": (class_meta.get("mark") or "").strip(),
            "counted_insight": class_meta.get("counted_insight"),
            "assignments": assignments,
            "new_keys": new_keys,
            "prior_scores": prior_scores,
            "scores_trimmed": bool((prior_classes.get(name) or {}).get("scores_trimmed")),
        })
    student_data["insight_facts"] = insights.student_facts(classes, snapshots, prior, today)
    return student_data["insight_facts"]


def apply_daily_change_snapshot(history, student_sn, student_name, student_data, class_list, now=None):
    """Write today's snapshot. Only the evening scrape records the assignment diff."""
    now = now or pacific_now()
    evening = is_evening_snapshot(now)
    today = now.date() if isinstance(now, datetime) else pacific_today()
    prior_snap = previous_snapshot(history, student_sn, today)
    prior_items = {}
    if prior_snap:
        for name, class_row in (prior_snap.get("classes") or {}).items():
            prior_items[name] = set(_class_item_index(class_row))
    snapshot = build_student_snapshot(
        student_data,
        class_list,
        captured_at=now,
        include_items=evening,
        prior_items=prior_items if evening else None,
    )
    if evening:
        events = diff_change_events(snapshot, prior_snap, today)
        dated = list(((history.get("students") or {}).get(str(student_sn), {})).get("snapshots") or [])
        dated = [snap for snap in dated if snap.get("date") != snapshot.get("date")]
        dated.append(snapshot)
        events.extend(ungraded_streak_events(dated, today))
        sentence = phrase_since_yesterday(events) if events else ""
        snapshot["since_yesterday"] = sentence
        snapshot["change_note_date"] = snapshot.get("date")
        snapshot["change_events"] = events
        print(f"  Since yesterday: {len(events)} event(s)")
    upsert_student_snapshot(
        history,
        student_sn,
        student_name,
        snapshot,
        replace_items=evening,
    )
    student_data["since_yesterday"] = latest_since_yesterday(history, student_sn)
    return snapshot


def _prepare_student_view(student_data, history, aeries_series_by_class=None):
    """Build analytics, history context, UI trend fields; return history_context."""
    attach_gradebook_insights(
        student_data.get("classes") or [],
        student_data.get("assignments_by_class") or [],
    )
    annotate_assignment_due_fields(student_data)
    annotate_class_truth_flags(student_data)
    # First pass: class analytics without history (for snapshot + context base)
    base_analytics = build_class_analytics(student_data, history_context=None)
    class_list = base_analytics.get("classes") or []

    history_context = build_history_context(
        student_data.get("sn"),
        student_data,
        class_list,
        history,
    )
    attach_ui_trend_fields(
        student_data,
        history_context,
        aeries_series_by_class=aeries_series_by_class or {},
    )
    return history_context, class_list


def scrape_all():
    require_scrape_config()

    previous_data, prior_known = load_previous_grades()

    # Retired Grok fields must not ride along when a prior student is carried forward.
    for prior_student in previous_data.get("students") or []:
        drop_retired_grok_fields(prior_student)
    previous_by_sn = {
        str(s.get("sn")): s
        for s in (previous_data.get("students") or [])
        if s.get("sn") is not None
    }

    summer_break = is_summer_break(previous_data)

    if summer_break:
        cal = load_school_calendar(refresh=True)
        nxt = next_first_day(calendar=cal)
        prefer_year = target_attendance_year_label(calendar=cal)
        reason = "SUMMER_BREAK env override" if env_truthy("SUMMER_BREAK") is True else "TUSD school calendar"
        print(f"School session paused ({reason}).")
        if nxt:
            print(f"Next first day of school: {nxt.isoformat()}")
        print(f"Skipping grades scrape; refreshing attendance for {prefer_year} only.")
        # Preserve classes; only update attendance from portal
        if OUTPUT_FILE.exists() and previous_data.get("students"):
            try:
                refresh_attendance_only()
                return
            except (SystemExit, ScrapeError):
                raise
            except Exception as e:
                print(f"  WARNING: attendance refresh failed ({e}); preserving prior data")
        if not prior_known:
            raise ScrapeError("family-data latest unavailable; refusing to replace stored grades")
        data = previous_data.copy() if previous_data else {
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "district": "Tustin USD",
            "portal_url": BASE_URL,
            "students": [],
            "summer_break": True,
        }
        data["last_updated"] = datetime.now(timezone.utc).isoformat()
        data["summer_break"] = True
        data["school_session"] = school_session_payload(
            calendar=cal,
            paused=True,
            reason=reason,
            extra={"attendance_year": prefer_year},
        )
        persist_grades(data)
        print(f"Data preserved (no new grade scrape). Written to {OUTPUT_FILE}")
        return

    session = login()
    history = load_grade_history()
    cal = load_school_calendar(refresh=False)
    data = {
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "district": "Tustin USD",
        "portal_url": BASE_URL,
        "students": [],
        "summer_break": False,
        "school_session": school_session_payload(calendar=cal, paused=False),
    }

    print("Checking for Google Classroom exports...")
    classroom_exports = classroom.fetch_classroom_exports()
    if not classroom_exports:
        print("  Classroom: no exports (service account unset or nothing shared yet)")

    failed = 0
    failed_sns = set()
    withheld = []
    fresh_scores = []
    missing_checks = []
    for i, student in enumerate(STUDENTS, start=1):
        label = student_log_label(i)
        prior = previous_by_sn.get(str(student["sn"])) or {}
        print(f"Fetching data for {label}...")
        try:
            switched = switch_student(session, student["school_code"], student["sn"])

            # Class summary (grades overview)
            raw_summary = fetch_class_summary(session)
            classes = parse_class_summary(raw_summary)
            print(f"  {len(classes)} classes")

            # Assignments per class
            print("  Fetching assignments...")
            listed_classes = any(
                (row.get("course_name") or "").strip() for row in classes
            )
            header_pages = []
            class_assignments = fetch_all_assignments(
                session,
                summary_listed_classes=listed_classes,
                header_pages=header_pages,
            )
            class_checks = apply_missing_flags(
                session, classes, class_assignments, student_index=i
            )
            if not getattr(switched, "confirmed", True):
                pages = [getattr(switched, "html", "") or ""]
                pages.extend(header_pages)
                public = slot_public_label(i)
                other_priors = [
                    previous_by_sn.get(str(sib.get("sn"))) or {}
                    for sib in _sibling_rows(student, None)
                ]
                try:
                    identified = slot_identity_ok(
                        pages,
                        student,
                        classes,
                        prior,
                        other_priors=other_priors,
                    )
                except Exception:
                    identified = False
                if not identified:
                    withheld.append(public)
                    print(
                        f"::error::withheld {public}: student identity could not be "
                        "confirmed; this slot was not published"
                    )
                    raise ScrapeError("student identity could not be confirmed")
            attach_gradebook_insights(classes, class_assignments)
            total_assignments = sum(len(ca["assignments"]) for ca in class_assignments)
            totals_n = sum(1 for ca in class_assignments if ca.get("totals"))
            print(f"  {total_assignments} assignments across {len(class_assignments)} classes")
            print(f"  GradebookDetails totals parsed for {totals_n}/{len(class_assignments)} class(es)")
            warning = totals_parse_warning(label, totals_n, len(class_assignments))
            if warning:
                print(warning)

            # Optional within-term grade curves from GradebookSummary
            print("  Fetching gradebook trend series...")
            labeled_series = fetch_gradebook_summary(session)
            aeries_series = match_aeries_series_to_classes(classes, labeled_series)
            if aeries_series:
                print(f"  Aeries series for {len(aeries_series)} class(es)")
            else:
                print("  Aeries series unavailable (using daily snapshots only)")

            print("  Fetching attendance...")
            attendance = fetch_attendance(session)
            if attendance and not attendance.get("parse_failed"):
                print("  Attendance: parsed")
            elif attendance and attendance.get("parse_failed"):
                print("  Attendance: page OK, counts not parsed yet")
            else:
                print("  Attendance: skipped")

            student_data = {
                "sn": student["sn"],
                "name": student["name"],
                "school_code": student["school_code"],
                "classes": classes,
                "assignments_by_class": class_assignments,
                "attendance": attendance,
            }

            issue = portal_looks_incomplete(student_data, prior, in_session=True)
            if issue:
                print(f"  WARNING: {issue} — keeping previous snapshot")
                failed += 1
                failed_sns.add(str(student["sn"]))
                if prior:
                    kept = dict(prior)
                    if not kept.get("last_scraped") and previous_data.get("last_updated"):
                        kept["last_scraped"] = previous_data["last_updated"]
                    data["students"].append(kept)
                continue

            export = classroom_exports.get(i)
            if export:
                attach_classroom_export(student_data, export)
            elif prior.get("classroom"):
                print("  Classroom: no fresh export this run; context will be missing until the next one")

            history_context, class_list = _prepare_student_view(
                student_data, history, aeries_series_by_class=aeries_series
            )

            attach_student_view(student_data, history_context=history_context)
            try:
                facts = attach_insight_facts(student_data, history, student["sn"])
                print(f"  Insight facts: {len(facts['facts'])}")
            except Exception as exc:
                print(f"::warning::insight facts skipped for {label} ({exc})")

            # One snapshot per Pacific day. The evening scrape records the assignment
            # diff and the Since yesterday sentence. Earlier scrapes keep that note.
            snap_source = dict(student_data)
            apply_daily_change_snapshot(
                history, student["sn"], student["name"], snap_source, class_list
            )
            note = (snap_source.get("since_yesterday") or "").strip()
            if note:
                student_data["since_yesterday"] = note
            print(
                "  History snapshots: "
                f"{len((history.get('students') or {}).get(str(student['sn']), {}).get('snapshots') or [])}"
            )

            student_data["last_scraped"] = datetime.now(timezone.utc).isoformat()
            data["students"].append(student_data)
            missing_checks.append({
                "student_index": i,
                "student_pos": len(data["students"]),
                "classes": class_checks,
            })
            fresh_scores.append((label, str(student["sn"]), student_data))
        except Exception as e:
            print(f"  WARNING: scrape failed for {label} ({e})")
            failed += 1
            failed_sns.add(str(student["sn"]))
            if prior:
                kept = dict(prior)
                if not kept.get("last_scraped") and previous_data.get("last_updated"):
                    kept["last_scraped"] = previous_data["last_updated"]
                data["students"].append(kept)

    if not data["students"] and previous_data.get("students"):
        data["students"] = previous_data["students"]

    data["summer_break"] = False

    in_session = school_session_window(calendar=cal) is not None
    thin = any(student_grades_missing(student, in_session) for student in data["students"])
    if not prior_known and (failed or not data["students"] or thin):
        raise ScrapeError("family-data latest unavailable; refusing to replace stored grades")

    if STUDENTS and failed == len(STUDENTS) and previous_data.get("last_updated"):
        data["last_updated"] = previous_data["last_updated"]

    persist_grades(data, history)
    try:
        publish_scored_log(fresh_scores)
    except Exception as exc:
        print(f"::warning::scored-log not saved this run ({exc})")
    try:
        if getattr(history, "complete", True):
            publish_progress(data.get("students") or [], history, pacific_today())
        else:
            print("progress not saved: history incomplete")
    except Exception as exc:
        print(f"::warning::progress not saved this run ({exc})")
    try:
        publish_work_doc(
            data.get("students") or [],
            pacific_today(),
            failed_sns=failed_sns,
            missing_checks=missing_checks,
        )
    except Exception as exc:
        print(f"::warning::work doc not saved this run ({exc})")
    print(f"\nData written to {OUTPUT_FILE}")
    if getattr(history, "complete", True):
        print(f"History written to {HISTORY_FILE}")
    else:
        print("History was not written; no complete copy was available")
    print(f"Last updated: {data['last_updated']}")
    print(f"Summer break: {data['summer_break']}")
    if withheld:
        raise ScrapeError(
            "withheld "
            + " and ".join(withheld)
            + ": student identity could not be confirmed; this slot was not published"
        )
    if STUDENTS and failed == len(STUDENTS):
        raise ScrapeError("every student scrape failed or failed the portal sanity check")


def probe_gradebook():
    """Login and dump GradebookDetails dropdown terms for each student (debug)."""
    require_scrape_config()
    session = login()
    for i, student in enumerate(STUDENTS, start=1):
        print(f"\n=== PROBE gradebook: {student_log_label(i)} ===")
        switch_student(session, student["school_code"], student["sn"])
        resp = session.get(
            f"{BASE_URL}/student/GradebookDetails.aspx",
            allow_redirects=True,
            timeout=60,
        )
        print(f"status={resp.status_code} final={resp.url} len={len(resp.text)}")
        if "LoginParent" in resp.url:
            print("  skip (login)")
            continue
        soup = BeautifulSoup(resp.text, "html.parser")
        class_select = soup.find("select", {"id": re.compile("dlGN")})
        if not class_select:
            print("  no dlGN select")
            ids = [el.get("id") for el in soup.find_all(True, id=True)][:40]
            print(f"  sample ids: {ids}")
            continue
        options = class_select.find_all("option")
        print(f"  {len(options)} option(s)")
        for index, opt in enumerate(options, start=1):
            label = opt.get_text(" ", strip=True)
            parsed = parse_gradebook_option_label(label)
            sel = " SELECTED" if opt.has_attr("selected") else ""
            print(
                f"    class {index}/{len(options)}{sel}: "
                f"term={parsed.get('term_key')!r} start={parsed.get('start_date')}"
            )
        chosen, meta = select_current_gradebook_options(options)
        print("  select meta", json.dumps(meta, default=str))
        print(
            "  chosen",
            [f"class {index}/{len(chosen)}" for index in range(1, len(chosen) + 1)],
        )


_PROBE_MAX_CONTAINERS = 80
_PROBE_MAX_ROWS = 25


def _probe_redact(text, student):
    """Probe-safe text: configured identifiers, each word of the student name, and long digit runs removed."""
    out = redact_probe_text(text, student)
    for word in re.findall(r"[^\W\d_]{2,}", str(student.get("name") or "")):
        out = re.sub(rf"\b{re.escape(word)}\b", "[redacted]", out, flags=re.IGNORECASE)
    out = re.sub(r"\d{5,}", "<num>", out)
    out = re.sub(r"\S+@\S+", "<email>", out)
    return out[:80]


def _probe_cell_shape(text):
    t = (text or "").strip()
    if not t:
        return "blank"
    if re.fullmatch(r"-?[\d.,]+\s*%", t):
        return "pct"
    if re.fullmatch(r"-?[\d.,]+\s*/\s*-?[\d.,]*", t):
        return "fraction"
    if re.fullmatch(r"-?[\d.,]+", t):
        return "num"
    if re.fullmatch(r"[A-F][+-]?|P|NP|I", t):
        return "mark"
    return "text"


def _probe_text_cell(text, student):
    """Words only. Any number, percent, fraction, or letter mark prints as its shape, never its value."""
    shape = _probe_cell_shape(text)
    return _probe_redact(text, student) if shape == "text" else f"<{shape}>"


def _probe_weight_cell(text):
    t = (text or "").strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?\s*%?", t):
        return f"{_parse_pct_value(t):g}%"
    return f"<{_probe_cell_shape(t)}>"


def _async_delta_segments(text):
    """(type, id, content) segments of an ASP.NET UpdatePanel delta (length|type|id|content|)."""
    out = []
    i = 0
    while i < len(text):
        j = text.find("|", i)
        k = text.find("|", j + 1) if j >= 0 else -1
        m = text.find("|", k + 1) if k >= 0 else -1
        if m < 0 or not text[i:j].isdigit():
            break
        length = int(text[i:j])
        out.append((text[j + 1:k], text[k + 1:m], text[m + 1:m + 1 + length]))
        i = m + 1 + length + 1
    return out


def probe_totals_structure(soup, student, out=print):
    """Footer structure of one GradebookDetails page or fragment. Never prints scores or names.

    Lists every table and grid div; for footer-like containers also the header texts, the
    first cell of each body row, and values only under weight headers (Perc of Grade).
    Percent and points columns are scores, so their cells print as a shape (<pct>, <blank>).
    """
    containers = _totals_candidates(soup)
    out(f"    containers: {len(containers)} (tables and grid divs)")
    for n, container in enumerate(containers[:_PROBE_MAX_CONTAINERS], start=1):
        rows = _container_rows(container)
        parent = container.find_parent(lambda el: el.get("id"))
        where = f" in #{parent.get('id')}" if parent else ""
        out(f"    [{n}] {_probe_redact(_element_ident(container), student)}{where} rows={len(rows)}")
        header_i, headers, layout, idx, reason = _find_totals_header(rows)
        if header_i is None:
            first = next((cells for cells in rows if len(cells) >= 2), None)
            if first and _looks_like_footer(container, rows) and all(len(t) < 40 for t, _ in first):
                out(f"        first row: {[_probe_text_cell(t, student) for t, _ in first]}")
            if reason != REASON_ASSIGNMENT_LIST and _looks_like_footer(container, rows):
                out(f"        not a footer: {reason}")
            continue
        out(f"        header row {header_i}: {[_probe_text_cell(h, student) for h in headers]}")
        out(f"        layout={layout} columns={sorted(idx)}")
        weight_cols = [i for i, h in enumerate(headers) if _WEIGHT_HEADER_RE.search(_norm_header(h))]
        ci = idx.get("category", 0)
        for cells in rows[header_i + 1:header_i + 1 + _PROBE_MAX_ROWS]:
            texts = _expand_cells(cells)
            if not texts:
                continue
            name = _probe_text_cell(texts[ci] if ci < len(texts) else "", student)
            weights = {headers[i]: _probe_weight_cell(texts[i]) for i in weight_cols if i < len(texts)}
            shapes = [f"<{_probe_cell_shape(t)}>" for i, t in enumerate(texts) if i != ci and i not in weight_cols]
            out(f"        row: {name!r} weights={weights} other_cells={shapes}")
    if len(containers) > _PROBE_MAX_CONTAINERS:
        out(f"    ... {len(containers) - _PROBE_MAX_CONTAINERS} more container(s) not listed")
    diagnostics = []
    totals = parse_gradebook_totals(soup, diagnostics)
    if totals:
        bits = [
            f"{_probe_text_cell(c.get('name'), student)}"
            f"[{c.get('kind') or '-'}]={c.get('weight_pct')}/{c.get('weight_basis')}"
            for c in totals.get("categories") or []
        ]
        out(f"    parser: layout={totals['layout']} categories={bits}")
    else:
        out("    parser: no totals")
        for d in diagnostics:
            out(f"      rejected {_probe_redact(d.get('container') or '-', student)}: {d['reason']}")


def probe_gradebook_totals():
    """Login and log GradebookDetails footer structure per class. Writes and publishes nothing."""
    require_scrape_config()
    session = login()
    for i, student in enumerate(STUDENTS, start=1):
        print(f"\n=== PROBE gradebook totals: {student_log_label(i)} ===")
        switch_student(session, student["school_code"], student["sn"])
        parsed = 0
        seen = 0
        for page in iter_gradebook_class_pages(session):
            seen += 1
            kind = "async UpdatePanel" if page["is_async"] else "full page"
            print(
                f"\n  --- class {page['ordinal']}/{page['count']}: "
                f"({kind}, {len(page['text'])} bytes) ---"
            )
            if page["is_async"]:
                segments = _async_delta_segments(page["text"])
                panels = [(ident, content) for typ, ident, content in segments if typ == "updatePanel"]
                print(f"    delta: {len(segments)} segment(s), updatePanels={[(p, len(c)) for p, c in panels]}")
                for ident, content in panels:
                    print(f"   updatePanel {_probe_redact(ident, student)}:")
                    probe_totals_structure(BeautifulSoup(content, "html.parser"), student)
                if not panels:
                    probe_totals_structure(page["soup"], student)
            else:
                probe_totals_structure(page["soup"], student)
            if parse_gradebook_totals(page["soup"]):
                parsed += 1
        print(f"\n  totals parsed for {parsed}/{seen} class(es)")


def rebuild_views_only():
    """Rebuild dashboard view payloads from existing grades_data.json (no Aeries)."""
    if not OUTPUT_FILE.exists():
        raise ScrapeError(f"{OUTPUT_FILE} not found — run a full scrape first")
    try:
        data = json.loads(OUTPUT_FILE.read_text())
    except json.JSONDecodeError as e:
        raise ScrapeError(f"Could not parse {OUTPUT_FILE}: {e}")
    history = load_grade_history()
    students = data.get("students") or []
    print(f"Rebuilding dashboard views for {len(students)} student(s)...")
    for i, student in enumerate(students, start=1):
        print(f"  {student_log_label(i)}...")
        drop_retired_grok_fields(student)
        history_context, _ = _prepare_student_view(student, history)
        attach_student_view(student, history_context=history_context)
    data["last_updated"] = datetime.now(timezone.utc).isoformat()
    persist_grades(data, history)
    print(f"Views written to {OUTPUT_FILE}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Aeries grade scraper")
    parser.add_argument(
        "--probe-attendance",
        action="store_true",
        help="Login and dump Attendance page structure (no grades_data write)",
    )
    parser.add_argument(
        "--probe-gradebook",
        action="store_true",
        help="Login and dump GradebookDetails dropdown terms (no grades_data write)",
    )
    parser.add_argument(
        "--probe-gradebook-totals",
        action="store_true",
        help="Login and log GradebookDetails footer structure per class: ids, headers, "
             "category names, weights only (no scores, no grades_data write, no publish)",
    )
    parser.add_argument(
        "--attendance-only",
        action="store_true",
        help="Refresh absences/tardies only (works during summer)",
    )
    parser.add_argument(
        "--rebuild-view",
        action="store_true",
        help="Rebuild dashboard view JSON from existing grades_data.json (no Aeries)",
    )
    parser.add_argument(
        "--publish-only",
        action="store_true",
        help="POST existing grades_data.json and today's history rows to family-data",
    )
    args = parser.parse_args()

    try:
        if args.publish_only:
            publish_existing()
        elif args.probe_attendance:
            probe_attendance()
        elif args.probe_gradebook_totals:
            probe_gradebook_totals()
        elif args.probe_gradebook:
            probe_gradebook()
        elif args.attendance_only:
            refresh_attendance_only()
        elif args.rebuild_view:
            rebuild_views_only()
        else:
            scrape_all()
    except ScrapeError as e:
        print(f"ERROR: {e}")
        sys.exit(1)
