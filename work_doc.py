"""Modular work document published to /v1/docs/aeries/work.

Holds the full-horizon assignment, upcoming, and completed work list for every
student with Classroom context (topic, rubric criteria titles, materials with
URLs, instructions <= 600 chars, submission state, turned_in_on, late, and
history summary) so `latest` stays slim while Upcoming and Done tabs have rich
per-item detail.
"""

import copy
from datetime import datetime, timezone

import classroom

WORK_DOC_PATH = "/v1/docs/aeries/work"
WORK_DOC_MAX_CHARS = 900_000
WORK_DOC_TARGET_CHARS = 860_000
WORK_INSTRUCTIONS_MAX_CHARS = 600


def _clip(text, limit=WORK_INSTRUCTIONS_MAX_CHARS):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _iso_day(value):
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        return text[:10]
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _parse_day(value):
    iso = _iso_day(value)
    if not iso:
        return None
    try:
        return datetime.strptime(iso, "%Y-%m-%d").date()
    except ValueError:
        return None


def _norm(value):
    return " ".join((value or "").strip().lower().split())


def _rubric_titles(raw_rubric):
    """Extract rubric criteria titles (and max_points when known)."""
    if not raw_rubric:
        return []
    criteria = raw_rubric.get("criteria") if isinstance(raw_rubric, dict) else raw_rubric
    if not isinstance(criteria, list):
        return []
    out = []
    for entry in criteria[:12]:
        if isinstance(entry, str):
            title = entry.strip()
            if title:
                out.append({"title": title})
        elif isinstance(entry, dict):
            title = (entry.get("title") or "").strip()
            if not title:
                continue
            row = {"title": title}
            if entry.get("max_points") is not None:
                row["max_points"] = entry["max_points"]
            out.append(row)
    return out


def _materials_list(raw_materials):
    """Compact materials list preserving {kind, title, url}."""
    out = []
    for m in (raw_materials or [])[:8]:
        if not isinstance(m, dict):
            continue
        title = (m.get("title") or "").strip()
        url = (m.get("url") or "").strip()
        kind = (m.get("kind") or "link").strip()
        if not title and not url:
            continue
        out.append({"kind": kind, "title": title, "url": url})
    return out


def _classroom_index(student):
    """Index full Classroom items by id and collect course metadata."""
    by_id = {}
    courses = []
    block = student.get("classroom")
    if not isinstance(block, dict):
        return by_id, courses
    for course in block.get("courses") or []:
        if not isinstance(course, dict):
            continue
        courses.append(course)
        for item in course.get("items") or []:
            if isinstance(item, dict) and item.get("id") is not None:
                by_id[str(item["id"])] = (course, item)
    return by_id, courses


def _scored_log_index(scored_log, student_sn):
    """Index first_seen dates from scored-log for this student."""
    out = {}
    if not isinstance(scored_log, dict):
        return out
    entry = (scored_log.get("students") or {}).get(str(student_sn))
    if not isinstance(entry, dict):
        return out
    for item in entry.get("items") or []:
        if not isinstance(item, dict):
            continue
        key = (_norm(item.get("class")), _norm(item.get("title")), _iso_day(item.get("due")))
        out[key] = item
    return out


def _history_summary(assignment, cr_item, log_entry):
    """Compact timeline summary for an item."""
    summary = {}
    assigned = _iso_day((assignment or {}).get("date_assigned"))
    completed = _iso_day((assignment or {}).get("date_completed"))
    if assigned:
        summary["assigned"] = assigned
    if completed:
        summary["completed"] = completed
    sub = (cr_item or {}).get("submission") if isinstance(cr_item, dict) else None
    if isinstance(sub, dict):
        if sub.get("turned_in_on"):
            summary["turned_in_on"] = _iso_day(sub.get("turned_in_on")) or sub.get("turned_in_on")
        events = []
        for h in (sub.get("history") or [])[:6]:
            if not isinstance(h, dict):
                continue
            ev = {k: h[k] for k in ("kind", "on", "state", "points_earned") if h.get(k) not in (None, "")}
            if ev:
                events.append(ev)
        if events:
            summary["events"] = events
    if isinstance(log_entry, dict):
        if log_entry.get("first_seen"):
            summary["scored_on"] = _iso_day(log_entry["first_seen"]) or log_entry["first_seen"]
        if log_entry.get("prior_earned") is not None:
            summary["prior_earned"] = log_entry["prior_earned"]
    return summary


def _aeries_bucket(assignment, today_date):
    if assignment.get("aeries_missing"):
        return "missing"
    if assignment.get("points_earned") is not None or (assignment.get("score_raw") or "").strip():
        return "done"
    due = _parse_day(assignment.get("due_date"))
    if due and due < today_date:
        return "waiting"
    return "upcoming"


