"""Store confirmed comparison results as numbered versions and read them back"""

from contextlib import closing
import json

from pydantic import BaseModel, ConfigDict, Field

if __package__:
    from . import database, offer_scoring
else:
    import database
    import offer_scoring


class OfferComment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    offer_id: int = Field(gt=0)
    strengths: str = ""
    weaknesses: str = ""
    risks: str = ""
    recommendation: str = ""


def save(tender_id, criteria=None, assessments=None, criteria_confirmed=False, comments=None):
    # Recompute on the server so the stored result always matches compare_offers
    result = offer_scoring.compare(tender_id, criteria, assessments, criteria_confirmed)
    if "error" in result:
        return result
    if not result["offers"]:
        raise ValueError("Przetarg nie ma ofert do zapisania.")
    if not result["criteria_confirmed"] or result["total_weight"] != 100:
        raise ValueError("Zapisać można tylko porównanie z zatwierdzonymi wagami sumującymi się do 100%.")

    offer_ids = {row["offer_id"] for row in result["offers"]}
    by_offer = {}
    for comment in comments or []:
        if comment.offer_id not in offer_ids:
            raise ValueError(f"Oferta {comment.offer_id} nie należy do przetargu.")
        if comment.offer_id in by_offer:
            raise ValueError(f"Powtórzony komentarz do oferty {comment.offer_id}.")
        by_offer[comment.offer_id] = comment

    shared = {
        "criteria_source": result["criteria_source"],
        "criteria": result["criteria"],
        "price_benchmarks": result["price_benchmarks"],
        "offer_count": result["offer_count"],
        "ranked_count": result["ranked_count"],
        "ranking": result["ranking"],
    }
    with closing(database.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        version = conn.execute(
            """
            SELECT COALESCE(MAX(s.evaluation_version), 0) + 1
            FROM OfferSummaries s JOIN Offers o USING (offer_id) WHERE o.tender_id = ?
            """,
            (tender_id,),
        ).fetchone()[0]
        for offer in result["offers"]:
            comment = by_offer.get(offer["offer_id"], OfferComment(offer_id=offer["offer_id"]))
            snapshot = {
                **shared,
                "rank": offer["rank"],
                "evaluated_weight": offer["evaluated_weight"],
                "exclusion_reason": offer["exclusion_reason"],
                "details": offer["criteria"],
                "stored_terms": offer["stored_terms"],
            }
            conn.execute(
                """
                INSERT INTO OfferSummaries (
                    offer_id, evaluation_version, total_score, strengths, weaknesses,
                    risks, recommendation, criteria_snapshot
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    offer["offer_id"], version, offer["partial_points"],
                    comment.strengths or None, comment.weaknesses or None,
                    comment.risks or None, comment.recommendation or None,
                    json.dumps(snapshot, ensure_ascii=False, allow_nan=False),
                ),
            )
    return {
        "tender_id": tender_id,
        "version": version,
        "saved_offers": len(result["offers"]),
        "ranking": result["ranking"],
    }


SUMMARY_QUERY = """
    SELECT s.*, o.tender_id, o.supplier_id, sp.name AS supplier_name
    FROM OfferSummaries s
    JOIN Offers o USING (offer_id)
    JOIN Suppliers sp USING (supplier_id)
"""


def offer_row(row):
    snapshot = json.loads(row["criteria_snapshot"] or "{}")
    return {
        "offer_id": row["offer_id"],
        "supplier_name": row["supplier_name"],
        "rank": snapshot.get("rank"),
        "total_score": row["total_score"],
        "evaluated_weight": snapshot.get("evaluated_weight"),
        "exclusion_reason": snapshot.get("exclusion_reason"),
        "criteria": snapshot.get("details", []),
        "stored_terms": snapshot.get("stored_terms"),
        "strengths": row["strengths"],
        "weaknesses": row["weaknesses"],
        "risks": row["risks"],
        "recommendation": row["recommendation"],
    }, snapshot


def ranking_order(offer):
    return (offer["rank"] is None, offer["rank"] or 0, -(offer["total_score"] or 0), offer["offer_id"])


def version_summary(version, rows):
    offers = sorted((offer_row(row)[0] for row in rows), key=ranking_order)
    winner = offers[0] if offers and offers[0]["rank"] == 1 else None
    return {
        "version": version,
        "evaluated_at": max(row["evaluated_at"] for row in rows),
        "offer_count": len(offers),
        "ranked_count": sum(offer["rank"] is not None for offer in offers),
        "winner": {key: winner[key] for key in ("offer_id", "supplier_name", "total_score")} if winner else None,
    }


def grouped(rows):
    versions = {}
    for row in rows:
        versions.setdefault(row["evaluation_version"], []).append(row)
    return versions


def get_results(tender_id, version=None):
    tender = database.get_tender_details(tender_id)
    if "error" in tender:
        return tender
    with closing(database.get_connection()) as conn:
        rows = conn.execute(
            SUMMARY_QUERY + " WHERE o.tender_id = ? ORDER BY s.evaluation_version, s.offer_id",
            (tender_id,),
        ).fetchall()
    versions = grouped(rows)
    base = {"tender_id": tender_id, "tender_name": tender["name"], "tender_status": tender["status"]}
    if not versions:
        return {**base, "versions": [], "version": None, "offers": [], "criteria": []}
    selected = max(versions) if version is None else version
    if selected not in versions:
        return {"error": f"Przetarg {tender_id} nie ma wyników w wersji {version}."}

    offers, snapshot = [], {}
    for row in versions[selected]:
        offer, snapshot = offer_row(row)
        offers.append(offer)
    offers.sort(key=ranking_order)
    return {
        **base,
        "versions": [version_summary(number, versions[number]) for number in sorted(versions, reverse=True)],
        "version": selected,
        "evaluated_at": max(row["evaluated_at"] for row in versions[selected]),
        "criteria": snapshot.get("criteria", []),
        "criteria_source": snapshot.get("criteria_source"),
        "price_benchmarks": snapshot.get("price_benchmarks", {}),
        "offers": offers,
    }


def list_results():
    tenders = database.list_all_tenders()
    with closing(database.get_connection()) as conn:
        rows = conn.execute(SUMMARY_QUERY + " ORDER BY o.tender_id, s.evaluation_version").fetchall()
    by_tender = {}
    for row in rows:
        by_tender.setdefault(row["tender_id"], []).append(row)

    summaries = []
    for tender in tenders:
        versions = grouped(by_tender.get(tender["tender_id"], []))
        latest = version_summary(max(versions), versions[max(versions)]) if versions else None
        summaries.append({
            "tender_id": tender["tender_id"],
            "name": tender["name"],
            "status": tender["status"],
            "version_count": len(versions),
            "latest": latest,
        })
    return summaries
