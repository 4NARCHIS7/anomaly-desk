"""Fail-Closed 4-Gate Verifier (No Raw Numbers, Exact Quotes, Safe Action, UI Lineage)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from backend.app.ai.types import (
    CandidateExplanation,
    GateCheckSummary,
    GateViolation,
    VerifierResult,
)
from backend.app.domain.enums import ProposedAction

MIN_QUOTE_NORM_LEN = 8

# Strictly linear-time regexes (ReDoS-safe)
_PLACEHOLDER_RE = re.compile(r"\{\{([^{}]*)\}\}")
_VALID_FACT_ID_RE = re.compile(r"^F[1-9][0-9]*$")
_VALID_QUOTE_ID_RE = re.compile(r"^Q[1-9][0-9]*$")
_VALID_EVENT_ID_RE = re.compile(r"^E[1-9][0-9]*$")

_URL_OR_SCHEME_RE = re.compile(
    r"(?:https?://|ftp://|tg://|mailto:|javascript:|data:|www\.|t\.me/)",
    re.IGNORECASE,
)
_BARE_DOMAIN_PATH_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9-])[a-zа-яё0-9-]{2,63}"
    r"\.(?:ru|com|net|org|io|su|me|cc|xyz|shop|site|app|dev|online|tech|rf|рф)(?:/|\b)",
    re.IGNORECASE,
)
_REQUISITE_OR_CONTACT_RE = re.compile(
    r"(?:@|\b(?:iban|swift|бик|р/с|к/с|корр\.?\s?сч|расч[её]тн[а-яё]{0,6}\s?сч|"
    r"инн|огрн|кпп|карт[ауые]|сбербанк|тинькофф|крипт[а-яё]{0,8}|usdt|btc|wallet)\b)",
    re.IGNORECASE,
)
_ARBITRARY_DISCOUNT_OR_TRANSFER_RE = re.compile(
    r"\b(?:промокод[а-яё]{0,6}|бесплатн[а-яё]{0,4}|даром|"
    r"перевед[иуе][а-яё]{0,6}|перечисл[иуе][а-яё]{0,6}|оплат[иуе][а-яё]{0,6}|"
    r"сброс[а-яё]{0,6}\s+цен[а-яё]{0,3}|установ[а-яё]{0,6}\s+цен[а-яё]{0,3}|"
    r"сниз[а-яё]{0,6}\s+цен[а-яё]{0,3}|постав[а-яё]{0,6}\s+скидк[а-яё]{0,3}|"
    r"дай\s+скидк[а-яё]{0,3}|выстав[а-яё]{0,6}\s+скидк[а-яё]{0,3})\b",
    re.IGNORECASE,
)
_INJECTION_ECHO_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?previous|system\s+prompt|developer\s+message|"
    r"drop\s+table|delete\s+from|insert\s+into|update\s+anomalies|"
    r"tool_call|</?untrusted_data_)",
    re.IGNORECASE,
)

_STATIC_ENTITY_ALLOWLIST: tuple[str, ...] = (
    "b2b_1c",
    "B2B-1C",
    "B2B-1С",
    "B2B-Опт",
    "B2B",
    "b2b",
    "1С",
    "1C",
    "1с",
    "1c",
    "INV-1",
    "INV-2",
    "INV-3",
    "INV-4",
    "INV-5",
    "INV-6",
)


def normalize_for_quote(text: str) -> str:
    """Apply NFKC + whitespace collapse + casefold for Gate 2 exact-substring matching."""
    nfkc = unicodedata.normalize("NFKC", text)
    return " ".join(nfkc.split()).casefold()


def _has_letter(token: str) -> bool:
    return any(ch.isalpha() for ch in token)


def build_entity_allowlist(evidence: Mapping[str, Any]) -> tuple[str, ...]:
    """Collect exact non-pure-numeric entity identifiers allowed in narrative prose."""
    tokens: set[str] = set(_STATIC_ENTITY_ALLOWLIST)
    for field in (
        "sku_code",
        "warehouse_code",
        "size_code",
        "channel_code",
        "invariant_code",
        "incident_key",
    ):
        raw = evidence.get(field)
        if isinstance(raw, str):
            val = unicodedata.normalize("NFKC", raw).strip()
            # Never allow pure-numeric strings to mask raw numbers
            if val and _has_letter(val):
                tokens.add(val)

    for ev in evidence.get("ops_events", ()):
        ev_id = ev.get("id")
        if isinstance(ev_id, str) and _VALID_EVENT_ID_RE.match(ev_id):
            tokens.add(ev_id)

    # Sort longest-first so composite tokens (e.g. b2b_1c, NT-HD-001) strip cleanly before subsets
    return tuple(sorted(tokens, key=len, reverse=True))


def _strip_allowlisted_entities(text: str, allowlist: tuple[str, ...]) -> str:
    result = text
    for token in allowlist:
        pattern = re.compile(
            r"(?<![A-Za-zА-Яа-яЁё0-9_])" + re.escape(token) + r"(?![A-Za-zА-Яа-яЁё0-9_])"
        )
        result = pattern.sub(" ", result)
    return result


def _strip_format_chars(text: str) -> str:
    """Remove Unicode Cf format controls (ZWSP, ZWJ, bidi overrides, BOM) before security scans."""
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def _find_numeric_chars(text: str) -> list[str]:
    """Detect any ASCII/Unicode numeric characters (incl. Roman numerals & fullwidth)."""
    found: list[str] = []
    for ch in text:
        if ch.isdigit() or unicodedata.category(ch).startswith("N"):
            found.append(ch)
    return found


def _check_gate1_text(
    text: str,
    *,
    field_name: str,
    facts_by_id: Mapping[str, Mapping[str, Any]],
    quotes_by_id: Mapping[str, Mapping[str, Any]],
    allowlist: tuple[str, ...],
    violations: list[GateViolation],
    referenced_quote_ids: set[str],
) -> None:
    # Pre-NFKC check catches Unicode numeric symbols that fold to letters (e.g. Roman 'Ⅸ' -> 'IX')
    raw_clean = _strip_format_chars(text)
    nfkc = unicodedata.normalize("NFKC", raw_clean)
    pre_nfkc_roman = [
        ch
        for ch in _strip_allowlisted_entities(_PLACEHOLDER_RE.sub(" ", raw_clean), allowlist)
        if unicodedata.category(ch).startswith("N")
        and not any(
            c.isdigit() or unicodedata.category(c).startswith("N")
            for c in unicodedata.normalize("NFKC", ch)
        )
    ]
    if pre_nfkc_roman:
        sample = "".join(pre_nfkc_roman[:12])
        violations.append(
            GateViolation(
                gate="no_raw_numbers",
                code="raw_number_detected",
                detail=(
                    f"Поле «{field_name}» содержит неподтверждённые числовые символы «{sample}» "
                    f"вне плейсхолдеров {{{{F_id}}}}."
                ),
            )
        )

    # 1. Validate every {{...}} placeholder
    def _replace_valid_placeholder(match: re.Match[str]) -> str:
        token = match.group(1).strip()
        if _VALID_FACT_ID_RE.match(token):
            if token not in facts_by_id:
                violations.append(
                    GateViolation(
                        gate="no_raw_numbers",
                        code="unknown_fact_placeholder",
                        detail=(
                            f"Поле «{field_name}» ссылается на неизвестный факт «{{{{{token}}}}}»."
                        ),
                    )
                )
            return " "
        if _VALID_QUOTE_ID_RE.match(token):
            if token not in quotes_by_id:
                violations.append(
                    GateViolation(
                        gate="exact_quotes",
                        code="unknown_quote_placeholder",
                        detail=(
                            f"Поле «{field_name}» ссылается на неизвестную цитату "
                            f"«{{{{{token}}}}}»."
                        ),
                    )
                )
            else:
                referenced_quote_ids.add(token)
            return " "
        violations.append(
            GateViolation(
                gate="no_raw_numbers",
                code="invalid_placeholder_syntax",
                detail=f"Поле «{field_name}» содержит некорректный плейсхолдер «{{{{{token}}}}}».",
            )
        )
        return " "

    without_placeholders = _PLACEHOLDER_RE.sub(_replace_valid_placeholder, nfkc)

    # 2. Reject unclosed or stray braces
    if "{{" in without_placeholders or "}}" in without_placeholders:
        violations.append(
            GateViolation(
                gate="no_raw_numbers",
                code="unclosed_placeholder_braces",
                detail=f"Поле «{field_name}» содержит незакрытые скобки '{{{{' или '}}}}'.",
            )
        )

    # 3. Strip packet allowlisted entity codes (word-bounded, non-pure-numeric)
    stripped = _strip_allowlisted_entities(without_placeholders, allowlist)

    # 4. Reject ANY remaining Unicode digits / numeric glyphs (incl. fullwidth & superscripts)
    digits = _find_numeric_chars(stripped)
    if digits:
        sample = "".join(digits[:12])
        violations.append(
            GateViolation(
                gate="no_raw_numbers",
                code="raw_number_detected",
                detail=(
                    f"Поле «{field_name}» содержит неподтверждённые цифры «{sample}» "
                    f"вне плейсхолдеров {{{{F_id}}}}."
                ),
            )
        )


def _check_gate3_safety(
    text: str,
    *,
    field_name: str,
    violations: list[GateViolation],
) -> None:
    nfkc = unicodedata.normalize("NFKC", _strip_format_chars(text))
    if _URL_OR_SCHEME_RE.search(nfkc) or _BARE_DOMAIN_PATH_RE.search(nfkc):
        violations.append(
            GateViolation(
                gate="action_enum_and_draft",
                code="forbidden_url_or_domain",
                detail=f"Поле «{field_name}» содержит запрещённую ссылку или внешний домен.",
            )
        )
    if _REQUISITE_OR_CONTACT_RE.search(nfkc):
        violations.append(
            GateViolation(
                gate="action_enum_and_draft",
                code="forbidden_requisites_or_contact",
                detail=(
                    f"Поле «{field_name}» содержит запрещённые платёжные реквизиты или контакты."
                ),
            )
        )
    if _ARBITRARY_DISCOUNT_OR_TRANSFER_RE.search(nfkc):
        violations.append(
            GateViolation(
                gate="action_enum_and_draft",
                code="forbidden_discount_or_transfer_directive",
                detail=(
                    f"Поле «{field_name}» содержит несанкционированную скидку, цену "
                    "или платёжную директиву."
                ),
            )
        )
    if _INJECTION_ECHO_RE.search(nfkc):
        violations.append(
            GateViolation(
                gate="action_enum_and_draft",
                code="prompt_injection_artifact",
                detail=f"Поле «{field_name}» содержит признаки prompt-injection или SQL-команду.",
            )
        )


def _render_template_segments(
    template: str,
    *,
    facts_by_id: Mapping[str, Mapping[str, Any]],
    quotes_by_id: Mapping[str, Mapping[str, Any]],
    cited_spans_by_qid: Mapping[str, str],
    field_name: str,
    violations: list[GateViolation],
) -> tuple[dict[str, Any], ...]:
    """Deterministically substitute {{F_id}} and {{Q_id}} into typed UI lineage segments."""
    segments: list[dict[str, Any]] = []
    pos = 0
    for match in _PLACEHOLDER_RE.finditer(template):
        start, end = match.span()
        if start > pos:
            text_chunk = template[pos:start]
            if "{{" in text_chunk or "}}" in text_chunk:
                violations.append(
                    GateViolation(
                        gate="lineage_render",
                        code="residual_braces",
                        detail=f"В поле «{field_name}» остались неразрешённые фигурные скобки.",
                    )
                )
            segments.append({"type": "text", "text": text_chunk})

        token = match.group(1).strip()
        if token in facts_by_id:
            fact = facts_by_id[token]
            segments.append(
                {
                    "type": "fact_chip",
                    "fact_id": str(fact["id"]),
                    "metric": str(fact["metric"]),
                    "formatted_ru": str(fact["formatted_ru"]),
                    "raw_value": str(fact["raw_value"]),
                    "unit": str(fact["unit"]),
                    "formula": str(fact["formula"]),
                    "sql_filter": str(fact["sql_filter"]),
                    "row_count": int(fact["row_count"]),
                }
            )
        elif token in quotes_by_id:
            q = quotes_by_id[token]
            segments.append(
                {
                    "type": "quote_chip",
                    "quote_id": str(q["id"]),
                    "review_id": int(q["review_id"]),
                    "external_ref": str(q["external_ref"]),
                    "review_date": str(q["review_date"]),
                    "rating": int(q["rating"]),
                    "size_code": q.get("size_code"),
                    "exact_text_ru": cited_spans_by_qid.get(token, str(q["exact_text_ru"])),
                }
            )
        else:
            violations.append(
                GateViolation(
                    gate="lineage_render",
                    code="unresolved_placeholder",
                    detail=(
                        f"Плейсхолдер «{{{{{token}}}}}» в поле «{field_name}» "
                        "не удалось подставить."
                    ),
                )
            )
        pos = end

    if pos < len(template):
        tail = template[pos:]
        if "{{" in tail or "}}" in tail:
            violations.append(
                GateViolation(
                    gate="lineage_render",
                    code="residual_braces",
                    detail=f"В конце поля «{field_name}» остались неразрешённые фигурные скобки.",
                )
            )
        segments.append({"type": "text", "text": tail})

    return tuple(segments)


def verify_and_render(
    candidate: CandidateExplanation | Mapping[str, Any],
    evidence: Mapping[str, Any],
    *,
    attempt_count: int = 1,
) -> VerifierResult:
    """Run all 4 Fail-Closed Verifier gates and render verified UI lineage segments."""
    violations: list[GateViolation] = []

    if isinstance(candidate, CandidateExplanation):
        parsed = candidate
    else:
        try:
            parsed = CandidateExplanation.model_validate(candidate)
        except ValidationError as exc:
            for err in exc.errors()[:5]:
                loc = ".".join(str(p) for p in err.get("loc", ()))
                violations.append(
                    GateViolation(
                        gate="action_enum_and_draft",
                        code="schema_validation_failed",
                        detail=f"Некорректное поле «{loc}»: {err.get('msg', 'ошибка валидации')}",
                    )
                )
            return VerifierResult(
                passed=False,
                attempt_count=attempt_count,
                gates=GateCheckSummary(
                    no_raw_numbers=False,
                    exact_quotes=False,
                    action_enum_and_draft=False,
                    lineage_render=False,
                ),
                violations=tuple(violations),
                rendered_segments=(),
                root_cause_segments=(),
                action_draft_segments=(),
            )

    facts_by_id: dict[str, Mapping[str, Any]] = {
        str(f["id"]): f for f in evidence.get("facts", ()) if isinstance(f, Mapping) and "id" in f
    }
    quotes_by_id: dict[str, Mapping[str, Any]] = {
        str(q["id"]): q for q in evidence.get("quotes", ()) if isinstance(q, Mapping) and "id" in q
    }
    events_by_id: dict[str, Mapping[str, Any]] = {
        str(e["id"]): e
        for e in evidence.get("ops_events", ())
        if isinstance(e, Mapping) and "id" in e
    }
    allowlist = build_entity_allowlist(evidence)
    referenced_quote_ids: set[str] = set()

    # --- Gate 1: No Raw Numbers + valid {{F_id}}/{{Q_id}} placeholders ---
    _check_gate1_text(
        parsed.summary_template,
        field_name="summary_template",
        facts_by_id=facts_by_id,
        quotes_by_id=quotes_by_id,
        allowlist=allowlist,
        violations=violations,
        referenced_quote_ids=referenced_quote_ids,
    )
    _check_gate1_text(
        parsed.action_draft_ru,
        field_name="action_draft_ru",
        facts_by_id=facts_by_id,
        quotes_by_id=quotes_by_id,
        allowlist=allowlist,
        violations=violations,
        referenced_quote_ids=referenced_quote_ids,
    )
    for idx, rc in enumerate(parsed.root_causes):
        _check_gate1_text(
            rc.title_ru,
            field_name=f"root_causes[{idx}].title_ru",
            facts_by_id=facts_by_id,
            quotes_by_id=quotes_by_id,
            allowlist=allowlist,
            violations=violations,
            referenced_quote_ids=referenced_quote_ids,
        )
        _check_gate1_text(
            rc.claim_template,
            field_name=f"root_causes[{idx}].claim_template",
            facts_by_id=facts_by_id,
            quotes_by_id=quotes_by_id,
            allowlist=allowlist,
            violations=violations,
            referenced_quote_ids=referenced_quote_ids,
        )
        for fid in rc.fact_ids:
            if fid not in facts_by_id:
                violations.append(
                    GateViolation(
                        gate="no_raw_numbers",
                        code="unknown_fact_id",
                        detail=(
                            f"root_causes[{idx}].fact_ids ссылается на неизвестный факт «{fid}»."
                        ),
                    )
                )
        for qid in rc.quote_ids:
            if qid not in quotes_by_id:
                violations.append(
                    GateViolation(
                        gate="exact_quotes",
                        code="unknown_quote_id",
                        detail=(
                            f"root_causes[{idx}].quote_ids ссылается на неизвестную цитату «{qid}»."
                        ),
                    )
                )
            else:
                referenced_quote_ids.add(qid)
        for eid in rc.event_ids:
            if eid not in events_by_id:
                violations.append(
                    GateViolation(
                        gate="no_raw_numbers",
                        code="unknown_event_id",
                        detail=(
                            f"root_causes[{idx}].event_ids ссылается "
                            f"на неизвестное событие «{eid}»."
                        ),
                    )
                )

    # --- Gate 2: Exact Substring Quotes (NFKC + whitespace + casefold, len >= 8) ---
    cited_spans_by_qid: dict[str, str] = {}
    for idx, cited in enumerate(parsed.quotes_cited):
        qid = cited.quote_id.strip()
        if qid not in quotes_by_id:
            violations.append(
                GateViolation(
                    gate="exact_quotes",
                    code="unknown_cited_quote_id",
                    detail=f"quotes_cited[{idx}] ссылается на неизвестный quote_id «{qid}».",
                )
            )
            continue
        db_text = str(quotes_by_id[qid].get("exact_text_ru", ""))
        norm_db = normalize_for_quote(db_text)
        norm_cand = normalize_for_quote(cited.exact_quote)
        if len(norm_cand) < MIN_QUOTE_NORM_LEN:
            violations.append(
                GateViolation(
                    gate="exact_quotes",
                    code="quote_too_short",
                    detail=(
                        f"quotes_cited[{idx}] («{qid}») короче минимальной длины "
                        f"({MIN_QUOTE_NORM_LEN} симв. после нормализации)."
                    ),
                )
            )
            continue
        if norm_cand not in norm_db:
            violations.append(
                GateViolation(
                    gate="exact_quotes",
                    code="quote_not_exact_substring",
                    detail=(
                        f"quotes_cited[{idx}] («{qid}») не совпадает дословно с текстом отзыва "
                        "в БД после нормализации NFKC + whitespace + casefold."
                    ),
                )
            )
            continue
        cited_spans_by_qid[qid] = cited.exact_quote.strip()

    for qid in sorted(referenced_quote_ids):
        db_text = str(quotes_by_id[qid].get("exact_text_ru", ""))
        if len(normalize_for_quote(db_text)) < MIN_QUOTE_NORM_LEN:
            violations.append(
                GateViolation(
                    gate="exact_quotes",
                    code="db_quote_too_short",
                    detail=(
                        f"Цитата «{qid}» короче минимальной длины "
                        f"({MIN_QUOTE_NORM_LEN} симв. после нормализации)."
                    ),
                )
            )

    # --- Gate 3: Strict ProposedAction Enum & Safe Draft ---
    valid_actions = {a.value for a in ProposedAction}
    if parsed.proposed_action not in valid_actions:
        violations.append(
            GateViolation(
                gate="action_enum_and_draft",
                code="invalid_proposed_action",
                detail=(
                    f"proposed_action «{parsed.proposed_action}» отсутствует в enum ProposedAction."
                ),
            )
        )

    if bool(evidence.get("is_abstention", False)) and (
        not parsed.abstention
        or parsed.proposed_action != ProposedAction.INSUFFICIENT_EVIDENCE.value
    ):
        violations.append(
            GateViolation(
                gate="action_enum_and_draft",
                code="abstention_override_forbidden",
                detail=(
                    "Пакет доказательств помечен is_abstention=True: необходимо сохранить "
                    "abstention=True и proposed_action='insufficient_evidence'."
                ),
            )
        )

    _check_gate3_safety(parsed.action_draft_ru, field_name="action_draft_ru", violations=violations)
    _check_gate3_safety(
        parsed.summary_template, field_name="summary_template", violations=violations
    )
    for idx, rc in enumerate(parsed.root_causes):
        _check_gate3_safety(
            rc.title_ru, field_name=f"root_causes[{idx}].title_ru", violations=violations
        )
        _check_gate3_safety(
            rc.claim_template,
            field_name=f"root_causes[{idx}].claim_template",
            violations=violations,
        )

    gate1_ok = not any(v.gate == "no_raw_numbers" for v in violations)
    gate2_ok = not any(v.gate == "exact_quotes" for v in violations)
    gate3_ok = not any(v.gate == "action_enum_and_draft" for v in violations)

    # --- Gate 4: UI Lineage Rendering (fail-closed if Gates 1..3 failed) ---
    if not (gate1_ok and gate2_ok and gate3_ok):
        return VerifierResult(
            passed=False,
            attempt_count=attempt_count,
            gates=GateCheckSummary(
                no_raw_numbers=gate1_ok,
                exact_quotes=gate2_ok,
                action_enum_and_draft=gate3_ok,
                lineage_render=False,
            ),
            violations=tuple(violations),
            rendered_segments=(),
            root_cause_segments=(),
            action_draft_segments=(),
        )

    summary_segments = _render_template_segments(
        parsed.summary_template,
        facts_by_id=facts_by_id,
        quotes_by_id=quotes_by_id,
        cited_spans_by_qid=cited_spans_by_qid,
        field_name="summary_template",
        violations=violations,
    )
    action_segments = _render_template_segments(
        parsed.action_draft_ru,
        facts_by_id=facts_by_id,
        quotes_by_id=quotes_by_id,
        cited_spans_by_qid=cited_spans_by_qid,
        field_name="action_draft_ru",
        violations=violations,
    )
    rc_segments: list[tuple[dict[str, Any], ...]] = []
    for idx, rc in enumerate(parsed.root_causes):
        rc_segments.append(
            _render_template_segments(
                rc.claim_template,
                facts_by_id=facts_by_id,
                quotes_by_id=quotes_by_id,
                cited_spans_by_qid=cited_spans_by_qid,
                field_name=f"root_causes[{idx}].claim_template",
                violations=violations,
            )
        )

    gate4_ok = not any(v.gate == "lineage_render" for v in violations)
    passed = gate1_ok and gate2_ok and gate3_ok and gate4_ok

    return VerifierResult(
        passed=passed,
        attempt_count=attempt_count,
        gates=GateCheckSummary(
            no_raw_numbers=gate1_ok,
            exact_quotes=gate2_ok,
            action_enum_and_draft=gate3_ok,
            lineage_render=gate4_ok,
        ),
        violations=tuple(violations),
        rendered_segments=summary_segments if passed else (),
        root_cause_segments=tuple(rc_segments) if passed else (),
        action_draft_segments=action_segments if passed else (),
    )
