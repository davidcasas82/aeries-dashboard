"""Progress view from daily snapshots, the scored log, and the current gradebook.

Sentences and impact lines are built here. Impact points come from insights.explain_move,
and a cause is shown only when insights_writer.cause_allowed says the mini may state one.
Wins and risks are not ranked here; the page shows the mini's published tags.
"""

import json
from datetime import date, timedelta

import insights
import insights_writer
import score_match
from class_match import assignments_for_class

HISTORY_START = date(2026, 9, 11)
STEP_DAYS = 14
STEP_DROP = 3.0
DECLINE_UNDER_HIGH = 5.0
RECENT_DAYS = 7
TIMELINE_POINTS = 3
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def js_round(value):
    """Math.round for a positive percent: half away from zero."""
    return int(value + 0.5)


def shown_letter(pct, mark):
    return insights.mark_letter(mark) or insights.letter_for(pct)


def shown_pair(pct, mark):
    return shown_letter(pct, mark), js_round(pct)


def one_decimal(value):
    scaled = abs(value) * 10
    whole = int(scaled + 0.5)
    return f"{whole // 10}.{whole % 10}"


def score_text(earned, possible):
    def fmt(number):
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            return str(number)
        if float(number).is_integer():
            return str(int(number))
        return f"{number:g}"

    return f"{fmt(earned)}/{fmt(possible)}"


def short_date(day):
    return f"{MONTHS[day.month - 1]} {day.day}"


def weekday_date(day):
    return f"{WEEKDAYS[day.weekday()]}, {short_date(day)}"


def _parse_day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _series(snapshots, course):
    points = []
    for snap in snapshots or []:
        day = _parse_day(snap.get("date"))
        row = (snap.get("classes") or {}).get(course)
        if day is None or not isinstance(row, dict) or row.get("pct") is None:
            continue
        try:
            pct = float(row["pct"])
        except (TypeError, ValueError):
            continue
        mark = (row.get("mark") or "").strip()
        if pct == 0 and not mark:
            continue
        letter, rounded = shown_pair(pct, mark)
        points.append({
            "date": day,
            "pct": pct,
            "mark": mark,
            "letter": letter,
            "rounded": rounded,
            "scores": row.get("scores") if isinstance(row.get("scores"), dict) else None,
            "scores_trimmed": bool(row.get("scores_trimmed")),
        })
    points.sort(key=lambda point: point["date"])
    return points


def _at(points, target):
    found = None
    for point in points:
        if point["date"] <= target and (found is None or point["date"] > found["date"]):
            found = point
    return found


def decline_flag(points, today):
    """Two or more two-week drops of 3+ points, still 5 under the high."""
    if not points:
        return False, 0, 0.0
    start = max(HISTORY_START, points[0]["date"])
    marks = []
    day = start
    while day <= today:
        hit = _at(points, day)
        if hit is not None:
            marks.append(hit["pct"])
        day += timedelta(days=STEP_DAYS)
    newest = _at(points, today)
    if newest is None:
        return False, 0, 0.0
    if not marks or marks[-1] != newest["pct"]:
        marks.append(newest["pct"])
    drops = 0
    for earlier, later in zip(marks, marks[1:]):
        if later - earlier <= -STEP_DROP:
            drops += 1
    high = max(point["pct"] for point in points)
    under = high - newest["pct"]
    return drops >= 2 and under >= DECLINE_UNDER_HIGH, drops, under


def _changed(previous, current):
    return previous["letter"] != current["letter"] or previous["rounded"] != current["rounded"]


def _moves(points):
    found = []
    for earlier, later in zip(points, points[1:]):
        if _changed(earlier, later):
            found.append((earlier, later))
    return found


def _grade_began(points, index):
    """First day the shown letter and rounded percent at index were continuously in effect."""
    shown = (points[index]["letter"], points[index]["rounded"])
    began = points[index]
    cursor = index
    while cursor > 0 and (points[cursor - 1]["letter"], points[cursor - 1]["rounded"]) == shown:
        cursor -= 1
        began = points[cursor]
    return began


def _article(letter):
    return "an" if letter in ("A", "F") else "a"


