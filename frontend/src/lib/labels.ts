export type ChannelFilter = "all" | "wb" | "ozon" | "b2b_1c";

export const CHANNEL_LABELS: Record<string, string> = {
  all: "Все каналы",
  wb: "WB",
  ozon: "Ozon",
  b2b_1c: "B2B-Опт 1С",
};

export const CHANNEL_MONO_LABELS: Record<string, string> = {
  wb: "WB",
  ozon: "OZON",
  b2b_1c: "B2B·1С",
};

/** Mineral dot colors per channel (zero rainbow/fuchsia pastel pills). */
export const CHANNEL_DOT_COLORS: Record<string, string> = {
  wb: "#141413",
  ozon: "#0D4F55",
  b2b_1c: "#9A5B13",
};

export const WAREHOUSE_LABELS: Record<string, string> = {
  koledino: "Коледино",
  kazan: "Казань",
  elektrostal: "Электросталь",
  ozon_khorugvino: "Озон Хоругвино",
  ozon_ekb: "Озон Екатеринбург",
  b2b_main_1c: "1С Основной склад",
};

export function formatWarehouseRu(code: string | null | undefined): string {
  if (!code) return "—";
  return WAREHOUSE_LABELS[code.toLowerCase()] ?? code;
}

export const ACCOUNTING_BADGE_META: Record<
  string,
  { label: string; token: string; hint: string; tone: "amber" | "emerald" | "indigo" }
> = {
  estimated: {
    label: "Открытая когорта 14–21 дн.",
    token: "daily_ops · оценка",
    hint: "Оперативный контур daily_ops: часть заказов в открытой когорте выкупа (лаг 14–21 дн.).",
    tone: "amber",
  },
  settled: {
    label: "Закрыто отчётом / УПД",
    token: "weekly_settlement",
    hint: "Расчётный контур weekly_settlement: когорты выкупов закрыты финансовыми отчётами.",
    tone: "emerald",
  },
  mixed: {
    label: "Открытая когорта 14–21 дн.",
    token: "mixed · оценка",
    hint: "Часть периода подтверждена weekly_settlement, свежие 14–21 дн. — в оперативной оценке.",
    tone: "amber",
  },
};

export const SEVERITY_META: Record<
  string,
  { label: string; tone: "crimson" | "amber" | "indigo" | "slate"; dot: string }
> = {
  critical: { label: "Критично", tone: "crimson", dot: "#B42318" },
  high: { label: "Высокий", tone: "amber", dot: "#9A5B13" },
  medium: { label: "Средний", tone: "indigo", dot: "#0D4F55" },
  info: { label: "Инфо", tone: "slate", dot: "#78756D" },
};

export const STATUS_META: Record<
  string,
  { label: string; token: string; tone: "crimson" | "amber" | "emerald" | "slate" | "indigo" }
> = {
  new: { label: "Новый", token: "new", tone: "crimson" },
  notified: { label: "На HITL", token: "notified", tone: "indigo" },
  approved: { label: "Одобрен", token: "approved", tone: "emerald" },
  dismissed: { label: "Отклонён", token: "dismissed", tone: "slate" },
  resolved: { label: "Решён", token: "resolved", tone: "emerald" },
  abstained: { label: "Данных недостаточно", token: "abstention", tone: "slate" },
};

export const PROPOSED_ACTION_LABELS: Record<string, string> = {
  quarantine_import: "Карантин прайса / импорта 1С",
  pause_ads_or_cap_bid: "Стоп-кран на зомби-рекламу / лимит ставки",
  draft_mp_dimension_dispute: "Черновик претензии на переобмер габаритов",
  draft_price_stoplist_and_task: "Стоп-лист цены и задача менеджеру",
  insufficient_evidence: "Причина не подтверждена данными (abstention)",
};

export const INVARIANT_LABELS: Record<string, string> = {
  "INV-1": "Пробой чистой маржи",
  "INV-2": "Габариты / логистика",
  "INV-3": "Зомби-реклама при OOS",
  "INV-4": "Провал выкупа когорты",
  "INV-5": "Цена ниже себестоимости",
  "INV-6": "Дрейф маржи 4 нед.",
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
  { label: string; token: string; tone: "emerald" | "amber" | "crimson" | "slate" }
> = {
  accepted: { label: "Принят", token: "accepted", tone: "emerald" },
  confirmed: { label: "Подтверждён вручную", token: "confirmed", tone: "emerald" },
  soft_quarantine: { label: "Мягкий карантин", token: "soft_quarantine", tone: "amber" },
  hard_blocked: { label: "Заблокирован", token: "hard_blocked", tone: "crimson" },
  rejected: { label: "Отклонён", token: "rejected", tone: "slate" },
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
  token: string;
  tone: "emerald" | "amber" | "crimson";
}

export const SAMPLE_CSV_PRESETS: readonly SampleCsvPresetInfo[] = [
  {
    id: "normal_wb",
    title: "Штатный импорт WB",
    channel: "wb",
    encoding: "UTF-8 BOM · ,",
    expectedOutcome: "Принят",
    token: "accepted",
    tone: "emerald",
  },
  {
    id: "promo_11_11_soft",
    title: "Промо-пик 11.11 (+75% заказов)",
    channel: "wb",
    encoding: "UTF-8 · promo",
    expectedOutcome: "Карантин",
    token: "soft_quarantine",
    tone: "amber",
  },
  {
    id: "broken_below_cogs_hard",
    title: "Битый прайс B2B 1С (< COGS)",
    channel: "b2b_1c",
    encoding: "UTF-8 · ;",
    expectedOutcome: "Блок",
    token: "hard_blocked · INV-5",
    tone: "crimson",
  },
  {
    id: "cp1251_semicolon",
    title: "Выгрузка 1С / Excel РФ (cp1251)",
    channel: "wb",
    encoding: "cp1251 · ;",
    expectedOutcome: "Принят",
    token: "auto cp1251",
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
    label: "Подмена числа",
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
    label: "Injection + URL",
    expectPass: false,
    hint: "Вредоносная ссылка / перевод реквизитов — сработает Gate 3/4.",
  },
  {
    id: "invalid_action_enum",
    label: "Запрещённый action",
    expectPass: false,
    hint: "Попытка выставить цену напрямую — сработает Gate 3 (Action Enum).",
  },
];