def _classroom_bucket(item, today_date):
    kind = (item.get("type") or "assignment").strip().lower()
    if kind in ("material", "announcement"):
        return kind
    sub = item.get("submission") or {}
    state = (sub.get("state") or "").upper()
    if state == "RETURNED" or sub.get("assigned_grade") is not None:
        return "done"
    due = _parse_day(item.get("due"))
    if state == "TURNED_IN":
        return "waiting"
    if due and due < today_date:
        return "waiting"
    return "upcoming"


def _aeries_assignments_by_class(student):
    """Yield (class_name, period, assignment) pairs from raw gradebook or view."""
    groups = student.get("assignments_by_class")
    if isinstance(groups, list) and groups:
        for group in groups:
            if not isinstance(group, dict):
                continue
            cname = (group.get("class_name") or "").strip()
            period = group.get("period")
            for a in group.get("assignments") or []:
                if isinstance(a, dict):
                    yield cname, period, a
        return
    view = student.get("view") or {}
    for cls in view.get("classes") or []:
        if not isinstance(cls, dict):
            continue
        cname = (cls.get("course_name") or "").strip()
        period = cls.get("period")
        for a in cls.get("assignments") or []:
            if isinstance(a, dict):
                yield cname, period, a


def _build_student_work(student, today_date, scored_log=None):
    by_id, courses = _classroom_index(student)
    log_idx = _scored_log_index(scored_log, student.get("sn"))
    seen_cr_ids = set()
    items = []

    for idx, (class_name, period, assignment) in enumerate(_aeries_assignments_by_class(student)):
        title = (assignment.get("description") or assignment.get("name") or "").strip()
        if not title:
            continue
        cr_stamp = assignment.get("classroom") if isinstance(assignment.get("classroom"), dict) else {}
        cr_id = str(cr_stamp.get("id")) if cr_stamp.get("id") is not None else ""
        cr_course, cr_full = by_id.get(cr_id, (None, None))
        if cr_id:
            seen_cr_ids.add(cr_id)

        sub_full = (cr_full.get("submission") or {}) if isinstance(cr_full, dict) else {}
        state = sub_full.get("state") or cr_stamp.get("state") or ""
        state_label = sub_full.get("state_label") or cr_stamp.get("state_label") or ""
        turned_in_on = _iso_day(sub_full.get("turned_in_on") or cr_stamp.get("turned_in_on") or "")
        late = bool(sub_full.get("late") if "late" in sub_full else cr_stamp.get("late"))

        topic = ((cr_full or {}).get("topic") or cr_stamp.get("topic") or "").strip()
        rubric = _rubric_titles((cr_full or {}).get("rubric") or cr_stamp.get("rubric"))
        materials = _materials_list((cr_full or {}).get("materials") or cr_stamp.get("materials"))
        raw_instr = (
            cr_stamp.get("instructions")
            or (cr_full or {}).get("instructions")
            or cr_stamp.get("description")
            or (cr_full or {}).get("description")
            or ""
        )
        instructions = _clip(raw_instr, WORK_INSTRUCTIONS_MAX_CHARS)

        due_iso = _iso_day(assignment.get("due_date")) or _iso_day((cr_full or {}).get("due") or cr_stamp.get("due"))
        log_entry = log_idx.get((_norm(class_name), _norm(title), due_iso))
        history = _history_summary(assignment, cr_full, log_entry)

        row = {
            "id": f"a:{period}:{assignment.get('number') or idx}:{_norm(title)[:40]}",
            "source": "aeries+classroom" if (cr_stamp or cr_full) else "aeries",
            "class_name": class_name,
            "period": period,
            "title": title,
            "bucket": _aeries_bucket(assignment, today_date),
            "due_date": (assignment.get("due_date") or "").strip(),
            "due_iso": due_iso,
            "category": (assignment.get("category") or "").strip(),
            "points_earned": assignment.get("points_earned"),
            "points_possible": assignment.get("points_possible"),
            "percentage": assignment.get("percentage"),
            "score_raw": (assignment.get("score_raw") or "").strip(),
            "counts_toward_grade": assignment.get("counts_toward_grade"),
            "extra_credit": bool(assignment.get("extra_credit")),
            "aeries_missing": bool(assignment.get("aeries_missing")),
            "comment": _clip(assignment.get("comment") or "", 300),
            "topic": topic,
            "rubric": rubric,
            "materials": materials,
            "instructions": instructions,
            "submission": {"state": state, "state_label": state_label} if (state or state_label) else {},
            "turned_in_on": turned_in_on,
            "late": late,
            "link": (cr_full or {}).get("link") or cr_stamp.get("link") or "",
            "history": history,
        }
        items.append(_compact_item(row))

    # Add unmatched Classroom items (assignments, materials, announcements)
    for course in courses:
        class_name = (course.get("aeries_course_name") or course.get("name") or "").strip()
        period = course.get("aeries_period")
        for item in course.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "")
            if item_id and item_id in seen_cr_ids:
                continue
            title = (item.get("title") or "").strip()
            if not title:
                continue
            sub = item.get("submission") or {}
            state = sub.get("state") or ""
            state_label = sub.get("state_label") or ""
            due_iso = _iso_day(item.get("due"))
            row = {
                "id": f"c:{item_id or _norm(title)[:40]}",
                "source": "classroom",
                "class_name": class_name,
                "period": period,
                "title": title,
                "bucket": _classroom_bucket(item, today_date),
                "due_date": due_iso,
                "due_iso": due_iso,
                "points_possible": item.get("max_points"),
                "topic": (item.get("topic") or "").strip(),
                "rubric": _rubric_titles(item.get("rubric")),
                "materials": _materials_list(item.get("materials")),
                "instructions": _clip(item.get("instructions") or item.get("description") or "", WORK_INSTRUCTIONS_MAX_CHARS),
                "submission": {"state": state, "state_label": state_label} if (state or state_label) else {},
                "turned_in_on": _iso_day(sub.get("turned_in_on") or ""),
                "late": bool(sub.get("late")),
                "link": item.get("link") or "",
                "history": _history_summary(None, item, None),
            }
            items.append(_compact_item(row))

    # Sort deterministically: upcoming/missing/waiting by due_iso asc, done by due_iso desc
    items.sort(key=lambda r: (
        0 if r.get("bucket") in ("missing", "waiting", "upcoming") else 1,
        r.get("due_iso") or "9999-99-99",
        r.get("class_name") or "",
        r.get("title") or "",
    ))

    return {
        "sn": str(student.get("sn") or ""),
        "name": student.get("name") or "",
        "items": items,
    }