def was_now(points, today):
    """The line under a class that changed in the last 7 days, or None."""
    window = today - timedelta(days=RECENT_DAYS - 1)
    changes = [(earlier, later) for earlier, later in _moves(points) if later["date"] >= window]
    if not changes:
        return None
    letter_changes = [(earlier, later) for earlier, later in changes if earlier["letter"] != later["letter"]]
    earlier, _later = letter_changes[-1] if letter_changes else changes[-1]
    began = _grade_began(points, points.index(earlier))
    when = began["date"] if began["date"] >= window else earlier["date"]
    current = points[-1]
    direction = "up" if current["pct"] > earlier["pct"] else "down"
    text = (
        f"was {earlier['letter']} {earlier['rounded']}% {short_date(when)}"
        f" → now {current['letter']} {current['rounded']}%"
    )
    return {"text": text, "direction": direction}


def _impact_line(cause):
    earned, possible = cause.get("earned"), cause.get("possible")
    points = cause.get("points")
    if points is None or earned is None or possible is None:
        return None
    word = "up" if points > 0 else "down"
    return {
        "title": cause.get("title") or "",
        "score": score_text(earned, possible),
        "direction": word,
        "points": one_decimal(points),
        "text": f"{cause.get('title') or ''} · {score_text(earned, possible)} · {word} {one_decimal(points)}",
    }


REASON_PRIOR_DAY = "Impact not kept. The day before was not saved, so the point share can’t be computed."
REASON_PRIOR_SCORES = "Impact not kept. Scores from the day before were not saved."
REASON_LATER_SCORES = "Impact not kept. Scores from that day were not saved."
REASON_TRIMMED = "Impact not kept. That day’s scores were cut to fit, so the point share can’t be computed."
REASON_SAME = (
    "Impact not kept. The saved scores are the same as the day before, "
    "so this change isn’t from a new or rescored assignment."
)
REASON_UNMATCHED = "Impact not kept. The saved scores don’t match this gradebook, so the point share can’t be computed."
REASON_ESTIMATE = "Impact not kept. The estimate doesn’t match the posted change, so the point share isn’t shown."
REASON_BEFORE_LOG = "Impact not kept. This is before the scored log. No assignment points were saved."
REASON_NO_WEIGHTS = "Impact not kept. This class has no category weights, so the point share can’t be computed."
REASON_SMALL = "Impact not kept. The posted change is under half a point, so no share is shown."


def _named_on_day(log_rows, course, move_day):
    named = [
        row for row in log_rows
        if not row.get("baseline")
        and _parse_day(row.get("first_seen")) == move_day
        and (row.get("class") == course or _norm_class(row.get("class")) == _norm_class(course))
    ]
    return named[0] if named else None


def _with_named_score(reason, log_rows, course, move_day):
    """Name the new score when the reason is that a day or its scores are missing."""
    if reason not in (REASON_PRIOR_DAY, REASON_PRIOR_SCORES, REASON_LATER_SCORES):
        return reason
    row = _named_on_day(log_rows, course, move_day)
    if row is None:
        return reason
    score = ""
    if row.get("earned") is not None and row.get("possible") is not None:
        score = f" · {score_text(row['earned'], row['possible'])}"
    title = row.get("title") or "A new score"
    detail = reason.split(". ", 1)[1] if ". " in reason else reason
    return f"{title}{score} · impact not kept. {detail}"


def _seen_days(log_rows, course):
    days = [
        _parse_day(row.get("first_seen")) for row in log_rows
        if row.get("class") == course or _norm_class(row.get("class")) == _norm_class(course)
    ]
    return [day for day in days if day]


def _missing_text(earlier, later, log_rows, course, reason):
    """The card sentence. A failed estimate does not claim the prior day is missing."""
    if reason is None:
        gap = (later["date"] - earlier["date"]).days > 1
        seen = _seen_days(log_rows, course)
        before_log = not seen or later["date"] < min(seen)
        if gap and not earlier.get("scores") and not later.get("scores"):
            reason = REASON_PRIOR_DAY
        elif not earlier.get("scores") and before_log:
            reason = REASON_BEFORE_LOG
        elif not earlier.get("scores"):
            reason = REASON_PRIOR_SCORES
        elif not later.get("scores"):
            reason = REASON_LATER_SCORES
        else:
            reason = REASON_UNMATCHED
    return _with_named_score(reason, log_rows, course, later["date"])


def _model_for(class_meta, student, score_map):
    assignments = []
    for assignment in assignments_for_class(student, class_meta):
        saved = score_match.lookup_saved_score(score_map, assignment) if score_map else None
        if saved is None:
            continue
        assignments.append({
            **assignment,
            "points_earned": saved["earned"],
            "points_possible": saved["possible"],
        })
    return insights.build_class_model(
        class_meta.get("course_name") or "",
        class_meta.get("counted_insight"),
        assignments,
    )


# A move whose own map was never stored can borrow one from the next few days.
# Older publishes kept maps for three days only. A map further out is a later gradebook.
SCORE_MAP_LAG_DAYS = 3


