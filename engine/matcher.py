import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Union


class MatchLevel(Enum):
    FULL = "fully_qualifies"
    PARTIAL = "almost_qualifies"
    NO = "does_not_qualify"


@dataclass
class RuleResult:
    rule_field: str
    passed: bool
    confidence: str
    source: str
    reason: str


@dataclass
class SchemeResult:
    scheme_id: str
    scheme_name: str
    match_level: MatchLevel
    confidence_score: float
    rules_evaluated: list[RuleResult] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    ambiguity_warnings: list[str] = field(default_factory=list)
    documents_needed: list[str] = field(default_factory=list)
    prerequisites: list[str] = field(default_factory=list)
    prerequisite_suggestions: list[str] = field(default_factory=list)
    status: str = "active"


@dataclass
class UserProfile:
    # === Core demographics ===
    age: Optional[int] = None
    gender: Optional[str] = None
    state: Optional[str] = None
    caste_category: Optional[str] = None
    marital_status: Optional[str] = None
    residency: Optional[str] = None  # "resident_indian" / "nri"
    disability: Optional[bool] = None
    disability_percentage: Optional[int] = None

    # === Economic ===
    annual_income: Optional[float] = None
    occupation: Optional[Union[str, list]] = None  # BUG FIX: allow list
    bank_account: Optional[bool] = None
    aadhaar: Optional[bool] = None
    bpl_listed: Optional[bool] = None
    family_size: Optional[int] = None

    # === Land / Housing ===
    land_ownership: Optional[bool] = None
    land_area_hectares: Optional[float] = None
    residence_type: Optional[str] = None  # "rural" / "urban"
    owns_pucca_house: Optional[bool] = None

    # === Scheme-specific fields (expanded from schemes.json) ===
    family_category: Optional[str] = None  # for exclusion checks
    existing_lpg_connection: Optional[bool] = None
    pregnancy_or_lactating: Optional[bool] = None
    previous_housing_benefit: Optional[bool] = None
    previous_credit_scheme: Optional[bool] = None
    statutory_social_security: Optional[bool] = None
    vending_certificate: Optional[bool] = None
    ulb_survey_identified: Optional[bool] = None
    letter_of_recommendation: Optional[bool] = None
    school_type: Optional[str] = None
    enterprise_type: Optional[str] = None
    loan_default: Optional[bool] = None
    entity_type: Optional[str] = None
    entity_age: Optional[int] = None
    annual_turnover: Optional[float] = None
    innovation_scalability: Optional[bool] = None
    willingness_unskilled_manual: Optional[bool] = None
    destitute: Optional[bool] = None
    scholarship_other_source: Optional[bool] = None
    notified_crop_in_notified_area: Optional[bool] = None
    accounts_per_child: Optional[int] = None
    loan_purpose: Optional[str] = None
    entity_origin: Optional[str] = None
    registration_fee: Optional[float] = None

    # fields can be None = unknown, triggers follow-up question


def load_schemes(path="data/schemes.json"):
    with open(path) as f:
        return json.load(f)["schemes"]


# ---------------------------------------------------------------------------
# BUG FIX: occupation matching — handles list-valued profile fields,
# substring/alias matching for common occupation terms
# ---------------------------------------------------------------------------

OCCUPATION_ALIASES = {
    "farmer": ["farmer", "cultivator", "agriculturist", "retired_farmer", "kisan"],
    "daily_wage": ["daily_wage", "daily_labourer", "casual_labour", "wage_worker"],
    "construction_worker": ["construction_worker", "mason", "builder"],
    "domestic_worker": ["domestic_worker", "maid", "house_help"],
    "street_vendor": ["street_vendor", "hawker", "vendor", "thelewala"],
    "unorganized_worker": [
        "unorganized_worker", "daily_wage", "street_vendor", "domestic_worker",
        "construction_worker", "head_loader", "rickshaw_puller", "cobbler",
        "rag_picker", "washer", "beedi_worker", "handloom_worker",
        "farmer", "cultivator", "kisan", "landless_labourer",
    ],
}


def _occupation_matches(actual, expected_list):
    """Check if user's occupation(s) match any of the expected values.

    Handles:
    - actual as string or list
    - alias expansion (e.g. 'daily_wage' matches 'unorganized_worker')
    - substring containment (e.g. 'retired_farmer' contains 'farmer')
    """
    if actual is None:
        return None  # unknown

    actuals = actual if isinstance(actual, list) else [actual]
    actuals_lower = [a.lower().strip() for a in actuals]

    for exp in expected_list:
        exp_lower = exp.lower().strip()
        for act in actuals_lower:
            # Direct match
            if act == exp_lower:
                return True
            # Substring: 'retired_farmer' contains 'farmer'
            if exp_lower in act or act in exp_lower:
                return True
            # Alias expansion
            aliases = OCCUPATION_ALIASES.get(exp_lower, [])
            if act in aliases:
                return True
            # Reverse alias: user says 'daily_wage', scheme says 'unorganized_worker'
            for key, vals in OCCUPATION_ALIASES.items():
                if exp_lower == key and act in vals:
                    return True
    return False


