export type TabKey = 'ctrader' | 'hsbc' | 'phones' | 'settings';

export interface CTraderDeal {
  deal_id: string;
  order_id: string;
  position_id: string;
  account_id: string;
  symbol_id: number;
  symbol_name: string;
  side: string;
  volume: number;
  price: number;
  commission: number;
  swap: number;
  gross_profit: number;
  net_profit: number;
  status: string;
  label?: string;
  comment?: string;
  executed_at: string;
  execution_ms?: number;
  is_closing?: number;
  entry_price?: number;
  pushed_at: string;
}

export interface CTraderTrade {
  trade_key: string;
  position_id: string;
  order_ids: string[];
  deal_ids: string[];
  account_id: string;
  symbol_name: string;
  side: string;
  status: 'closed' | 'partial' | 'open';
  volume: number;
  open_volume: number;
  close_volume: number;
  open_price: number | null;
  close_price: number | null;
  gross_profit: number;
  swap: number;
  commission: number;
  net_profit: number;
  label?: string;
  comment?: string;
  model_name?: string;
  sl_tp_rule?: string;
  max_hold_rule?: string;
  rule_summary?: string;
  opened_at: string;
  closed_at: string;
  executed_at: string;
  execution_ms: number;
  pushed_at: string;
  deal_count: number;
  deals: CTraderDeal[];
}

export interface CTraderStats {
  total_deals: number;
  total_trades?: number;
  closed_trades?: number;
  open_trades?: number;
  total_net_profit: number;
  total_volume: number;
  win_rate: number;
  latest_executed_at?: string;
  earliest_executed_at?: string;
}

export interface CTraderDealsResponse {
  trades?: CTraderTrade[];
  deals: CTraderDeal[];
  stats: CTraderStats;
}

export interface CTraderTradeMetrics {
  trades: number;
  wins: number;
  losses: number;
  wr_pct: number;
  pf: number;
  net: number;
  gross: number;
  swap: number;
  comm: number;
  tr_dd: number;
  day_dd: number;
  cur_loss_streak: number;
  max_loss_streak: number;
  worst_trade: number;
  best_trade: number;
  last_trade_at: string;
}

export interface CTraderDailySessionWindow {
  ny_session_date: string;
  bjt_settle_date: string;
  is_trading_day: boolean;
  is_dst: boolean;
  season_short: string;
  season_label: string;
  open_bjt: string;
  close_bjt: string;
  open_ny: string;
  close_ny: string;
  trigger_bjt: string;
}

export interface CTraderDailyModelRow extends CTraderTradeMetrics {
  label: string;
  engine_code: string;
  name: string;
  total_lots: number;
  sl_tp_rule?: string;
  max_hold_rule?: string;
  rule_summary?: string;
}

export interface CTraderDailyOpenPosition {
  position_id: string;
  symbol_name: string;
  side: string;
  volume: number;
  label: string;
  engine_code: string;
  name: string;
  opened_at: string;
  sl_tp_rule?: string;
  max_hold_rule?: string;
  rule_summary?: string;
}

export interface CTraderDailySummaryReport {
  generated_at: string;
  account_id: string;
  accounts: string[];
  window: CTraderDailySessionWindow;
  overall: CTraderTradeMetrics & {
    total_lots: number;
    latest_balance: number;
    open_position_count: number;
    open_position_lots: number;
    active_model_count: number;
  };
  models: CTraderDailyModelRow[];
  open_positions?: CTraderDailyOpenPosition[];
}

export interface CTraderDailySummarySendResponse {
  ok: boolean;
  pushed: boolean;
  notification_title: string;
  notification_body: string;
  report: CTraderDailySummaryReport;
}

export interface CTraderSyncStatus {
  running: boolean;
  mode: string;
  phase: string;
  from_time: string;
  to_time: string;
  chunks_done: number;
  chunks_total: number;
  deals_fetched: number;
  labels_done: number;
  labels_total: number;
  inserted: number;
  updated: number;
  pushed: number;
  started_at: string;
  finished_at: string;
  last_error: string | null;
  last_result: CTraderSyncResponse | null;
}

export interface CTraderSyncResponse {
  ok?: boolean;
  mode?: string;
  sync_strategy?: string;
  account_id?: string;
  environment?: string;
  from_time?: string;
  to_time?: string;
  fetched?: number;
  inserted?: number;
  updated?: number;
  pushed?: number;
  synced_at?: string;
  started?: boolean;
  already_running?: boolean;
  status?: CTraderSyncStatus;
}

export interface CTraderQuote {
  source: string;
  symbol: string;
  bid: number;
  ask: number;
  spread: number;
  timestamp: number;
  datetime_utc: string;
}

export interface CTraderMarketStatus {
  running: boolean;
  connected: boolean;
  authenticated: boolean;
  enabled: boolean;
  configured: boolean;
  status: 'stopped' | 'unconfigured' | 'connecting' | 'streaming' | 'reconnecting';
  mode: string;
  environment: string;
  account_id: string;
  symbols: string[];
  subscribed_symbols: string[];
  has_api_token: boolean;
  uptime_sec: number;
  ticks_per_sec: number;
  tick_counts: Record<string, number>;
  total_ticks: number;
  active_ws_clients: number;
  last_error: string | null;
  quotes: Record<string, CTraderQuote>;
}

