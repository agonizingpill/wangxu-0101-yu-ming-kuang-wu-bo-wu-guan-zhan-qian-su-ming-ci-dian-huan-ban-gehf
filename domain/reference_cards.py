"""Offline quick-reference cards for front-desk mineral recognition.

A card is one answer taken from a signed dictionary edition.  Several original
lookup slips share a card only when their answers are identical.  Ambiguous and
retired wordings are answered from the signed dictionary as well.  Cards never
name a physical cabinet, so a missing card or a cabinet question has to wait
for a network connection.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import combinations
import json
import math

from runtime.dispatch import canonical
from runtime.errors import BusinessError

from domain import glossary, label_resolution, museum_types as types


CARD_ID = "CARD-{:02d}"
FALLBACK_LIMIT = 5
LIMIT_FIELDS = ("limit", "count", "cards", "card_count", "max_cards")
DISCARD_REASON = {
    "unlisted": "No signed dictionary entry recognizes this wording",
    "outside_context": "The recognized wording falls outside the stated region and hall",
}
LOCATION_MARKERS = ("where", "which cabinet", "cabinet", "case", "柜", "哪", "在哪", "位置", "展厅")


# --------------------------------------------------------------------------- answers

def _species(conn, codes):
    if not codes:
        return []
    marks = ",".join("?" for _ in codes)
    rows = conn.execute(
        f"SELECT code,label FROM mineral_species WHERE code IN ({marks}) ORDER BY code", tuple(sorted(codes)),
    ).fetchall()
    return [{"code": row["code"], "label": row["label"]} for row in rows]


def interpret(conn, edition, query, region, hall):
    """Return ``(answer, None)`` for a card-worthy answer, or ``(None, reason)``."""
    request = types.SearchInput(query, types.AliasScope(region, hall), 10, None)
    rewrite = label_resolution.rewrite(conn, edition, request)
    owners = sorted(rewrite["owners"])
    retired = sorted(rewrite["retired_names"])
    if owners:
        minerals = _species(conn, owners)
        if len(owners) > 1:
            answer = {"kind": "ambiguous", "minerals": minerals,
                      "missing_context": list(rewrite["missing_context"])}
        else:
            answer = {"kind": "mineral", "mineral": minerals[0], "minerals": minerals}
        if retired:
            answer["retired_names"] = retired
        return answer, None
    if retired:
        # A retired wording is still answered by the signed dictionary: it names
        # a historical label but must never fall back to a live short word.
        return {"kind": "retired", "retired_names": retired, "minerals": []}, None
    reason = "outside_context" if rewrite["spans"] and all(
        span["outside_context"] for span in rewrite["spans"]) else "unlisted"
    return None, reason


def answer_key(answer):
    return sha256(canonical(answer).encode()).hexdigest()


def minerals_of(answer):
    return sorted({item["code"] for item in answer.get("minerals", [])})


def question_key(answer):
    """What a card can carry: the mineral identification only, never a location."""
    return answer_key({
        "kind": answer["kind"],
        "minerals": minerals_of(answer),
        "missing_context": answer.get("missing_context"),
        "retired_names": answer.get("retired_names"),
    })


# --------------------------------------------------------------------------- phrasing pool

def _original_slips(conn):
    """Distinct original slips with their request counts, from online lookups."""
    counts = Counter()
    for row in conn.execute("SELECT query_text,canonical_result FROM label_lookups ORDER BY rowid"):
        try:
            context = json.loads(row["canonical_result"]).get("context") or {}
        except (ValueError, TypeError):
            context = {}
        key = (row["query_text"], context.get("region", "GLOBAL"), context.get("hall", "ALL"))
        counts[key] += 1
    return counts


def _late_slips(conn):
    counts = Counter()
    for row in conn.execute("SELECT query_text,region,hall FROM card_uses ORDER BY rowid"):
        counts[(row["query_text"], row["region"], row["hall"])] += 1
    return counts


def _phrasing_counts(conn):
    total = _original_slips(conn)
    total.update(_late_slips(conn))
    return total


def build_candidates(conn, edition):
    groups = {}
    discards = []
    total_requests = 0
    for (query, region, hall), requests in sorted(_phrasing_counts(conn).items()):
        total_requests += requests
        answer, reason = interpret(conn, edition, query, region, hall)
        if answer is None:
            discards.append({
                "query_text": query, "region": region, "hall": hall, "requests": requests,
                "reason": reason, "detail": DISCARD_REASON[reason],
            })
            continue
        digest = question_key(answer)
        group = groups.get(digest)
        if group is None:
            group = groups[digest] = {
                "answer": answer, "answer_digest": digest,
                "phrasings": [], "requests": 0, "minerals": minerals_of(answer),
            }
        group["phrasings"].append({
            "query_text": query, "region": region, "hall": hall, "requests": requests,
        })
        group["requests"] += requests
    return [groups[key] for key in sorted(groups)], discards, total_requests


# --------------------------------------------------------------------------- selection

def _score(selected):
    """Coverage of distinct questions first, then distinct minerals, then volume."""
    phrasings = sum(len(group["phrasings"]) for group in selected)
    minerals = len({code for group in selected for code in group["minerals"]})
    requests = sum(group["requests"] for group in selected)
    return phrasings, minerals, requests


def _best_combination(groups, limit):
    candidates = sorted(groups, key=lambda group: group["answer_digest"])
    if len(candidates) <= limit:
        return list(candidates)
    if math.comb(len(candidates), limit) <= 250_000:
        best, best_score = None, None
        for chosen in combinations(candidates, limit):
            score = _score(chosen)
            if best_score is None or score > best_score:
                best, best_score = list(chosen), score
        return best or []
    # Keep a large historical pool responsive with a deterministic greedy pass.
    chosen, remaining = [], list(candidates)
    while remaining and len(chosen) < limit:
        remaining.sort(key=lambda group: (*_marginal(group, chosen), group["answer_digest"]), reverse=True)
        chosen.append(remaining.pop(0))
    return chosen


def _marginal(group, chosen):
    seen = {(p["query_text"], p["region"], p["hall"])
            for item in chosen for p in item["phrasings"]}
    covered = sum(1 for p in group["phrasings"]
                  if (p["query_text"], p["region"], p["hall"]) not in seen)
    minerals = {code for item in chosen for code in item["minerals"]}
    new_minerals = len([code for code in group["minerals"] if code not in minerals])
    return covered, new_minerals, group["requests"]


def _ordered(groups):
    return sorted(groups, key=lambda group: (
        -len(group["phrasings"]), -len(group["minerals"]), -group["requests"], group["answer_digest"],
    ))


def calculate(conn, edition, limit):
    groups, discards, total_requests = build_candidates(conn, edition)
    selected = _ordered(_best_combination(groups, limit))
    covered_phrasings = sum(len(group["phrasings"]) for group in selected)
    covered_requests = sum(group["requests"] for group in selected)
    minerals = sorted({code for group in selected for code in group["minerals"]})
    return {
        "edition": edition["id"],
        "edition_digest": edition["content_digest"],
        "limit": limit,
        "cards": [
            {
                "id": None, "slot": place, "edition": edition["id"],
                "answer": group["answer"], "answer_digest": group["answer_digest"],
                "phrasings": group["phrasings"], "requests": group["requests"],
                "minerals": group["minerals"], "usable": True,
            }
            for place, group in enumerate(selected, 1)
        ],
        "discards": discards,
        "coverage": {
            "total_phrasings": covered_phrasings + len(discards),
            "covered_phrasings": covered_phrasings,
            "total_requests": total_requests,
            "covered_requests": covered_requests,
            "discarded_phrasings": len(discards),
            "minerals": minerals,
            "mineral_count": len(minerals),
        },
    }


# --------------------------------------------------------------------------- persisted cards

def _row_card(conn, row):
    phrasings = [
        dict(item) for item in conn.execute(
            "SELECT query_text,region,hall,requests FROM card_phrasings WHERE card=? "
            "ORDER BY query_text,region,hall", (row["id"],),
        )
    ]
    answer = json.loads(row["answer"])
    return {
        "id": row["id"], "edition": row["edition"], "status": row["status"],
        "answer": answer, "answer_digest": row["answer_digest"],
        "phrasings": phrasings, "requests": sum(item["requests"] for item in phrasings),
        "minerals": minerals_of(answer), "usable": row["status"] == "active",
        "withdrawn_reason": row["withdrawn_reason"],
        "withdrawn_detail": json.loads(row["withdrawn_detail"]) if row["withdrawn_detail"] else None,
    }


def active_cards(conn, edition=None):
    condition, params = "status='active'", ()
    if edition is not None:
        condition += " AND edition=?"
        params = (edition["id"],)
    return [row for row in conn.execute(
        f"SELECT * FROM reference_cards WHERE {condition} ORDER BY id", params,
    )]


def _next_identifier(conn):
    highest = 0
    for row in conn.execute("SELECT id FROM reference_cards"):
        tail = row["id"].rsplit("-", 1)[-1]
        if tail.isdigit():
            highest = max(highest, int(tail))
    return highest + 1


def _withdraw(conn, card, reason, detail):
    conn.execute(
        "UPDATE reference_cards SET status='withdrawn',withdrawn_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),"
        "withdrawn_reason=?,withdrawn_detail=? WHERE id=? AND status='active'",
        (reason, canonical(detail), card["id"]),
    )


def _phrasings_of(conn, card):
    return [
        dict(item) for item in conn.execute(
            "SELECT query_text,region,hall FROM card_phrasings WHERE card=? ORDER BY query_text,region,hall",
            (card["id"],),
        )
    ]


def _current_digest(conn, edition, phrasing):
    answer, reason = interpret(conn, edition, phrasing["query_text"], phrasing["region"], phrasing["hall"])
    return (None, reason) if answer is None else (question_key(answer), None)


def _reconcile(conn, edition):
    """Withdraw every live card whose printed answer the current edition re-judges.

    A card that merely falls outside this pack's count stays usable: the printed
    card still gives the signed answer, and the librarian chooses the pack size.
    """
    withdrawn = []
    for row in active_cards(conn):
        changed = [
            phrasing for phrasing in _phrasings_of(conn, row)
            if _current_digest(conn, edition, phrasing)[0] != row["answer_digest"]
        ]
        if changed:
            _withdraw(conn, row, "answer_changed", {"phrasings": changed})
            withdrawn.append({"id": row["id"], "reason": "answer_changed", "phrasings": changed})
    return withdrawn


def prepare(conn, body, role):
    edition = _edition(conn, body)
    limit = _limit(body)
    plan = calculate(conn, edition, limit)
    withdrawn = _reconcile(conn, edition)
    live = defaultdict(list)
    for row in active_cards(conn):
        live[row["answer_digest"]].append(row)
    next_id = _next_identifier(conn)
    for group in plan["cards"]:
        rows = live.get(group["answer_digest"])
        if rows:
            card = rows[0]
            conn.execute("UPDATE reference_cards SET edition=? WHERE id=?", (edition["id"], card["id"]))
        else:
            card_id = CARD_ID.format(next_id)
            next_id += 1
            conn.execute(
                "INSERT INTO reference_cards(id,edition,answer,answer_digest,status) VALUES (?,?,?,?,'active')",
                (card_id, edition["id"], canonical(group["answer"]), group["answer_digest"]),
            )
            card = conn.execute("SELECT * FROM reference_cards WHERE id=?", (card_id,)).fetchone()
        # An answer is shared across its phrasings; the card's printed answer
        # is refreshed from the current signed edition when it is carried over.
        conn.execute("UPDATE reference_cards SET answer=? WHERE id=?",
                     (canonical(group["answer"]), card["id"]))
        wanted = {(phrase["query_text"], phrase["region"], phrase["hall"]) for phrase in group["phrasings"]}
        for old in _phrasings_of(conn, card):
            if (old["query_text"], old["region"], old["hall"]) not in wanted:
                conn.execute(
                    "DELETE FROM card_phrasings WHERE card=? AND query_text=? AND region=? AND hall=?",
                    (card["id"], old["query_text"], old["region"], old["hall"]),
                )
        for phrase in group["phrasings"]:
            conn.execute(
                "INSERT INTO card_phrasings(card,query_text,region,hall,requests) VALUES (?,?,?,?,?) "
                "ON CONFLICT(card,query_text,region,hall) DO UPDATE SET requests=max(requests,excluded.requests)",
                (card["id"], phrase["query_text"], phrase["region"], phrase["hall"], phrase["requests"]),
            )
        group["id"] = card["id"]
    conn.execute(
        "INSERT INTO reference_card_plans(edition,requested_limit,card_ids,discards,total_requests,"
        "covered_requests,mineral_count,created_by) VALUES (?,?,?,?,?,?,?,?)",
        (edition["id"], limit, canonical([group["id"] for group in plan["cards"]]), canonical(plan["discards"]),
         plan["coverage"]["total_requests"], plan["coverage"]["covered_requests"],
         plan["coverage"]["mineral_count"], role),
    )
    return {
        "preview": False, "issued": True,
        **plan,
        "cards": [
            {**_row_card(conn, conn.execute("SELECT * FROM reference_cards WHERE id=?", (group["id"],)).fetchone()),
             "slot": place}
            for place, group in enumerate(plan["cards"], 1)
        ],
        "withdrawn": withdrawn,
    }


def preview(conn, body, _role):
    edition = _edition(conn, body)
    return {"preview": True, "issued": False, **calculate(conn, edition, _limit(body))}


def _edition(conn, body):
    code = body.get("edition")
    if code is None:
        return glossary.edition(conn)
    row = glossary.edition(conn, types.identifier(code, "edition"))
    if row["state"] != "current":
        raise BusinessError("Quick-reference cards follow the signed current edition")
    return row


def _limit(body):
    for field in LIMIT_FIELDS:
        if field in body:
            return types.integer(body[field], field, 1, 100)
    return FALLBACK_LIMIT


# --------------------------------------------------------------------------- lookup

def _asks_location(query):
    folded = types.normalized(query)
    return any(marker in folded for marker in LOCATION_MARKERS)


def lookup(conn, body, _role):
    if "query" not in body:
        raise BusinessError("A card lookup needs the visitor question", 422)
    query = types.name(body["query"], "query", hi=160)
    scope = types.AliasScope.read(body)
    edition = glossary.edition(conn) if "edition" not in body else _edition(conn, body)
    answer, reason = interpret(conn, edition, query, scope.region, scope.hall)
    matching, detail = [], None
    if answer is not None:
        digest = question_key(answer)
        matching = [_row_card(conn, row) for row in active_cards(conn, edition)
                    if row["answer_digest"] == digest]
        if not matching:
            detail = "This question is not printed on any currently usable card"
    else:
        detail = DISCARD_REASON[reason]
    discarded = [] if answer is not None else [{
        "query_text": query, "region": scope.region, "hall": scope.hall, "reason": reason, "detail": detail,
    }]
    state = "card" if matching else ("missing" if answer is not None else "discarded")
    return {
        "query": query, "context": {"region": scope.region, "hall": scope.hall},
        "edition": edition["id"], "edition_digest": edition["content_digest"],
        "state": state, "cards": matching, "available": matching, "discards": discarded,
        "reason": reason, "detail": detail,
        # A card identifies a mineral, never a cabinet; asking for a location
        # or finding no card means waiting for a network connection.
        "online_required": state != "card" or _asks_location(query),
        "cabinet_offline": False,
    }


def listing(conn, body, _role):
    status = body.get("status", "active")
    types.enum_value(status, "status", {"active", "withdrawn", "all"})
    if status == "all":
        rows = conn.execute("SELECT * FROM reference_cards ORDER BY id").fetchall()
    else:
        rows = conn.execute("SELECT * FROM reference_cards WHERE status=? ORDER BY id", (status,)).fetchall()
    return {"cards": [_row_card(conn, row) for row in rows], "count": len(rows)}


# --------------------------------------------------------------------------- withdrawal

def reconcile(conn, body, _role):
    edition = _edition(conn, body)
    kept, withdrawn = [], []
    for row in active_cards(conn):
        changed = [
            phrasing for phrasing in _phrasings_of(conn, row)
            if _current_digest(conn, edition, phrasing)[0] != row["answer_digest"]
        ]
        if changed:
            _withdraw(conn, row, "answer_changed", {"phrasings": changed})
            withdrawn.append({"id": row["id"], "reason": "answer_changed", "phrasings": changed})
        else:
            if row["edition"] != edition["id"]:
                conn.execute("UPDATE reference_cards SET edition=? WHERE id=?", (edition["id"], row["id"]))
            kept.append({"id": row["id"]})
    return {"edition": edition["id"], "withdrawn": withdrawn, "kept": kept}


def reconcile_current(conn):
    """Background pass: withdraw cards the signed current edition has re-judged."""
    edition = glossary.edition(conn)
    return reconcile(conn, {}, None)["withdrawn"]


def worker_once(conn):
    reconcile_current(conn)


# --------------------------------------------------------------------------- late slips

def _find_card(conn, query, region, hall):
    """The printed card that carried this exact question, preferring a live one."""
    return conn.execute(
        "SELECT DISTINCT c.* FROM card_phrasings p JOIN reference_cards c ON c.id=p.card "
        "WHERE p.query_text=? AND p.region=? AND p.hall=? "
        "ORDER BY (c.status='active') DESC,c.id DESC", (query, region, hall),
    ).fetchall()


def record_use(conn, body, role):
    reference = body.get("request_id", body.get("request"))
    if reference is None:
        raise BusinessError("A late slip needs its desk request number", 422)
    ref = types.identifier(reference, "request_id")
    query = body.get("query", body.get("query_text"))
    if query is None:
        raise BusinessError("A late slip needs the original visitor question", 422)
    query = types.name(query, "query", hi=160)
    scope = types.AliasScope.read(body)
    supplied = body.get("card", body.get("card_id"))
    if supplied is not None:
        supplied = types.identifier(supplied, "card")
    previous = conn.execute("SELECT * FROM card_uses WHERE request_id=?", (ref,)).fetchone()
    if previous:
        if (previous["query_text"], previous["region"], previous["hall"]) != (query, scope.region, scope.hall):
            raise BusinessError("Late slip number is attached to a different card use")
        if supplied is not None and supplied != previous["card"]:
            raise BusinessError("Late slip number is attached to a different card")
        return {"request_id": ref, "card": previous["card"], "recorded": False,
                "query_text": previous["query_text"], "region": previous["region"],
                "hall": previous["hall"], "card_edition": previous["card_edition"], "requests": 0}
    if supplied is not None:
        card = conn.execute("SELECT * FROM reference_cards WHERE id=?", (supplied,)).fetchone()
        if card is None:
            raise BusinessError("Reference card not found", 404)
    else:
        rows = _find_card(conn, query, scope.region, scope.hall)
        if not rows:
            raise BusinessError("No printed card carried this late slip's question", code="no_card")
        card = rows[0]
    conn.execute(
        "INSERT INTO card_uses(request_id,card,query_text,region,hall,card_edition) VALUES (?,?,?,?,?,?)",
        (ref, card["id"], query, scope.region, scope.hall, card["edition"]),
    )
    conn.execute(
        "INSERT INTO card_phrasings(card,query_text,region,hall,requests) VALUES (?,?,?,?,1) "
        "ON CONFLICT(card,query_text,region,hall) DO UPDATE SET requests=requests+1",
        (card["id"], query, scope.region, scope.hall),
    )
    return {"request_id": ref, "card": card["id"], "recorded": True, "query_text": query,
            "region": scope.region, "hall": scope.hall, "card_edition": card["edition"], "requests": 1}
