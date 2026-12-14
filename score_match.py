"""Pair a saved score with a gradebook row after a retitle. Stdlib only.

A score map keeps the title key older snapshots used. The assignment number,
when Aeries has one, is the stable id. Otherwise category + due date + points
possible. An older map that stored none of those can still match on a unique
due date + points possible.
"""

import json
import re
from datetime import datetime


def title_key(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def due_iso(value):
    raw = (value or "").strip()
    if not raw:
        return ""
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return raw[:10]
    try:
        return datetime.strptime(raw, "%m/%d/%Y").date().isoformat()
    except ValueError:
        return ""


def score_parts(value):
    """(earned, possible, due, number, category) from one stored score entry.

    Older entries are [earned, possible] or [earned, possible, due]. The number
    is the fourth slot. The category is the fifth, and only when the number is blank.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    due = ""
    number = ""
    category = ""
    if len(value) > 2 and value[2] not in (None,):
        due = str(value[2])
    if len(value) > 3 and value[3] not in (None, ""):
        number = str(value[3]).strip()
    if len(value) > 4 and value[4] not in (None, ""):
        category = str(value[4]).strip()
    return value[0], value[1], due, number, category


def score_entries(scores):
    entries = []
    if not isinstance(scores, dict):
        return entries
    for key, value in scores.items():
        parts = score_parts(value)
        if parts is None:
            continue
        earned, possible, due, number, category = parts
        entries.append({
            "key": key.split("|", 1)[0],
            "earned": earned,
            "possible": possible,
            "due": due,
            "number": number,
            "category": title_key(category),
        })
    return entries


def points_token(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number.is_integer():
        return int(number)
    return round(number, 4)


def _unique_index(entries, token_of):
    """token -> index. A token shared by two entries maps to None so it cannot pair."""
    found = {}
    for index, entry in enumerate(entries):
        token = token_of(entry)
        if token is None or token == "":
            continue
        found[token] = None if token in found else index
    return found


def _category_token(entry):
    possible = points_token(entry.get("possible"))
    category = entry.get("category") or ""
    due = entry.get("due") or ""
    if category and due and possible is not None:
        return (category, due, possible)
    return None


def _due_points_token(entry):
    possible = points_token(entry.get("possible"))
    due = entry.get("due") or ""
    if due and possible is not None:
        return (due, possible)
    return None


def assignment_score_identity(assignment):
    """The fields a score map uses to recognize this gradebook row on another day."""
    return {
        "key": title_key(assignment.get("description")),
        "earned": assignment.get("points_earned"),
        "possible": assignment.get("points_possible"),
        "due": due_iso(assignment.get("due_date")),
        "number": str(assignment.get("number") or "").strip(),
        "category": title_key(assignment.get("category")),
    }


def _due_agrees(prior, current):
    return not prior.get("due") or not current.get("due") or prior["due"] == current["due"]


def pair_score_entries(prior_entries, current_entries):
    """Map each current index to a prior index.

    Assignment number first, then category + due + points possible, then the title
    when the due dates do not disagree, then a unique due + points possible.
    """
    pairs = {}
    used = set()

    def take(current_index, prior_index):
        if prior_index is None or prior_index in used or current_index in pairs:
            return
        pairs[current_index] = prior_index
        used.add(prior_index)

    prior_number = _unique_index(prior_entries, lambda entry: entry.get("number") or None)
    current_number = _unique_index(current_entries, lambda entry: entry.get("number") or None)
    for index, entry in enumerate(current_entries):
        if entry.get("number") and current_number.get(entry["number"]) == index:
            take(index, prior_number.get(entry["number"]))

    prior_category = _unique_index(prior_entries, _category_token)
    current_category = _unique_index(current_entries, _category_token)
    for index, entry in enumerate(current_entries):
        token = _category_token(entry)
        if token is not None and current_category.get(token) == index:
            take(index, prior_category.get(token))

    prior_title = _unique_index(prior_entries, lambda entry: entry.get("key") or None)
    for index, entry in enumerate(current_entries):
        if index in pairs or not entry.get("key"):
            continue
        prior_index = prior_title.get(entry["key"])
        if prior_index is None or not _due_agrees(prior_entries[prior_index], entry):
            continue
        take(index, prior_index)

    prior_due = _unique_index(prior_entries, _due_points_token)
    current_due = _unique_index(current_entries, _due_points_token)
    for index, entry in enumerate(current_entries):
        token = _due_points_token(entry)
        if token is not None and current_due.get(token) == index:
            take(index, prior_due.get(token))
    return pairs


def lookup_saved_score(scores, assignment):
    """The stored score entry for this assignment, or None when it is not in the map."""
    entries = score_entries(scores)
    if not entries:
        return None
    pairs = pair_score_entries(entries, [assignment_score_identity(assignment)])
    prior_index = pairs.get(0)
    if prior_index is None:
        return None
    return entries[prior_index]