# ---------------------------------------------------------------------------
# BUG FIX: evaluate_condition now handles nested condition groups
# ---------------------------------------------------------------------------

def evaluate_condition(condition: dict, profile: UserProfile) -> Union[RuleResult, list]:
    """Evaluate a single eligibility condition against a user profile.

    If the condition is a nested group (has 'operator' + 'conditions'),
    recursively evaluate and return a synthetic RuleResult.
    """

    # --- Nested condition group ---
    if "operator" in condition and "conditions" in condition:
        return evaluate_condition_group(condition, profile)

    field_name = condition["field"]
    op = condition["op"]
    expected = condition["value"]
    actual = getattr(profile, field_name, None)

    # If field is unknown, flag as ambiguous
    if actual is None:
        return RuleResult(
            rule_field=field_name,
            passed=False,
            confidence="unknown",
            source=condition.get("source", ""),
            reason=f"User did not provide '{field_name}'. Need to ask.",
        )

    # --- Operator evaluation ---
    if op == "eq":
        passed = actual == expected
    elif op == "gte":
        try:
            passed = float(actual) >= float(expected)
        except (TypeError, ValueError):
            passed = False
    elif op == "lte":
        try:
            passed = float(actual) <= float(expected)
        except (TypeError, ValueError):
            passed = False
    elif op == "includes":
        # BUG FIX: special handling for occupation with aliases
        if field_name == "occupation" and isinstance(expected, list):
            result = _occupation_matches(actual, expected)
            passed = bool(result) if result is not None else False
        elif isinstance(expected, list):
            # For other list fields (caste_category, school_type, etc.)
            if isinstance(actual, list):
                passed = bool(set(actual) & set(expected))
            else:
                passed = actual in expected
        else:
            passed = actual == expected
    elif op == "not_in":
        if isinstance(actual, list):
            passed = not bool(set(actual) & set(expected))
        else:
            passed = actual not in expected
    else:
        passed = False

    return RuleResult(
        rule_field=field_name,
        passed=passed,
        confidence=condition.get("confidence", "medium"),
        source=condition.get("source", ""),
        reason=f"{field_name}: {'PASS' if passed else 'FAIL'} "
               f"(actual={actual}, expected {op} {expected})",
    )


# ---------------------------------------------------------------------------
# BUG FIX: AND/OR operator logic for condition groups
# ---------------------------------------------------------------------------

def evaluate_condition_group(group: dict, profile: UserProfile) -> RuleResult:
    """Evaluate a group of conditions joined by AND or OR.

    Returns a single synthetic RuleResult summarising the group.
    """
    operator = group.get("operator", "AND")
    conditions = group.get("conditions", [])

    if operator == "REFERENCE":
        # Reference to another scheme — skip, can't evaluate in isolation
        ref = conditions[0].get("value", "unknown") if conditions else "unknown"
        return RuleResult(
            rule_field="reference_scheme",
            passed=False,
            confidence="unknown",
            source="",
            reason=f"References scheme '{ref}'. Evaluate that scheme separately.",
        )

    sub_results = [evaluate_condition(c, profile) for c in conditions]
    # Flatten any nested lists (shouldn't happen, but defensive)
    flat = []
    for r in sub_results:
        if isinstance(r, list):
            flat.extend(r)
        else:
            flat.append(r)

    passed_list = [r for r in flat if r.passed]
    failed_list = [r for r in flat if not r.passed and r.confidence != "unknown"]
    unknown_list = [r for r in flat if r.confidence == "unknown"]

    if operator == "AND":
        group_passed = len(failed_list) == 0 and len(unknown_list) == 0
        # If all known pass but some unknown, partial
        if len(failed_list) == 0 and len(unknown_list) > 0:
            conf = "unknown"
        elif group_passed:
            conf = "high"
        else:
            conf = "high"
    elif operator == "OR":
        group_passed = len(passed_list) > 0
        if group_passed:
            conf = "high"
        elif len(unknown_list) > 0 and len(failed_list) == len(flat) - len(unknown_list):
            # All known ones failed, some unknown — maybe
            group_passed = False
            conf = "unknown"
        else:
            conf = "high"
    else:
        group_passed = False
        conf = "low"

    fields = ", ".join(r.rule_field for r in flat)
    reasons = "; ".join(r.reason for r in flat)

    return RuleResult(
        rule_field=f"[{operator}: {fields}]",
        passed=group_passed,
        confidence=conf,
        source=flat[0].source if flat else "",
        reason=f"{operator} group ({'PASS' if group_passed else 'FAIL'}): {reasons}",
    )


# ---------------------------------------------------------------------------
# BUG FIX: match_scheme respects top-level AND/OR operator
# ---------------------------------------------------------------------------