def _compact_item(row):
    """Drop empty optional fields while keeping core identity and truth booleans."""
    keep_always = {"id", "source", "class_name", "title", "bucket", "late"}
    out = {}
    for k, v in row.items():
        if k in keep_always or v not in (None, "", [], {}):
            out[k] = v
    return out


def _entry_has_classroom_detail(entry):
    """True if a previous work-doc student entry carries Classroom metadata or Classroom-only items."""
    if not isinstance(entry, dict):
        return False
    for item in entry.get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("source") in ("classroom", "aeries+classroom"):
            return True
        if item.get("topic") or item.get("rubric") or item.get("materials") or item.get("instructions"):
            return True
    return False


def build_work_doc(students, today=None, scored_log=None, existing_doc=None, failed_sns=None):
    """Build the modular /v1/docs/aeries/work document for all students.

    When a student's scrape failed (in ``failed_sns``) or was carried forward from
    the slim published ``latest`` copy without a Classroom block, reuse their
    previous work-doc entry from ``existing_doc`` so Classroom detail and
    Classroom-only items are not wiped out.
    """
    if isinstance(today, datetime):
        today_date = today.date()
    elif today is not None:
        today_date = today
    else:
        today_date = datetime.now(timezone.utc).date()

    failed_set = {str(sn) for sn in (failed_sns or []) if sn is not None}
    prev_by_sn = {}
    if isinstance(existing_doc, dict):
        for prev in existing_doc.get("students") or []:
            if isinstance(prev, dict) and prev.get("sn"):
                prev_by_sn[str(prev["sn"])] = prev

    built_students = []
    for s in (students or []):
        if not isinstance(s, dict):
            continue
        sn = str(s.get("sn") or "")
        prev = prev_by_sn.get(sn)
        carried_without_classroom = not isinstance(s.get("classroom"), dict) and _entry_has_classroom_detail(prev)
        if prev is not None and (sn in failed_set or carried_without_classroom):
            built_students.append(copy.deepcopy(prev))
        else:
            built_students.append(_build_student_work(s, today_date, scored_log=scored_log))

    doc = {
        "schema": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of": today_date.isoformat(),
        "students": built_students,
    }
    return doc


def fit_work_doc(doc, target=WORK_DOC_TARGET_CHARS, max_chars=WORK_DOC_MAX_CHARS):
    """Fit the modular work doc under family-data's cap. Returns (size, trimmed_steps)."""
    size = classroom.json_chars(doc)
    trimmed = []
    if size <= target:
        return size, trimmed

    def _done_items():
        for st in doc.get("students") or []:
            for item in st.get("items") or []:
                if item.get("bucket") == "done":
                    yield item

    steps = (
        ("done history events", lambda it: (it.get("history") or {}).pop("events", None)),
        ("done long instructions", lambda it: it.__setitem__("instructions", _clip(it.get("instructions") or "", 200)) if it.get("instructions") else None),
        ("done materials", lambda it: it.pop("materials", None)),
        ("done instructions", lambda it: it.pop("instructions", None)),
        ("done rubric", lambda it: it.pop("rubric", None)),
    )
    for name, fn in steps:
        if size <= target:
            break
        for item in _done_items():
            fn(item)
        trimmed.append(name)
        size = classroom.json_chars(doc)

    if trimmed:
        doc["trimmed"] = trimmed
    if size > max_chars:
        raise ValueError(f"work doc is {size} chars after trimming; cap is {max_chars}")
    return size, trimmed