export interface CTraderRecentTicksResponse {
  symbol: string;
  ticks: CTraderQuote[];
  status: CTraderMarketStatus;
}

export interface PhoneSubCardSummary {
  id: number;
  label: string;
  phone_number: string;
  status: 'active' | 'standby' | 'paused' | 'cancelled';
  monthly_fee_cny: number;
  sim_type: 'physical' | 'esim' | 'virtual';
  device_slot: string;
}

export interface PhoneNumber {
  id: number;
  label: string;
  phone_number: string;
  country_region: string;
  carrier: string;
  sim_type: 'physical' | 'esim' | 'virtual';
  device_slot: string;
  monthly_fee: number;
  currency: string;
  cny_rate: number;
  monthly_fee_cny: number;
  balance: number;
  extra_comm_cost: number;
  total_comm_spent: number;
  billing_day: number;
  keep_alive_rule: string;
  keep_alive_cycle_days: number;
  remind_before_days: number;
  last_keep_alive_date: string;
  next_keep_alive_date: string;
  keep_alive_days_left: number | null;
  expiry_date: string;
  bound_services: string;
  status: 'active' | 'standby' | 'paused' | 'cancelled';
  parent_phone_id: number | null;
  parent_label?: string;
  parent_number?: string;
  sub_cards_count?: number;
  sub_cards?: PhoneSubCardSummary[];
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface PhoneNumbersResponse {
  items: PhoneNumber[];
  summary: {
    total_count: number;
    active_count: number;
    sub_card_count?: number;
    monthly_cny_total: number;
    annual_cny_total: number;
    extra_cny_total: number;
    urgent_keep_alive_count: number;
  };
}

export type AppSettings = Record<string, string>;

export interface AuthStatus {
  authenticated: boolean;
  setup_required: boolean;
  username: string | null;
  active_sessions: number;
}

export interface HealthResponse {
  ok: boolean;
  status: string;
  time: string;
  build?: {
    version: string;
    sha: string;
    build_time: string;
    commit_msg: string;
  };
}

export interface HsbcImapStatus {
  configured: boolean;
  connected: boolean;
  email: string;
  password_set: boolean;
  password_masked?: string;
  connected_at?: string;
  updated_at?: string;
  last_tested_at?: string;
  last_test_ok?: boolean;
  last_test_message?: string;
  mode?: string;
}

export interface HsbcOauthStatus {
  connected: boolean;
  email: string;
  configured: boolean;
  redirect_uri?: string;
  connected_at?: string;
}

export interface HsbcGmailStatus {
  connected: boolean;
  email: string;
  configured: boolean;
  mode?: 'imap' | 'oauth' | '';
  oauth_configured?: boolean;
  oauth_connected?: boolean;
  imap_configured?: boolean;
  redirect_uri?: string;
  connected_at?: string;
  imap?: HsbcImapStatus;
  oauth?: HsbcOauthStatus;
}

export interface HsbcModuleStatus {
  gmail: HsbcGmailStatus;
  last_sync_at: string;
  last_sync_message: string;
  last_sync_inserted: number;
  trade_count: number;
  bark_daily_enabled: boolean;
  bark_configured: boolean;
  last_scheduled_sync_date?: string;
  timezone: string;
}

export interface HsbcLot {
  quantity: number;
  price: number;
  order_id: string;
  executed_at: string;
}

export interface HsbcTrade {
  order_id: string;
  symbol: string;
  name?: string;
  side: 'buy' | 'sell' | string;
  quantity: number;
  price: number;
  executed_at: string;
  realized_pnl?: number | null;
  message_id?: string;
}

export interface HsbcHolding {
  symbol: string;
  shares: number;
  avg_cost: number | null;
  cost_basis: number;
  lots: HsbcLot[];
  realized_pnl: number;
  closed: boolean;
  last_price?: number | null;
  unrealized_pnl?: number | null;
  quote_session?: string;
}

export interface HsbcGridSetting {
  symbol: string;
  step: number;
  shares_per_level: number;
  active: number;
  updated_at?: string;
}

export interface HsbcGridRow extends HsbcHolding {
  step: number;
  shares_per_level: number;
  active: boolean;
  next_buy: number | null;
  next_buy_2: number | null;
  next_sell: number | null;
  next_sell_2: number | null;
  action: string;
  recommendation: string;
  quote_session?: string;
}

export interface HsbcDashboard {
  status: HsbcModuleStatus;
  summary: {
    market_value: number;
    cost_basis: number;
    unrealized_pnl: number;
    unrealized_pnl_pct: number | null;
    realized_pnl: number;
    trade_count: number;
    open_symbols: number;
  };
  holdings: HsbcHolding[];
  grid: HsbcGridRow[];
  recommendations: HsbcGridRow[];
  trades: HsbcTrade[];
  settings: HsbcGridSetting[];
  generated_at: string;
  sync?: {
    ok: boolean;
    inserted: number;
    parsed: number;
    scanned: number;
    message: string;
  };
  bark?: { ok: boolean; message?: string };
  new_fills?: HsbcTrade[];
}