def _map_for_move(points, later, log_rows, course):
    """Score map saved on the move day or within SCORE_MAP_LAG_DAYS after it."""
    future = next((point for point in points if point["date"] >= later["date"] and point["scores"]), None)
    if future is None or future["date"] > later["date"] + timedelta(days=SCORE_MAP_LAG_DAYS):
        return None, None, False
    score_map = {}
    for key, value in future["scores"].items():
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                continue
        score_map[key] = value
    for row in log_rows:
        if row.get("class") != course or row.get("baseline"):
            continue
        seen = _parse_day(row.get("first_seen"))
        if seen and seen > later["date"]:
            score_map.pop(insights.slug(row.get("title")), None)
    return score_map, future, bool(future.get("scores_trimmed"))


def _log_matches_assignment(row, assignment):
    """True when a scored-log row is this gradebook row, including after a retitle."""
    if insights.slug(row.get("title")) == insights.slug(assignment.get("description")):
        return True
    if insights.slug(row.get("key")) and insights.slug(row.get("key")) == insights.slug(assignment.get("description")):
        return True
    identity = score_match.assignment_score_identity(assignment)
    category = score_match.title_key(row.get("category"))
    due = str(row.get("due") or "")[:10]
    possible = score_match.points_token(row.get("possible"))
    if (
        identity["category"]
        and category
        and identity["category"] == category
        and identity["due"]
        and due
        and identity["due"] == due
        and identity["possible"] is not None
        and possible is not None
        and score_match.points_token(identity["possible"]) == possible
    ):
        return True
    number = str(row.get("number") or "").strip()
    return bool(number and identity["number"] and number == identity["number"])


def _changes_against(earlier_scores, later_scores, student, class_meta):
    """(new title keys, prior points, how many later scores matched the gradebook)."""
    new_keys = []
    prior_scores = {}
    matched = 0
    for assignment in assignments_for_class(student, class_meta):
        current = score_match.lookup_saved_score(later_scores, assignment)
        if current is None:
            continue
        matched += 1
        key = insights.slug(assignment.get("description"))
        old = score_match.lookup_saved_score(earlier_scores, assignment) if earlier_scores else None
        if old is None:
            new_keys.append(key)
        elif (old["earned"], old["possible"]) != (current["earned"], current["possible"]):
            prior_scores[key] = (old["earned"], old["possible"])
    return new_keys, prior_scores, matched


def _logged_new_keys(log_rows, course, move_day, student, class_meta, score_map):
    """Title keys of gradebook rows the log first saw on the move day and the map still has."""
    keys = []
    for assignment in assignments_for_class(student, class_meta):
        if score_match.lookup_saved_score(score_map, assignment) is None:
            continue
        for row in log_rows:
            if row.get("baseline"):
                continue
            if row.get("class") != course and _norm_class(row.get("class")) != _norm_class(course):
                continue
            if _parse_day(row.get("first_seen")) != move_day:
                continue
            if _log_matches_assignment(row, assignment):
                keys.append(insights.slug(assignment.get("description")))
                break
    return keys


def _finish_explain(model, course, earlier, later, new_keys, prior_scores, trimmed, matched):
    if model is None:
        return None, REASON_NO_WEIGHTS
    fact = insights.explain_move(
        model, course, earlier["pct"], later["pct"], earlier["date"].isoformat(),
        new_keys, prior_scores, trimmed,
    )
    if fact is None:
        return None, REASON_SMALL
    if fact.get("coverage_trimmed") or trimmed:
        return None, REASON_TRIMMED
    if not fact.get("causes") and fact.get("coverage") is None:
        if new_keys or prior_scores:
            return None, REASON_UNMATCHED
        if matched:
            return None, REASON_SAME
        return None, REASON_UNMATCHED
    if not insights_writer.cause_allowed(fact):
        return None, REASON_ESTIMATE
    lines = [line for line in (_impact_line(cause) for cause in fact.get("causes") or []) if line]
    return (lines or None), (None if lines else REASON_ESTIMATE)


