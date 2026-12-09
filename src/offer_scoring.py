"""Calculate auditable offer scores without changing stored procurement data"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

if __package__:
    from . import database
else:
    import database

Method = Literal["lowest_price_ratio", "completeness", "cost_breakdown", "manual"]
RULES = {
    "lowest_price_ratio": "Najniższa porównywalna cena / cena oferty × 100",
    "completeness": "100 − 25 punktów za każdy brak, minimum 0",
    "cost_breakdown": "Rozbicie ceny 100 punktów, ryczałt 50 punktów",
}


class Criterion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    key: str = Field(min_length=1)
    weight: Decimal = Field(
        ge=0, le=100, description="Waga w procentach, np. 40 oznacza 40%"
    )
    method: Method
    rule: str = Field(default="", description="Zasady przyznawania punktów dla metody manual")
    comparison_basis: str = Field(
        default="", description="Wspólny zakres, okres, waluta i jednostka dla cen porównywalnych"
    )


    @field_validator("weight", mode="before")
    @classmethod
    def accept_percent_text(cls, value):
        # Accept percent labels from existing tenders and scenario inputs
        if isinstance(value, str) and value.strip().endswith("%"):
            return value.strip()[:-1].strip().replace(",", ".")
        return value


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    value: Decimal | Literal["itemized", "lump_sum"] | None = None
    source: str = Field(default="", description="Źródło i uzasadnienie, np. nazwa PDF i strona")


class OfferAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    offer_id: int = Field(gt=0)
    inputs: dict[str, Evidence] = Field(default_factory=dict)
    exclusion_reason: str = ""


DEFAULT_CRITERIA = (
    Criterion(key="price", weight=35, method="lowest_price_ratio"),
    Criterion(key="completeness", weight=15, method="completeness"),
    Criterion(key="cost_transparency", weight=10, method="cost_breakdown"),
    Criterion(key="payment_terms", weight=10, method="manual"),
    Criterion(key="delivery_time", weight=10, method="manual"),
)


def stored_criteria(settings):
    # Older tenders store a simple map of criterion names to weights
    if isinstance(settings, dict) and "scoring" in settings:
        rows = settings["scoring"]
        if not isinstance(rows, list) or not rows:
            raise ValueError("Pole scoring musi zawierać niepustą listę kryteriów.")
        return [Criterion.model_validate(row) for row in rows]
    if not isinstance(settings, dict):
        raise ValueError("Nie można odczytać kryteriów przetargu. Podaj tabelę oceny.")
    return [
        Criterion(key=key, weight=weight, method="manual")
        for key, weight in settings.items()
        if key != "regula_punktacji"
    ]


def validated_inputs(rules, assessments, offer_ids):
    by_offer = {}
    for assessment in assessments:
        if assessment.offer_id not in offer_ids:
            raise ValueError(f"Oferta {assessment.offer_id} nie należy do przetargu.")
        if assessment.offer_id in by_offer:
            raise ValueError(f"Powtórzona ocena oferty {assessment.offer_id}.")
        by_offer[assessment.offer_id] = assessment

        for key, evidence in assessment.inputs.items():
            if key not in rules:
                raise ValueError(f"Nieznane kryterium {key}.")
            value = evidence.value
            if value is None:
                continue
            method = rules[key].method
            if method == "cost_breakdown":
                if value not in ("itemized", "lump_sum"):
                    raise ValueError(f"Kryterium {key} wymaga itemized albo lump_sum.")
                continue
            if not isinstance(value, Decimal) or not value.is_finite() or not 0 <= value <= 10**24:
                raise ValueError(f"Kryterium {key} wymaga liczby z zakresu 0–10^24.")
            if method == "manual" and value > 100:
                raise ValueError(f"Kryterium {key} wymaga oceny od 0 do 100.")
            if method == "completeness" and value != value.to_integral_value():
                raise ValueError(f"Kryterium {key} wymaga całkowitej liczby braków.")
    return by_offer


def price_benchmarks(criteria, assessments):
    benchmarks = {}
    for criterion in criteria:
        if criterion.method != "lowest_price_ratio" or not criterion.comparison_basis:
            continue
        prices = [
            evidence.value
            for assessment in assessments.values()
            if not assessment.exclusion_reason
            and (evidence := assessment.inputs.get(criterion.key)) is not None
            and evidence.value is not None
            and evidence.source
        ]
        if prices:
            benchmarks[criterion.key] = min(prices)
    return benchmarks


def criterion_score(criterion, evidence, benchmark):
    if criterion.method == "manual" and not criterion.rule:
        return None, "Brak opisanej skali punktowej."
    if criterion.method == "lowest_price_ratio" and not criterion.comparison_basis:
        return None, "Brak wspólnej podstawy porównania cen."
    if evidence is None or evidence.value is None:
        return None, evidence.source if evidence and evidence.source else "Brak danych."
    if not evidence.source:
        return None, "Brak źródła lub uzasadnienia."

    value = evidence.value
    if criterion.method == "manual":
        return value, None
    if criterion.method == "completeness":
        return max(Decimal(0), Decimal(100) - 25 * value), None
    if criterion.method == "cost_breakdown":
        return Decimal(100 if value == "itemized" else 50), None
    if benchmark is None:
        return None, "Brak porównywalnej ceny referencyjnej."
    if value == 0:
        return Decimal(100), None
    return benchmark / value * 100, None


def rounded(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def evaluate_offer(offer, criteria, assessment, benchmarks):
    partial = Decimal(0)
    covered = Decimal(0)
    details = []
    for criterion in criteria:
        evidence = assessment.inputs.get(criterion.key)
        score, reason = criterion_score(criterion, evidence, benchmarks.get(criterion.key))
        contribution = None
        if score is not None:
            contribution = score * criterion.weight / 100
            partial += contribution
            covered += criterion.weight
        details.append({
            "criterion": criterion.key,
            "weight": float(criterion.weight),
            "rule": RULES.get(criterion.method, criterion.rule),
            "comparison_basis": criterion.comparison_basis or None,
            "input": evidence.model_dump(mode="json") if evidence else None,
            "score": rounded(score) if score is not None else None,
            "weighted_points": rounded(contribution) if contribution is not None else None,
            "missing_reason": reason,
        })

    return {
        "offer_id": offer["offer_id"],
        "supplier_name": offer["supplier_name"],
        "stored_terms": {
            key: offer[key]
            for key in ("amount_minor", "currency", "delivery_days", "warranty_months", "extra")
        },
        "criteria": details,
        "partial_points": rounded(partial) if any(item["score"] is not None for item in details) else None,
        "evaluated_weight": float(covered),
        "exclusion_reason": assessment.exclusion_reason or None,
        "rank": None,
    }


def compare(tender_id, criteria=None, assessments=None, criteria_confirmed=False):
    tender = database.get_tender_details(tender_id)
    if "error" in tender:
        return tender

    offers = database.get_tender_offers(tender_id)
    source = "scenario" if criteria is not None else "tender"
    selected = list(criteria) if criteria is not None else stored_criteria(tender["criteria"])
    if not selected:
        if criteria is not None:
            raise ValueError("Podaj co najmniej jedno kryterium scenariusza.")
        selected = list(DEFAULT_CRITERIA)
        source = "draft_defaults"

    rules = {criterion.key: criterion for criterion in selected}
    if len(rules) != len(selected):
        raise ValueError("Każde kryterium musi mieć unikalny klucz.")
    total_weight = sum(criterion.weight for criterion in selected)
    if total_weight > 100:
        raise ValueError("Suma wag przekracza 100%.")
    confirmed = source == "tender" or (source == "scenario" and criteria_confirmed)

    by_offer = validated_inputs(rules, assessments or [], {row["offer_id"] for row in offers})
    # Excluded offers cannot contribute scores or set the reference price
    for offer in offers:
        offer_id = offer["offer_id"]
        assessment = by_offer.get(offer_id)
        reason = assessment.exclusion_reason if assessment else ""
        if not reason and offer["status"] in ("REJECTED", "WITHDRAWN"):
            reason = "Oferta odrzucona." if offer["status"] == "REJECTED" else "Oferta wycofana."
        if reason:
            by_offer[offer_id] = OfferAssessment(offer_id=offer_id, exclusion_reason=reason)
    benchmarks = price_benchmarks(selected, by_offer)
    results = [
        evaluate_offer(
            offer,
            selected,
            by_offer.get(offer["offer_id"], OfferAssessment(offer_id=offer["offer_id"])),
            benchmarks,
        )
        for offer in offers
    ]

    # Rank only fully scored offers under a confirmed set of weights
    ranking = []
    if confirmed and total_weight == 100:
        eligible = [
            row for row in results
            if not row["exclusion_reason"] and row["evaluated_weight"] == 100
        ]
        eligible.sort(key=lambda row: (-row["partial_points"], row["offer_id"]))
        previous = None
        rank = 0
        for position, row in enumerate(eligible, start=1):
            points = row["partial_points"]
            if points != previous:
                rank = position
            row["rank"] = rank
            ranking.append({"rank": rank, "offer_id": row["offer_id"], "points": points})
            previous = points

    return {
        "tender_id": tender_id,
        "tender_name": tender["name"],
        "criteria_source": source,
        "scoring_guidance": (
            tender["criteria"].get("regula_punktacji")
            if source == "tender" and isinstance(tender["criteria"], dict)
            else None
        ),
        "criteria_confirmed": confirmed,
        "criteria": [item.model_dump(mode="json") for item in selected],
        "total_weight": float(total_weight),
        "price_benchmarks": {key: str(value) for key, value in benchmarks.items()},
        "offer_count": len(offers),
        "ranked_count": len(ranking),
        "excluded_count": sum(row["exclusion_reason"] is not None for row in results),
        "offers": results,
        "ranking": ranking,
    }
