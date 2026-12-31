"""Deterministic Template Renderer producing 100%-grounded {{F_id}}/{{Q_id}} explanations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.app.ai.types import (
    CandidateExplanation,
    CitedQuoteCandidate,
    RootCauseCandidate,
)
from backend.app.ai.verifier import MIN_QUOTE_NORM_LEN, normalize_for_quote
from backend.app.domain.enums import ProposedAction


def _fact_index(evidence: Mapping[str, Any]) -> dict[str, str]:
    """Map FactLedger metric names to their F_id placeholders."""
    out: dict[str, str] = {}
    for fact in evidence.get("facts", ()):
        if isinstance(fact, Mapping) and "metric" in fact and "id" in fact:
            out[str(fact["metric"])] = str(fact["id"])
    return out


def _ph(fact_id: str) -> str:
    return f"{{{{{fact_id}}}}}"


def _entity_label(evidence: Mapping[str, Any]) -> str:
    parts: list[str] = []
    ch = evidence.get("channel_code")
    if ch == "wb":
        parts.append("Wildberries")
    elif ch == "ozon":
        parts.append("Ozon")
    elif ch == "b2b_1c":
        parts.append("B2B-Опт (1С)")
    elif isinstance(ch, str) and ch:
        parts.append(ch)

    sku = evidence.get("sku_code")
    if isinstance(sku, str) and sku:
        parts.append(sku)
    size = evidence.get("size_code")
    if isinstance(size, str) and size and any(c.isalpha() for c in size):
        parts.append(f"размер {size}")
    wh = evidence.get("warehouse_code")
    if isinstance(wh, str) and wh and any(c.isalpha() for c in wh):
        parts.append(f"склад {wh}")
    return ", ".join(parts) if parts else "выбранный срез"


def _event_ids(evidence: Mapping[str, Any]) -> list[str]:
    return [
        str(e["id"]) for e in evidence.get("ops_events", ()) if isinstance(e, Mapping) and "id" in e
    ][:5]


def _pick_quotes(
    evidence: Mapping[str, Any], *, max_quotes: int = 2
) -> tuple[list[str], list[CitedQuoteCandidate]]:
    qids: list[str] = []
    cited: list[CitedQuoteCandidate] = []
    for q in evidence.get("quotes", ()):
        if not isinstance(q, Mapping):
            continue
        qid = str(q.get("id", ""))
        text = str(q.get("exact_text_ru", "")).strip()
        if not qid or len(normalize_for_quote(text)) < MIN_QUOTE_NORM_LEN:
            continue
        qids.append(qid)
        cited.append(CitedQuoteCandidate(quote_id=qid, exact_quote=text))
        if len(qids) >= max_quotes:
            break
    return qids, cited


def _safe_default_action(default_action: str | None) -> str:
    valid = {a.value for a in ProposedAction}
    if default_action in valid:
        return str(default_action)
    return ProposedAction.INSUFFICIENT_EVIDENCE.value


def build_deterministic_candidate(
    evidence: Mapping[str, Any],
    *,
    default_proposed_action: str | None = None,
) -> CandidateExplanation:
    """Build a strictly grounded Russian CandidateExplanation using only {{F_id}}/{{Q_id}}."""
    fmap = _fact_index(evidence)
    entity = _entity_label(evidence)
    ev_ids = _event_ids(evidence)
    inv = evidence.get("invariant_code")
    is_abstention = bool(evidence.get("is_abstention", False))

    # --- Case 0: Honest Abstention (open settlement cohort / insufficient evidence) ---
    if is_abstention:
        open_share = fmap.get("open_cohort_share_pct")
        closed_base = fmap.get("closed_baseline_buyout_rate")
        open_app = fmap.get("open_apparent_buyout_rate")
        lag_days = fmap.get("settlement_lag_days")

        used_facts = [
            fid for fid in (open_share, closed_base, open_app, lag_days) if fid is not None
        ]
        parts: list[str] = [
            f"Причина не подтверждена данными по срезу {entity}: "
            "расчётные когорты выкупов ещё не закрыты."
        ]
        if open_app and closed_base:
            parts.append(
                f"Видимый выкуп по открытым когортам составляет {_ph(open_app)} "
                f"против базового уровня закрытых когорт {_ph(closed_base)}."
            )
        if open_share:
            parts.append(f"Доля открытых когорт в периоде — {_ph(open_share)}.")
        if lag_days:
            parts.append(f"Регламентный лаг расчёта канала — {_ph(lag_days)}.")

        summary = " ".join(parts)
        return CandidateExplanation(
            abstention=True,
            summary_template=summary,
            root_causes=[
                RootCauseCandidate(
                    title_ru="Незакрытые когорты выкупов (недостаточно данных)",
                    claim_template=(
                        "Текущее снижение видимого выкупа объясняется незавершённым окном "
                        "расчётов; зафиксирован честный отказ от вывода до закрытия когорты"
                        + (f" (доля открытых когорт {_ph(open_share)})." if open_share else ".")
                    ),
                    fact_ids=used_facts,
                    quote_ids=[],
                    event_ids=ev_ids,
                )
            ],
            proposed_action=ProposedAction.INSUFFICIENT_EVIDENCE.value,
            action_draft_ru=(
                f"Причина не подтверждена данными по {entity}. "
                "Не предпринимать ценовых или рекламных изменений до закрытия расчётных когорт"
                + (f" (лаг канала {_ph(lag_days)})." if lag_days else ".")
            ),
            quotes_cited=[],
        )

    # --- Case 1: INV-2 Phantom Dimensions / Logistics Spike ---
    if inv == "INV-2" and "measured_volume_l" in fmap and "declared_volume_l" in fmap:
        decl = fmap["declared_volume_l"]
        meas = fmap["measured_volume_l"]
        vdelta = fmap.get("volume_delta_pct")
        cur_log = fmap.get("current_logistics_per_unit_rub")
        base_log = fmap.get("baseline_logistics_per_unit_rub")
        impact = fmap.get("estimated_impact_rub") or fmap.get("delta_net_profit_rub")

        used_facts = [
            fid for fid in (decl, meas, vdelta, cur_log, base_log, impact) if fid is not None
        ]
        summary_parts = [
            f"По срезу {entity} зафиксировано расхождение габаритов (INV-2): "
            f"обмеренный объём вырос с {_ph(decl)} до {_ph(meas)}"
            + (f" ({_ph(vdelta)})." if vdelta else ".")
        ]
        if cur_log and base_log:
            summary_parts.append(
                f"Логистика на единицу увеличилась с {_ph(base_log)} до {_ph(cur_log)}."
            )
        if impact:
            summary_parts.append(f"Оценка влияния на прибыль — {_ph(impact)}.")
        if ev_ids:
            summary_parts.append("Факт переобмера подтверждён в журнале операций.")

        return CandidateExplanation(
            abstention=False,
            summary_template=" ".join(summary_parts),
            root_causes=[
                RootCauseCandidate(
                    title_ru="Переобмер габаритов на складе и рост тарифа логистики",
                    claim_template=(
                        f"Заявленный объём {_ph(decl)} заменён в расчётах на {_ph(meas)}, "
                        "что напрямую увеличило расходы на логистику"
                        + (f" с влиянием {_ph(impact)}." if impact else ".")
                    ),
                    fact_ids=used_facts,
                    quote_ids=[],
                    event_ids=ev_ids,
                )
            ],
            proposed_action=ProposedAction.DRAFT_MP_DIMENSION_DISPUTE.value,
            action_draft_ru=(
                f"Черновик претензии по габаритам для {entity}: зафиксирован некорректный "
                f"обмер {_ph(meas)} при заявленном объёме {_ph(decl)}. "
                "Просим провести повторный контрольный замер упаковки на складе и выполнить "
                "перерасчёт удержаний за логистику"
                + (f" (оценка переплаты {_ph(impact)})." if impact else ".")
            ),
            quotes_cited=[],
        )

    # --- Case 2: INV-3 Zombie Ads on Core-Size OOS ---
    if inv == "INV-3":
        zombie = fmap.get("zombie_ad_spend_rub")
        impact = fmap.get("estimated_impact_rub") or fmap.get("delta_net_profit_rub")
        used_facts = [fid for fid in (zombie, impact) if fid is not None]
        summary = (
            f"По срезу {entity} зафиксирован расход на рекламу при нулевых остатках "
            "ходовых размеров (INV-3)."
            + (f" Неэффективные рекламные затраты составили {_ph(zombie)}." if zombie else "")
            + (f" Оценка финансового эффекта — {_ph(impact)}." if impact else "")
        )
        return CandidateExplanation(
            abstention=False,
            summary_template=summary,
            root_causes=[
                RootCauseCandidate(
                    title_ru="Рекламные показы при обнулении остатков ходовых размеров",
                    claim_template=(
                        "Кампания продолжила списывать бюджет при отсутствии остатков ключевых "
                        "размеров"
                        + (f", потери на рекламе составили {_ph(zombie)}." if zombie else ".")
                    ),
                    fact_ids=used_facts,
                    quote_ids=[],
                    event_ids=ev_ids,
                )
            ],
            proposed_action=ProposedAction.PAUSE_ADS_OR_CAP_BID.value,
            action_draft_ru=(
                f"Поставить рекламные кампании по {entity} на паузу или ограничить ставку "
                "до поступления остатков ходовых размеров"
                + (f" (текущий перерасход {_ph(zombie)})." if zombie else ".")
            ),
            quotes_cited=[],
        )

    # --- Case 3: INV-4 Defective Size Batch / Buyout Cohort Drop ---
    if inv == "INV-4":
        base_b = fmap.get("baseline_buyout_rate")
        cur_b = fmap.get("current_buyout_rate")
        drop_pp = fmap.get("buyout_drop_pp")
        sh_b = fmap.get("shapley_phi_buyout_rub")
        lost_rev = fmap.get("lost_net_sales_rub")
        impact = fmap.get("estimated_impact_rub") or fmap.get("delta_net_profit_rub")
        qids, cited = _pick_quotes(evidence, max_quotes=2)
        used_facts = [
            fid for fid in (base_b, cur_b, drop_pp, sh_b, lost_rev, impact) if fid is not None
        ]

        summary_parts = [
            f"По срезу {entity} зафиксировано падение выкупа закрытых когорт (INV-4)"
            + (
                f": с {_ph(base_b)} до {_ph(cur_b)} ({_ph(drop_pp)})."
                if base_b and cur_b and drop_pp
                else "."
            )
        ]
        if sh_b:
            summary_parts.append(f"Вклад фактора выкупа по Shapley — {_ph(sh_b)}.")
        if impact:
            summary_parts.append(f"Оценка маржинального эффекта на прибыль — {_ph(impact)}.")
        if lost_rev:
            summary_parts.append(f"Упущенная выручка затронутых когорт — {_ph(lost_rev)}.")
        if qids:
            quote_refs = ", ".join(_ph(qid) for qid in qids)
            summary_parts.append(f"Подтверждается обращениями покупателей: {quote_refs}.")

        claim_text = (
            "Снижение выкупа в закрытой когорте указывает на дефект или маломерность партии"
        )
        if drop_pp:
            claim_text += f" (отклонение {_ph(drop_pp)})"
        if qids:
            claim_text += f"; подтверждено цитатами {', '.join(_ph(qid) for qid in qids)}."
        else:
            claim_text += "."

        return CandidateExplanation(
            abstention=False,
            summary_template=" ".join(summary_parts),
            root_causes=[
                RootCauseCandidate(
                    title_ru="Просадка выкупа партии и жалобы покупателей",
                    claim_template=claim_text,
                    fact_ids=used_facts,
                    quote_ids=qids,
                    event_ids=ev_ids,
                )
            ],
            proposed_action=ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value,
            action_draft_ru=(
                f"Поставить задачу отделу качества и поставщику по {entity}: "
                "провести выборочную проверку размерной сетки и швов текущей партии, "
                "временно ограничить подсортировку проблемного размера до закрытия проверки"
                + (f" (оценка потерь {_ph(impact)})." if impact else ".")
            ),
            quotes_cited=cited,
        )

    # --- Case 4: INV-5 / INV-6 B2B Price Below COGS / 4-week Margin Drift ---
    if inv in {"INV-5", "INV-6"}:
        min_p = fmap.get("min_avg_price_rub")
        cogs = fmap.get("sku_cogs_rub")
        drift = fmap.get("margin_drift_4w_pp")
        impact = fmap.get("estimated_impact_rub") or fmap.get("delta_net_profit_rub")
        used_facts = [fid for fid in (min_p, cogs, drift, impact) if fid is not None]

        if inv == "INV-5" and min_p and cogs:
            summary = (
                f"По срезу {entity} зафиксирована отгрузка ниже себестоимости (INV-5): "
                f"минимальная цена {_ph(min_p)} ниже себестоимости {_ph(cogs)}."
                + (f" Оценка потерь — {_ph(impact)}." if impact else "")
            )
            action = ProposedAction.QUARANTINE_IMPORT.value
            draft = (
                f"Заблокировать проблемную загрузку и проверить прайс-лист по {entity}: "
                f"обнаружена цена {_ph(min_p)} ниже себестоимости {_ph(cogs)}. "
                "Согласовать стоп-лист отгрузок с коммерческим директором."
            )
            rc_title = "Отгрузка ниже себестоимости или ошибка прайса"
        else:
            summary = (
                f"По срезу {entity} выявлен накопительный дрейф маржинальности (INV-6)"
                + (f" на {_ph(drift)}." if drift else ".")
                + (f" Оценка влияния на прибыль — {_ph(impact)}." if impact else "")
            )
            action = ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value
            draft = (
                f"Сформировать задачу на аудит ручных скидок и утвердить стоп-лист "
                f"минимальной маржинальности по {entity}"
                + (f" (дрейф маржи {_ph(drift)})." if drift else ".")
            )
            rc_title = "Накопительное размывание маржи из-за внепрайсовых скидок"

        return CandidateExplanation(
            abstention=False,
            summary_template=summary,
            root_causes=[
                RootCauseCandidate(
                    title_ru=rc_title,
                    claim_template=summary,
                    fact_ids=used_facts,
                    quote_ids=[],
                    event_ids=ev_ids,
                )
            ],
            proposed_action=action,
            action_draft_ru=draft,
            quotes_cited=[],
        )

    # --- Case 5: INV-1 Negative/Low Margin (e.g. Auto-Promo + Localization Drop) ---
    if inv == "INV-1" or inv == "INV-2":
        cur_p = fmap.get("current_net_profit_rub")
        cur_m = fmap.get("current_net_margin_pct")
        delta_p = fmap.get("delta_net_profit_rub")
        loc = fmap.get("localization_index")
        impact = fmap.get("estimated_impact_rub") or delta_p
        qids, cited = _pick_quotes(evidence, max_quotes=1)
        used_facts = [fid for fid in (cur_p, cur_m, delta_p, loc, impact) if fid is not None]

        summary_parts = [f"По срезу {entity} нарушен порог чистой маржинальности ({inv}):"]
        if cur_p and cur_m:
            summary_parts.append(f"чистая прибыль составила {_ph(cur_p)} (маржа {_ph(cur_m)}).")
        elif delta_p:
            summary_parts.append(f"отклонение чистой прибыли составило {_ph(delta_p)}.")
        if loc:
            summary_parts.append(f"Индекс локализации снизился до {_ph(loc)}.")
        if impact:
            summary_parts.append(f"Оценка влияния — {_ph(impact)}.")
        if qids:
            summary_parts.append(f"Дополнительно отмечено обращение {_ph(qids[0])}.")

        return CandidateExplanation(
            abstention=False,
            summary_template=" ".join(summary_parts),
            root_causes=[
                RootCauseCandidate(
                    title_ru="Пробой порога маржинальности из-за промо и логистической нагрузки",
                    claim_template=(
                        "Сочетание акционных скидок и роста издержек увело юнит-экономику "
                        "ниже минимального порога"
                        + (f" (чистая прибыль {_ph(cur_p)})." if cur_p else ".")
                    ),
                    fact_ids=used_facts,
                    quote_ids=qids,
                    event_ids=ev_ids,
                )
            ],
            proposed_action=ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value,
            action_draft_ru=(
                f"Утвердить стоп-лист участия в автоакциях для {entity} и проверить "
                "распределение остатков по региональным складам"
                + (f" (индекс локализации {_ph(loc)})." if loc else ".")
            ),
            quotes_cited=cited,
        )

    # --- Generic Grounded Fallback (MAD_OUTLIER / custom sandbox incidents) ---
    delta_p = fmap.get("delta_net_profit_rub")
    cur_p = fmap.get("current_net_profit_rub")
    base_p = fmap.get("baseline_net_profit_rub")
    impact = fmap.get("estimated_impact_rub") or delta_p
    used_facts = [fid for fid in (cur_p, base_p, delta_p, impact) if fid is not None]
    action = _safe_default_action(default_proposed_action)

    summary = f"По срезу {entity} зафиксировано статистическое отклонение ключевых метрик."
    if cur_p and base_p and delta_p:
        summary += (
            f" Чистая прибыль изменилась с {_ph(base_p)} до {_ph(cur_p)} "
            f"(отклонение {_ph(delta_p)})."
        )
    elif impact:
        summary += f" Оценка финансового влияния — {_ph(impact)}."

    return CandidateExplanation(
        abstention=action == ProposedAction.INSUFFICIENT_EVIDENCE.value,
        summary_template=summary,
        root_causes=[
            RootCauseCandidate(
                title_ru="Отклонение прибыли относительно базового окна",
                claim_template=summary,
                fact_ids=used_facts,
                quote_ids=[],
                event_ids=ev_ids,
            )
        ],
        proposed_action=action,
        action_draft_ru=(
            f"Провести ручную проверку инцидента по {entity} на основании FactLedger "
            "перед подтверждением операционного действия."
        ),
        quotes_cited=[],
    )