def _explain(class_meta, student, course, earlier, later, points, log_rows):
    if earlier.get("scores_trimmed") or later.get("scores_trimmed"):
        return None, REASON_TRIMMED
    if earlier.get("scores") and later.get("scores"):
        new_keys, prior_scores, matched = _changes_against(
            earlier["scores"], later["scores"], student, class_meta,
        )
        if matched == 0:
            return None, REASON_UNMATCHED
        model = _model_for(class_meta, student, later["scores"])
        return _finish_explain(model, course, earlier, later, new_keys, prior_scores, False, matched)
    score_map, _future, trimmed = _map_for_move(points, later, log_rows, course)
    if trimmed:
        return None, REASON_TRIMMED
    if not score_map:
        return None, None
    new_keys = _logged_new_keys(log_rows, course, later["date"], student, class_meta, score_map)
    if not new_keys:
        return None, REASON_UNMATCHED
    model = _model_for(class_meta, student, score_map)
    return _finish_explain(model, course, earlier, later, new_keys, {}, False, 1)


def _norm_class(name):
    return insights.slug(name)


def _move_view(class_meta, student, course, earlier, later, log_rows, today, points):
    impacts, reason = _explain(class_meta, student, course, earlier, later, points, log_rows) if class_meta is not None else (None, None)
    missing = None if impacts else _missing_text(earlier, later, log_rows, course, reason)
    recent = later["date"] >= today - timedelta(days=RECENT_DAYS - 1)
    return {
        "date": later["date"].isoformat(),
        "when": weekday_date(later["date"]) if recent else short_date(later["date"]),
        "from_letter": earlier["letter"],
        "from_percent": earlier["rounded"],
        "to_letter": later["letter"],
        "to_percent": later["rounded"],
        "direction": "up" if later["pct"] > earlier["pct"] else "down",
        "impacts": impacts or [],
        "missing": None if impacts else missing,
    }


def _log_rows(scored_log, student_key):
    students = (scored_log or {}).get("students") or {}
    entry = students.get(str(student_key)) or {}
    return [row for row in entry.get("items") or [] if isinstance(row, dict)]


def _weak_spots(class_meta):
    insight = (class_meta or {}).get("counted_insight") or {}
    spots = []
    for category in insight.get("categories") or []:
        if not isinstance(category, dict) or category.get("perc") is None:
            continue
        counts = bool(category.get("counts"))
        perc = category.get("perc")
        spots.append({
            "name": category.get("name") or "",
            "percent": js_round(float(perc)) if perc is not None else None,
            "weight": category.get("weight_pct"),
            "counts": counts,
            "kind": category.get("kind") or "",
        })
    spots.sort(key=lambda s: (s["percent"] is None, s["percent"] if s["percent"] is not None else 999, s["name"]))
    return spots


def _trend_note(flagged, drops, points, today):
    if not points:
        return ""
    if flagged and points[0]["rounded"] >= 99:
        word = "drop" if drops == 1 else "drops"
        return f"{points[0]['rounded']}% in September, then {_count(drops)} later {word}."
    if flagged:
        word = "drop" if drops == 1 else "drops"
        return f"{_count(drops).capitalize()} {word}. Has not come back."
    recent = [(earlier, later) for earlier, later in _moves(points) if later["date"] >= today - timedelta(days=RECENT_DAYS - 1)]
    if recent and points[-1]["pct"] + 1 < max(point["pct"] for point in points) and points[-1]["pct"] > points[0]["pct"]:
        return f"Rose into a {recent[0][1]['letter']}, then down {WEEKDAYS[points[-1]['date'].weekday()]}."
    if points[-1]["rounded"] >= points[0]["rounded"] + 3 and points[-1]["letter"] != points[0]["letter"]:
        return f"Up from a {points[0]['letter']}."
    if not _moves(points):
        return "Steady."
    if len(recent) == 1 and recent[0][1]["pct"] < recent[0][0]["pct"] and recent[0][1]["letter"] != points[0]["letter"]:
        return "One drop."
    return ""


def _count(number):
    return {1: "one", 2: "two"}.get(number, str(number))


