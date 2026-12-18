"""Evidence-bound LaneSure formulas, independent of scenario IDs and answer keys."""

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
from .access import ToolFailure
from .calculations import completed_months


def money(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite() or not 0 <= result <= Decimal("1e12"):
            raise ValueError
        return result
    except (InvalidOperation, ValueError):
        raise ToolFailure("invalid_record", "A monetary field is missing, negative or outside the supported range") from None


class ClaimCalculator:
    def __init__(self, settings, database):
        self.settings, self.database = settings, database

    def rules(self, start):
        try:
            rules = json.loads(self.settings.rules_file.read_text())
        except (OSError, ValueError):
            raise ToolFailure("rules_unavailable", "Reviewed claim rules are not configured") from None
        matches = [v for v in rules["versions"] if v["start_from"] <= start <= v["start_through"]]
        if len(matches) != 1:
            raise ToolFailure("rules_unavailable", "Policy start date is outside the reviewed rules; retrieve the applicable wording/addendum")
        version = matches[0]
        for file in [version["file"], rules["addons_file"], rules["materials_file"]]:
            path = self.settings.data_dir / "documents" / file
            if not path.is_file() or sha256(path.read_bytes()).hexdigest() != rules["source_sha256"].get(file):
                raise ToolFailure("rules_unavailable", "A rule source is missing or changed under DATA_DIR; review and regenerate the rule manifest")
        return rules, version

    def calculate(self, principal, claim_no):
        claim, policy, items, history = self.database.claim_context(principal, claim_no)
        rules, version = self.rules(policy["start_date"])
        try:
            start, end = date.fromisoformat(policy["start_date"]), date.fromisoformat(policy["end_date"])
            loss = date.fromisoformat(claim["loss_date"])
            registration = date.fromisoformat(policy["registration_date"])
            intimation = date.fromisoformat(claim["intimation_date"])
        except (TypeError, ValueError):
            raise ToolFailure("invalid_record", "Claim contains a missing or invalid date") from None
        if not start <= loss <= end or intimation < loss:
            raise ToolFailure("record_conflict", "Claim dates conflict with the policy period or loss date")
        age = completed_months(registration, loss)
        idv, voluntary = money(policy["idv"]), money(policy["voluntary_deductible"])
        if not idv or not items:
            raise ToolFailure("missing_data", "Positive IDV and claim items are required")
        engine_cc = policy["engine_cc"]
        if not isinstance(engine_cc, (int, float)) or engine_cc <= 0:
            raise ToolFailure("rules_unavailable", "No reviewed deductible rule for missing/electric engine capacity")
        compulsory = money(version["deductible_small"] if engine_cc <= rules["engine_threshold_cc"] else version["deductible_large"])
        addons = {a.strip() for a in (policy["addons"] or "").split(",") if a.strip()}
        if addons - {"ZD", "CON", "EP"}:
            raise ToolFailure("rules_unavailable", "Policy contains an unrecognised add-on")
        if claim["cause"] not in {"collision", "flood_body", "flood_engine"}:
            raise ToolFailure("rules_unavailable", "Cause is outside the reviewed calculation rules")
        if claim["cause"] == "flood_engine" and "EP" not in addons:
            raise ToolFailure("coverage_review_required", "Engine water damage is excluded without Engine Protect; review admissible items under clause E4")
        warnings = []
        if claim["status"] == "rejected":
            raise ToolFailure("coverage_review_required", "A rejected claim requires review before estimating entitlement")
        if str(policy["wording_version"]).lower() != version["version"]:
            warnings.append("Stored wording version differs from the version determined by policy start date; start date governs.")
        ordinal = None
        zd = False
        if "ZD" in addons:
            if registration > start or completed_months(registration, start) > rules["zd_max_age_months"] or (start.year - registration.year > 5 or (start.year - registration.year == 5 and (start.month, start.day) > (registration.month, registration.day))):
                raise ToolFailure("record_conflict", "Nil Depreciation was sold outside the add-on's five-year eligibility rule; review required")
            eligible = [h for h in history if h["status"] != "rejected" and start.isoformat() <= h["intimation_date"] <= end.isoformat()]
            if claim["status"] == "rejected":
                raise ToolFailure("coverage_review_required", "A rejected claim requires review before estimating entitlement")
            before = sum(h["intimation_date"] < claim["intimation_date"] for h in eligible)
            same = sum(h["intimation_date"] == claim["intimation_date"] for h in eligible)
            if before < rules["zd_claim_limit"] < before + same:
                raise ToolFailure("record_conflict", "Same-day intimations leave Nil Depreciation claim order ambiguous")
            ordinal = before + 1
            zd = ordinal <= rules["zd_claim_limit"]
        # All input values are validated before summing or choosing the total-loss path.
        clean_items = []
        for item in items:
            if item["action"] not in {"replace", "repair"}:
                raise ToolFailure("rules_unavailable", "Unsupported claim-item action")
            material = item["material"].lower()
            if material not in rules["material_rates"] and material not in {"metal", "consumable"}:
                raise ToolFailure("rules_unavailable", "Unsupported material; retrieve surveyor guidance")
            clean_items.append((item, material, money(item["part_cost"]), money(item["labour_cost"])))
        gross = sum((cost + labour for _, _, cost, labour in clean_items), Decimal(0))
        total_loss = gross > idv * Decimal(rules["total_loss_threshold"])
        parts, labour, consumables, depreciation = (Decimal(0) for _ in range(4))
        breakdown = []
        for item, material, cost, work in clean_items:
            labour += work
            if material == "consumable":
                consumables += cost
                rate = Decimal(0)
                payable_part = Decimal(0)
            else:
                if item["action"] == "repair":
                    rate = Decimal(0)
                elif material == "metal":
                    rate = next(Decimal(b["rate"]) for b in rules["metal_bands"] if age <= b["through_months"])
                else:
                    rate = Decimal(version["plastic_rate"] if material in {"plastic", "rubber", "nylon"} else rules["material_rates"][material])
                if zd and material not in rules["zd_excluded_materials"]:
                    rate = Decimal(0)
                loss_value = cost * rate
                depreciation += loss_value
                payable_part = cost - loss_value
                parts += payable_part
            breakdown.append({"item_id": item["item_id"], "part_name": item["part_name"],
                "material": material, "part_cost": str(cost), "labour": str(work),
                "depreciation_rate": str(rate), "part_after_depreciation": str(payable_part)})
        consumables_paid = consumables if "CON" in addons else Decimal(0)
        if version["consumables_cap"] is not None:
            consumables_paid = min(consumables_paid, money(version["consumables_cap"]))
        base = idv if total_loss else parts + labour + consumables_paid
        payable = max(Decimal(0), base - compulsory - voluntary).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if not total_loss:
            payable = min(payable, idv)
        file = version["file"]
        sources = [f"{file}, clauses A1-A3, B1, B5, C3-C8; Schedules A and B",
                   "database: claims, policies, claim_items"]
        if addons:
            sources.append(f'{rules["addons_file"]}, clauses N1-N5, K1-K2, P1-P2')
            sources.append("database: claims (policy-year claim history)")
        if any(m == "fibreglass" for _, m, _, _ in clean_items):
            sources.append(f'{rules["materials_file"]}, material classification')
        return {"claim_no": claim_no, "value": int(payable), "currency": "INR", "wording_version": version["version"],
            "settlement_basis": "constructive_total_loss" if total_loss else "repair",
            "vehicle_age_completed_months": age, "nil_depreciation_applies": zd,
            "nil_depreciation_claim_ordinal": ordinal, "gross_repair_cost": str(gross),
            "parts_after_depreciation": str(parts), "depreciation": str(depreciation), "labour": str(labour),
            "consumables_claimed": str(consumables), "consumables_paid": str(consumables_paid),
            "compulsory_deductible": str(compulsory), "voluntary_deductible": str(voluntary),
            "items": breakdown, "sources": sources, "warnings": warnings,
            "qualification": "Policy-based estimate conditional on claim admissibility and verified item costs; does not approve a claim. Total-loss settlement uses IDV rather than item subtotals."}