def match_scheme(scheme: dict, profile: UserProfile) -> SchemeResult:
    """Match a single scheme against a user profile."""

    # Skip discontinued/merged schemes from active matching
    status = scheme.get("status", "active")

    elig = scheme["eligibility"]
    top_operator = elig.get("operator", "AND")

    # Handle REFERENCE schemes (e.g. pmay_plus → pmay_urban)
    if top_operator == "REFERENCE":
        return SchemeResult(
            scheme_id=scheme["id"],
            scheme_name=scheme["name"],
            match_level=MatchLevel.NO,
            confidence_score=0.0,
            gaps=["This scheme references another scheme's eligibility. "
                  f"See: {elig['conditions'][0].get('value', 'N/A')}"],
            ambiguity_warnings=scheme.get("ambiguity_flags", []),
            documents_needed=scheme.get("documents_required", []),
            prerequisites=scheme.get("prerequisites", []),
            status=status,
        )

    conditions = elig.get("conditions", [])
    results = [evaluate_condition(c, profile) for c in conditions]

    # Flatten
    flat_results = []
    for r in results:
        if isinstance(r, list):
            flat_results.extend(r)
        else:
            flat_results.append(r)

    passed = [r for r in flat_results if r.passed]
    failed = [r for r in flat_results if not r.passed and r.confidence != "unknown"]
    unknown = [r for r in flat_results if r.confidence == "unknown"]

    # --- Apply operator logic ---
    total = len(flat_results)
    if total == 0:
        score = 0.0
        level = MatchLevel.NO
    elif top_operator == "AND":
        pass_score = len(passed) / total if total else 0
        unknown_penalty = len(unknown) * 0.3 / total if total else 0
        score = round(max(0.0, pass_score - unknown_penalty), 2)

        if len(failed) == 0 and len(unknown) == 0:
            level = MatchLevel.FULL
        elif len(failed) == 0 and len(unknown) > 0:
            level = MatchLevel.PARTIAL
        elif len(failed) <= 1 and len(passed) > len(failed):
            level = MatchLevel.PARTIAL
        else:
            level = MatchLevel.NO
    elif top_operator == "OR":
        # OR: at least one condition passes → FULL
        if len(passed) > 0:
            score = round(len(passed) / total, 2)
            level = MatchLevel.FULL
        elif len(unknown) > 0:
            score = round(0.5 * len(unknown) / total, 2)
            level = MatchLevel.PARTIAL
        else:
            score = 0.0
            level = MatchLevel.NO
    else:
        score = 0.0
        level = MatchLevel.NO

    gaps = [f"Missing/failed: {r.rule_field} — {r.reason}" for r in failed + unknown]

    # --- Prerequisite suggestions ---
    prereq_suggestions = []
    if not getattr(profile, "bank_account", None):
        if any("bank_account" in (r.rule_field or "") for r in failed + unknown):
            prereq_suggestions.append(
                "Open a PM Jan Dhan Yojana account first (zero balance, any bank)"
            )
    if not getattr(profile, "aadhaar", None):
        if any("aadhaar" in (r.rule_field or "") for r in failed + unknown):
            prereq_suggestions.append("Obtain Aadhaar card (free, nearest enrollment centre)")

    return SchemeResult(
        scheme_id=scheme["id"],
        scheme_name=scheme["name"],
        match_level=level,
        confidence_score=score,
        rules_evaluated=flat_results,
        gaps=gaps,
        ambiguity_warnings=scheme.get("ambiguity_flags", []),
        documents_needed=scheme.get("documents_required", []),
        prerequisites=scheme.get("prerequisites", []),
        prerequisite_suggestions=prereq_suggestions,
        status=status,
    )


def match_all(
    profile: UserProfile,
    schemes_path="data/schemes.json",
    include_discontinued=False,
) -> list[SchemeResult]:
    """Match all schemes and return sorted results."""
    schemes = load_schemes(schemes_path)
    results = []
    for s in schemes:
        st = s.get("status", "active")
        if not include_discontinued and st in ("merged_into_pmjay", "discontinued", "discontinued_sep_2024"):
            continue
        results.append(match_scheme(s, profile))

    priority = {MatchLevel.FULL: 0, MatchLevel.PARTIAL: 1, MatchLevel.NO: 2}
    results.sort(key=lambda r: (priority[r.match_level], -r.confidence_score))
    return results


# ---------------------------------------------------------------------------
# Explainability
# ---------------------------------------------------------------------------

def explain_result(result: SchemeResult) -> str:
    """Generate human-readable explanation for a scheme match result."""
    lines = [
        f"Scheme: {result.scheme_name} ({result.scheme_id})",
        f"Status: {result.status}",
        f"Match:  {result.match_level.value}",
        f"Score:  {result.confidence_score}",
    ]
    lines.append("\nRule-by-rule breakdown:")
    for r in result.rules_evaluated:
        icon = "✓" if r.passed else ("?" if r.confidence == "unknown" else "✗")
        lines.append(f"  {icon} [{r.confidence}] {r.reason} (source: {r.source})")
    if result.gaps:
        lines.append("\nGaps:")
        for g in result.gaps:
            lines.append(f"  - {g}")
    if result.prerequisite_suggestions:
        lines.append("\n→ Prerequisite suggestions:")
        for p in result.prerequisite_suggestions:
            lines.append(f"  - {p}")
    if result.ambiguity_warnings:
        lines.append("\n⚠ Ambiguity warnings:")
        for a in result.ambiguity_warnings:
            lines.append(f"  - {a}")
    return "\n".join(lines)