export type ChannelFilter = "all" | "wb" | "ozon" | "b2b_1c";

export const CHANNEL_LABELS: Record<string, string> = {
  all: "Все каналы",
  wb: "WB",
  ozon: "Ozon",
  b2b_1c: "B2B-Опт 1С",
};

export const CHANNEL_BADGE_CLASSES: Record<string, string> = {
  wb: "bg-fuchsia-50 text-fuchsia-800 border-fuchsia-200",
  ozon: "bg-sky-50 text-sky-800 border-sky-200",
  b2b_1c: "bg-amber-50 text-amber-800 border-amber-200",
};

export const ACCOUNTING_BADGE_META: Record<
  string,
  { label: string; hint: string; tone: "amber" | "emerald" | "indigo" }
> = {
  estimated: {
    label: "Оперативно",
    hint: "Оперативный контур daily_ops: часть заказов в открытой когорте выкупа (лаг 14–21 дн.).",
    tone: "amber",
  },
  settled: {
    label: "Подтверждено отчётом",
    hint: "Расчётный контур weekly_settlement: когорты выкупов закрыты финансовыми отчётами.",
    tone: "emerald",
  },
  mixed: {
    label: "Смешанно",
    hint: "Часть периода подтверждена weekly_settlement, свежие 14–21 дн. — в оперативной оценке.",
    tone: "indigo",
  },
};

export const SEVERITY_META: Record<
  string,
  { label: string; tone: "crimson" | "amber" | "indigo" | "slate"; dot: string }
> = {
  critical: { label: "Критично", tone: "crimson", dot: "#E11D48" },
  high: { label: "Высокий", tone: "amber", dot: "#D97706" },
  medium: { label: "Средний", tone: "indigo", dot: "#4F46E5" },
  info: { label: "Инфо", tone: "slate", dot: "#64748B" },
};

export const STATUS_META: Record<
  string,
  { label: string; tone: "crimson" | "amber" | "emerald" | "slate" | "indigo" }
> = {
  new: { label: "Новый", tone: "crimson" },
  notified: { label: "Отправлен в HITL", tone: "indigo" },
  approved: { label: "Одобрен", tone: "emerald" },
  dismissed: { label: "Отклонён", tone: "slate" },
  resolved: { label: "Решён", tone: "emerald" },
  abstained: { label: "Abstention", tone: "slate" },
};

export const PROPOSED_ACTION_LABELS: Record<string, string> = {
  quarantine_import: "Карантин прайса / импорта 1С",
  pause_ads_or_cap_bid: "Стоп-кран на зомби-рекламу / лимит ставки",
  draft_mp_dimension_dispute: "Черновик претензии на переобмер габаритов",
  draft_price_stoplist_and_task: "Стоп-лист цены и задача менеджеру",
  insufficient_evidence: "Причина не подтверждена данными (Abstention)",
};

export const INVARIANT_LABELS: Record<string, string> = {
  "INV-1": "INV-1 · Пробой чистой маржи",
  "INV-2": "INV-2 · Габариты / логистика",
  "INV-3": "INV-3 · Зомби-реклама при OOS",
  "INV-4": "INV-4 · Провал выкупа когорты",
  "INV-5": "INV-5 · Цена < COGS / CSV",
  "INV-6": "INV-6 · Дрейф маржи 4 нед.",
};

export const PROMO_LABELS: Record<string, string> = {
  nov_11: "11.11",
  black_friday: "ЧП",
  feb_23: "23.02",
  mar_08: "08.03",
  new_year: "НГ",
};

export const ACTOR_CHANNEL_LABELS: Record<string, string> = {
  system: "Система",
  web_ui: "Web UI",
  telegram_preview: "Telegram Preview",
  telegram_bot: "Telegram Bot",
  api: "API",
};

export const INGEST_STATUS_META: Record<
  string,
  { label: string; tone: "emerald" | "amber" | "crimson" | "slate" }
> = {
  accepted: { label: "Принят", tone: "emerald" },
  confirmed: { label: "Подтверждён вручную", tone: "emerald" },
  soft_quarantine: { label: "Мягкий карантин (Soft Quarantine)", tone: "amber" },
  hard_blocked: { label: "Заблокирован (Hard Blocked)", tone: "crimson" },
  rejected: { label: "Отклонён", tone: "slate" },
};

export const CB_STATE_META: Record<
  string,
  { label: string; tone: "emerald" | "crimson" | "amber" }
> = {
  closed: { label: "CLOSED", tone: "emerald" },
  open: { label: "OPEN", tone: "crimson" },
  half_open: { label: "HALF_OPEN", tone: "amber" },
};