def _summary(classes):
    flagged = [item for item in classes if item["decline"]]
    sentences = []
    if not flagged:
        sentences.append("No multi-week decline.")
    elif len(flagged) == 1:
        sentences.append("One class is in a multi-week decline.")
    else:
        sentences.append(f"{_count(len(flagged)).capitalize()} classes are in a multi-week decline.")
    if flagged:
        worst = max(flagged, key=lambda item: item["under_high"])
        times = "once" if worst["drop_steps"] == 1 else "twice" if worst["drop_steps"] == 2 else f"{worst['drop_steps']} times"
        sentences.append(
            f"{worst['course']} fell {times} and is still a {worst['letter']}, "
            f"about {js_round(worst['under_high'])} points under its high."
        )
        for item in flagged:
            if item is worst:
                continue
            if item["fell_this_week"]:
                sentences.append(f"{item['course']} fell again this week.")
    rising = [item for item in classes if item["rose"] and not item["decline"]]
    if rising:
        rising.sort(key=lambda item: item["series"][-1]["pct"] - item["series"][0]["pct"], reverse=True)
        sentences.append(f"{rising[0]['course']} moved up.")
    if not flagged:
        bare = [
            item for item in classes
            if item["recent"] and any(move["direction"] == "down" and move["from_letter"] != move["to_letter"] and not move["impacts"] for move in item["recent"])
        ]
        if bare:
            move = next(move for move in bare[0]["recent"] if move["direction"] == "down" and not move["impacts"])
            missing = move.get("missing") or ""
            saved = "not saved" in missing or "before the scored log" in missing
            tail = "and the impact was not saved." if saved else "and the point share isn’t shown."
            sentences.append(
                f"{bare[0]['course']} fell once, from {_article(move['from_letter'])} {move['from_letter']} "
                f"to {_article(move['to_letter'])} {move['to_letter']}, "
                f"{tail}"
            )
        named = bare[0] if bare else None
        slipped = [
            item for item in classes
            if item is not named and any(
                move["from_letter"] == "A" and move["to_letter"] != "A" for move in item["recent"]
            )
        ]
        if slipped:
            sentences.append(f"{slipped[0]['course']} slipped off an A.")
    return " ".join(sentences)


def _class_block(course, class_meta, student, points, log_rows, today):
    flagged, drops, under = decline_flag(points, today)
    moves = [
        _move_view(class_meta, student, course, earlier, later, log_rows, today, points)
        for earlier, later in _moves(points)
        if earlier["letter"] != later["letter"] or abs(later["rounded"] - earlier["rounded"]) >= 1
    ]
    # Timeline hides sub-3-point same-letter wiggles. Recent keeps every shown change.
    window = today - timedelta(days=RECENT_DAYS - 1)
    recent = [move for move in moves if date.fromisoformat(move["date"]) >= window]
    earlier_moves = [
        move for move in moves
        if date.fromisoformat(move["date"]) < window
        and (move["from_letter"] != move["to_letter"] or abs(move["to_percent"] - move["from_percent"]) >= TIMELINE_POINTS)
    ]
    recent.sort(key=lambda move: move["date"], reverse=True)
    earlier_moves.sort(key=lambda move: move["date"], reverse=True)
    current = points[-1]
    fell_this_week = any(move["direction"] == "down" and date.fromisoformat(move["date"]) >= window for move in recent)
    rose = current["rounded"] >= points[0]["rounded"] + 3 and not flagged
    return {
        "course": course,
        "letter": current["letter"],
        "percent": current["rounded"],
        "decline": flagged,
        "drop_steps": drops,
        "under_high": under,
        "fell_this_week": fell_this_week,
        "rose": rose,
        "note": _trend_note(flagged, drops, points, today),
        "series": [{"date": point["date"].isoformat(), "pct": round(point["pct"], 1)} for point in points],
        "was_now": was_now(points, today),
        "recent": recent,
        "earlier": earlier_moves,
        "weak_spots": _weak_spots(class_meta),
    }


def _by_course(student):
    found = {}
    for class_meta in student.get("classes") or []:
        name = (class_meta.get("course_name") or "").strip()
        if name:
            found[name] = class_meta
    return found


def build_student(student, snapshots, log_rows, today):
    courses = _by_course(student)
    classes = []
    for course, points in ((name, _series(snapshots, name)) for name in courses):
        if not points or points[-1]["letter"] is None:
            continue
        if points[-1]["pct"] is None:
            continue
        classes.append(_class_block(course, courses.get(course), student, points, log_rows, today))
    classes = [item for item in classes if item["series"]]
    def rank(item):
        recent_drop = 0 if any(move["direction"] == "down" for move in item["recent"]) else 1
        return (0 if item["decline"] else 1, recent_drop, -item["under_high"], item["course"])
    classes.sort(key=rank)
    return {
        "name": student.get("name") or "",
        "sn": str(student.get("sn") or ""),
        "summary": _summary(classes),
        "classes": classes,
    }


def build_progress(history, scored_log, students, today=None):
    """View model for the progress page. `students` is the latest grade payload's list."""
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    built = []
    stored = (history or {}).get("students") or {}
    for student in students or []:
        key = str(student.get("sn") or "")
        entry = stored.get(key) or {}
        snapshots = entry.get("snapshots") or []
        if not snapshots and entry.get("name"):
            pass
        built.append(build_student(student, snapshots, _log_rows(scored_log, key), today))
    return {"as_of": today.isoformat(), "students": built}