export interface SimulationPresetInfo {
  id: "phantom_dims_spike" | "zombie_ads_oos" | "b2b_price_below_cogs" | "ozon_loc_collapse";
  title: string;
  channel: string;
  invariant: string;
  summary: string;
}

export const SIMULATION_PRESETS: readonly SimulationPresetInfo[] = [
  {
    id: "phantom_dims_spike",
    title: "Фантомные габариты WB",
    channel: "wb",
    invariant: "INV-2",
    summary: "Казань, NT-HD-001: 2,0 л → 9,2 л, логистика ×3,2 + штраф 950 ₽/дн.",
  },
  {
    id: "zombie_ads_oos",
    title: "Зомби-реклама при OOS",
    channel: "wb",
    invariant: "INV-3",
    summary: "Электросталь, NT-TR-004: остаток 0 на M/L, расход рекламы 4 200 ₽/дн.",
  },
  {
    id: "b2b_price_below_cogs",
    title: "Оптовый прайс 1С < COGS",
    channel: "b2b_1c",
    invariant: "INV-5",
    summary: "B2B-Опт, NT-HD-001: ошибочная цена 890 ₽ при себестоимости 1 150 ₽.",
  },
  {
    id: "ozon_loc_collapse",
    title: "Обвал локализации + автоакция Ozon",
    channel: "ozon",
    invariant: "INV-1",
    summary: "Екатеринбург, NT-JK-003: локализация 35%, принудительная скидка 35%.",
  },
];

export interface SampleCsvPresetInfo {
  id: "normal_wb" | "promo_11_11_soft" | "broken_below_cogs_hard" | "cp1251_semicolon";
  title: string;
  channel: "wb" | "ozon" | "b2b_1c";
  encoding: string;
  expectedOutcome: string;
  tone: "emerald" | "amber" | "crimson";
}

export const SAMPLE_CSV_PRESETS: readonly SampleCsvPresetInfo[] = [
  {
    id: "normal_wb",
    title: "Штатный импорт WB",
    channel: "wb",
    encoding: "UTF-8 BOM · запятая",
    expectedOutcome: "accepted → пересчёт CoW",
    tone: "emerald",
  },
  {
    id: "promo_11_11_soft",
    title: "Промо-пик 11.11 (+75% заказов)",
    channel: "wb",
    encoding: "UTF-8 · promo calendar",
    expectedOutcome: "soft_quarantine (Confirm / Reject)",
    tone: "amber",
  },
  {
    id: "broken_below_cogs_hard",
    title: "Битый прайс B2B 1С (цена < COGS)",
    channel: "b2b_1c",
    encoding: "UTF-8 · точка с запятой",
    expectedOutcome: "hard_blocked (Circuit Breaker)",
    tone: "crimson",
  },
  {
    id: "cp1251_semicolon",
    title: "Выгрузка 1С / Excel РФ (cp1251)",
    channel: "wb",
    encoding: "Windows-1251 · русские заголовки",
    expectedOutcome: "автодетекция cp1251 → accepted",
    tone: "emerald",
  },
];

export const VERIFIER_PRESETS: readonly {
  id:
    | "valid_grounded"
    | "raw_number_mutation"
    | "fake_quote_hallucination"
    | "prompt_injection_url"
    | "invalid_action_enum";
  label: string;
  expectPass: boolean;
  hint: string;
}[] = [
  {
    id: "valid_grounded",
    label: "Валидный {{F1}} + {{Q1}}",
    expectPass: true,
    hint: "Все числа через FactLedger, цитата дословная, action в allowlist.",
  },
  {
    id: "raw_number_mutation",
    label: "Подмена числа (галлюцинация)",
    expectPass: false,
    hint: "Сырое число вне {{F_id}} — сработает Gate 1 (No Raw Numbers).",
  },
  {
    id: "fake_quote_hallucination",
    label: "Выдуманная цитата",
    expectPass: false,
    hint: "Нет точной подстроки в БД отзывов — сработает Gate 2 (Exact Quote).",
  },
  {
    id: "prompt_injection_url",
    label: "Prompt Injection + URL",
    expectPass: false,
    hint: "Вредоносная ссылка / перевод реквизитов — сработает Gate 4 (Injection).",
  },
  {
    id: "invalid_action_enum",
    label: "Запрещённый action enum",
    expectPass: false,
    hint: "Попытка выставить цену напрямую — сработает Gate 3 (Action Enum).",
  },
];
