from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

from .catalog import normalize_model
from .models import PublishedItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS supplier_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_id INTEGER NOT NULL DEFAULT 1, brand_key TEXT NOT NULL,
    season TEXT NOT NULL, size_class TEXT NOT NULL, markdown_pct REAL NOT NULL DEFAULT 0, discount_pct REAL NOT NULL DEFAULT 0,
    bonus_pct REAL NOT NULL DEFAULT 0, monthly_pct REAL NOT NULL DEFAULT 0, valid_from TEXT NOT NULL, created TEXT NOT NULL,
    author TEXT NOT NULL, UNIQUE (supplier_id, brand_key, season, size_class, valid_from));
-- «Настройки → Условия расчёта» (calc_terms.py, the owner 2026-11-30): the one table of the supplier's terms; versions only added, never
-- changed nor deleted (the history). season '' = все, radius 0 + size_class '' = все радиусы (size_class small/large: «до/выше R17»).
-- discount/bonus/markdown: the split of a row moved from supplier_terms (NULL for a typed one); source: «supplier_terms:<id>» of a moved row.
-- supplier_terms above stays as it was and is no longer read (calc_terms.move_supplier_terms, once). A new table: nothing of before is changed
CREATE TABLE IF NOT EXISTS calc_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT, brand_key TEXT NOT NULL, season TEXT NOT NULL DEFAULT '', radius INTEGER NOT NULL DEFAULT 0,
    size_class TEXT NOT NULL DEFAULT '', supplier_pct REAL NOT NULL, our_pct REAL NOT NULL, discount_pct REAL, bonus_pct REAL,
    markdown_pct REAL, valid_from TEXT NOT NULL, created TEXT NOT NULL, author TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
    replaced TEXT NOT NULL DEFAULT ''          -- «заменено загрузкой CSV ДД.ММ»: no longer counts, kept for the history (the CSV upload, removed 2026-12-01)
);
CREATE INDEX IF NOT EXISTS calc_terms_brand ON calc_terms (brand_key, valid_from);
CREATE TABLE IF NOT EXISTS sale (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, goods_id TEXT NOT NULL, brand_key TEXT NOT NULL, season TEXT NOT NULL,
    diameter INTEGER NOT NULL, name TEXT NOT NULL, ad_kind TEXT NOT NULL, pieces INTEGER NOT NULL, price_total REAL NOT NULL,
    sale_total REAL NOT NULL, cost_total REAL NOT NULL, bonus_total REAL NOT NULL, monthly_total REAL NOT NULL, fee_total REAL NOT NULL,
    promo_total REAL NOT NULL, margin_total REAL NOT NULL, account_id INTEGER, point TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual', created TEXT NOT NULL, author TEXT NOT NULL, reversed_at TEXT, reversed_by TEXT, point_id INTEGER);
CREATE INDEX IF NOT EXISTS sale_day ON sale (day);
CREATE TABLE IF NOT EXISTS order_rate (
    name TEXT NOT NULL, valid_from TEXT NOT NULL, value REAL NOT NULL, created TEXT NOT NULL, author TEXT NOT NULL,
    PRIMARY KEY (name, valid_from));
-- the rates of one point (ТЗ 95, «Индивидуальные настройки»): over order_rate from valid_from; value NULL — the general rate again
CREATE TABLE IF NOT EXISTS point_rate (
    point_id INTEGER NOT NULL, name TEXT NOT NULL, valid_from TEXT NOT NULL, value REAL, created TEXT NOT NULL, author TEXT NOT NULL,
    PRIMARY KEY (point_id, name, valid_from));
-- «Рассчитан» (ТЗ 95): each payment of the office to a point, item by item («order:<id>» — the order's fee and bonuses, «kpi:<YYYY-MM>:<n>» —
-- a premium); an item paid again (its sum grew: «доплата») or held back (it fell: «к удержанию», amount < 0) gets a row more
CREATE TABLE IF NOT EXISTS point_paid (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, item TEXT NOT NULL, amount REAL NOT NULL, day TEXT NOT NULL,
    paid_at TEXT NOT NULL, author TEXT NOT NULL, cancelled_at TEXT, cancelled_by TEXT);     -- «Отменить расчёт»: kept, marked
CREATE INDEX IF NOT EXISTS point_paid_item ON point_paid (point_id, item);
-- «Корректировка» of what a point is paid (the owner 2026-11-25): ± with a reason, an item «adj:<id>» of the ledger
CREATE TABLE IF NOT EXISTS point_adjust (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, day TEXT NOT NULL, amount REAL NOT NULL, reason TEXT NOT NULL,
    at TEXT NOT NULL, author TEXT NOT NULL);
-- «Вычли с кассы и получили бонусы» of a point: a request to the office (a task); the sum stays the point's until «Рассчитан»
CREATE TABLE IF NOT EXISTS point_paid_request (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL, amount REAL NOT NULL,
    items TEXT NOT NULL, task_id INTEGER, closed_at TEXT, closed_by TEXT);
-- «Закрыть расчёт по дату (обнулить)» of «Пункты выдачи» (the owner 2026-12-01): one press of «Рассчитан» of everything owed up to `upto`,
-- for all the points (point_id NULL) or one; detail (JSON): the sums of each point and of «К начислению» left, the ids of its point_paid
-- rows («Отменить закрытие» cancels only them)
CREATE TABLE IF NOT EXISTS point_close (
    id INTEGER PRIMARY KEY AUTOINCREMENT, upto TEXT NOT NULL, point_id INTEGER, at TEXT NOT NULL, author TEXT NOT NULL,
    amount REAL NOT NULL, count INTEGER NOT NULL, detail TEXT NOT NULL, cancelled_at TEXT, cancelled_by TEXT);
-- «Сняли с кассы» of a point (ТЗ стр. 107, the owner 2026-12-08): the point took its money from the till on `day`; a payment of the ledger
-- (point_paid row `paid_id`, item «cash:<id>»): «К выплате» falls at once, below 0 — the point's debt, covered by the next accruals.
-- The office confirms («Подтверждено офисом») or cancels it with a reason (kept, marked).
CREATE TABLE IF NOT EXISTS point_cash (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, day TEXT NOT NULL, amount REAL NOT NULL, comment TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, author TEXT NOT NULL, paid_id INTEGER, confirmed_at TEXT, confirmed_by TEXT, cancelled_at TEXT, cancelled_by TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS point_cash_point ON point_cash (point_id, day);
-- «Откуда клиент» = a point (ТЗ 92): the client the point gave by phone, set in the order by the office; a handed client of that point
CREATE TABLE IF NOT EXISTS order_source_point (
    order_id INTEGER PRIMARY KEY, point_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL);
-- the tyres the point physically got for an order (point_arrival, the owner 2026-11-25): the moment they came to «На точке» (this stay),
-- the point and the order's own tyres of that moment, the moment it left the point without a sale (left_at: the day of the fee), the undo
-- of that stage (undone_*), the office's «Шины физически не приезжали» (none_*); the base of the fee of the issue of an order left
-- without a sale
CREATE TABLE IF NOT EXISTS order_arrival (
    order_id INTEGER PRIMARY KEY, arrived_at TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', point_id INTEGER,
    pieces INTEGER NOT NULL DEFAULT 0, left_at TEXT, undone_at TEXT, undone_by TEXT, none_at TEXT, none_by TEXT);
-- a sum of the ledger set by the office (the owner 2026-11-25): an article (issue, handoff, oth, kpi, adj) of an item of a point gets
-- `amount` instead of the counted sum, with a reason; «Отменить начисление» sets 0; undone_at — taken back (the counted sum again)
CREATE TABLE IF NOT EXISTS point_item_fix (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, item TEXT NOT NULL, part TEXT NOT NULL, amount REAL NOT NULL,
    reason TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL, undone_at TEXT, undone_by TEXT);
CREATE INDEX IF NOT EXISTS point_item_fix_item ON point_item_fix (point_id, item);
CREATE TABLE IF NOT EXISTS economics_snapshot (
    day TEXT NOT NULL, brand_key TEXT NOT NULL, ads INTEGER NOT NULL, stock INTEGER NOT NULL, profit REAL NOT NULL,
    sale_total REAL NOT NULL, price_total REAL NOT NULL, no_terms INTEGER NOT NULL, PRIMARY KEY (day, brand_key));
-- price_guard (the owner 2026-10-30): the last accepted supplier's price of a position; a fall of 5 % and more waits (pending) for the owner
CREATE TABLE IF NOT EXISTS price_anchor (goods_id TEXT PRIMARY KEY, base_price REAL NOT NULL, set_at TEXT NOT NULL, how TEXT NOT NULL,
    prev REAL NOT NULL DEFAULT 0, pending REAL NOT NULL DEFAULT 0, pending_since TEXT NOT NULL DEFAULT '', kept REAL NOT NULL DEFAULT 0,
    kept_at TEXT NOT NULL DEFAULT '', kept_by TEXT NOT NULL DEFAULT '', told TEXT NOT NULL DEFAULT '', brand TEXT NOT NULL DEFAULT '',
    told_rise TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS published_state (
    account_id INTEGER NOT NULL DEFAULT 1, goods_id TEXT NOT NULL, price INTEGER NOT NULL, base_price REAL NOT NULL,
    point TEXT NOT NULL, location TEXT NOT NULL DEFAULT 'supplier', first_hold TEXT, snapshot TEXT NOT NULL,
    PRIMARY KEY (account_id, goods_id)
);
CREATE TABLE IF NOT EXISTS suppressed (
    account_id INTEGER NOT NULL DEFAULT 1, goods_id TEXT NOT NULL, PRIMARY KEY (account_id, goods_id)
);
CREATE TABLE IF NOT EXISTS pending_state (
    account_id INTEGER PRIMARY KEY, feed_sha TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS known_point (goods_id TEXT PRIMARY KEY, point TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mapping (
    avito_brand TEXT NOT NULL, model_norm TEXT NOT NULL, avito_model TEXT NOT NULL,
    PRIMARY KEY (avito_brand, model_norm)
);
CREATE TABLE IF NOT EXISTS run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT NOT NULL, dry_run INTEGER NOT NULL,
    input_sha TEXT NOT NULL, summary TEXT NOT NULL, account_id INTEGER
);
CREATE TABLE IF NOT EXISTS settings_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, author TEXT NOT NULL,
    note TEXT NOT NULL, json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings_active (id INTEGER PRIMARY KEY CHECK (id = 1), version_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS draft (
    id INTEGER PRIMARY KEY AUTOINCREMENT, base_version INTEGER NOT NULL, changes TEXT NOT NULL,
    created TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, author TEXT NOT NULL,
    action TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_action ON audit(action, id);          -- the client card reads its events by action
CREATE TABLE IF NOT EXISTS brand_map (brand_key TEXT PRIMARY KEY, avito_brand TEXT NOT NULL);
-- the former name of an Avito model (the owner 2026-10-24, task 2: «Ikon Autograph Ice 9 — преемник Nokian Hakkapeliitta 9»); only the
-- description variable {old_model} reads it, the catalog never shows it
CREATE TABLE IF NOT EXISTS old_model_name (
    avito_brand TEXT NOT NULL, avito_model TEXT NOT NULL, old_name TEXT NOT NULL, updated TEXT NOT NULL, author TEXT NOT NULL,
    PRIMARY KEY (avito_brand, avito_model)
);
CREATE TABLE IF NOT EXISTS model_synonym (                            -- tire_match: one model under two names (rows are only added)
    brand TEXT NOT NULL, alias TEXT NOT NULL, canonical TEXT NOT NULL, author TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (brand, alias)
);
CREATE TABLE IF NOT EXISTS tire_pair (                                -- tire_match: one tire at two suppliers, as once found (rows are only added)
    code_a TEXT NOT NULL, code_b TEXT NOT NULL, identity_a TEXT NOT NULL, identity_b TEXT NOT NULL, found_at TEXT NOT NULL,
    PRIMARY KEY (code_a, code_b)
);
CREATE TABLE IF NOT EXISTS tire_match_switch (                        -- tire_match: an ad of a pair went over to another supplier (rows are only added)
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, ad_id TEXT NOT NULL, from_code TEXT NOT NULL, to_code TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tire_match_switch_ad ON tire_match_switch (account_id, ad_id);
CREATE TABLE IF NOT EXISTS tire_pair_forget (                         -- the owner: a remembered pair is (forgotten=1) or is again (0) out of the
    id INTEGER PRIMARY KEY AUTOINCREMENT, code_a TEXT NOT NULL, code_b TEXT NOT NULL,       -- memory; rows are only added, the last one of a
    forgotten INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL                      -- pair counts (tire_pair is never changed)
);
CREATE INDEX IF NOT EXISTS tire_pair_forget_pair ON tire_pair_forget (code_a, code_b, id);
CREATE TABLE IF NOT EXISTS tire_not_pair (                           -- the owner: two positions are not one tire (apart=1), never merged
    id INTEGER PRIMARY KEY AUTOINCREMENT, code_a TEXT NOT NULL, code_b TEXT NOT NULL,       -- even with both in the unload, or they may be
    apart INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL                          -- again (0); rows are only added, the last counts
);
CREATE INDEX IF NOT EXISTS tire_not_pair_pair ON tire_not_pair (code_a, code_b, id);
CREATE TABLE IF NOT EXISTS seen_goods (
    goods_id TEXT PRIMARY KEY, brand_key TEXT NOT NULL, model_raw TEXT NOT NULL, name TEXT NOT NULL,
    first_run INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS seen_goods_first_run ON seen_goods(first_run);
CREATE TABLE IF NOT EXISTS seen_brand (brand_key TEXT PRIMARY KEY, first_run INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS panel_user (
    login TEXT PRIMARY KEY, password_hash TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS panel_user_role (
    login TEXT PRIMARY KEY, role TEXT NOT NULL DEFAULT 'owner', active INTEGER NOT NULL DEFAULT 1, point_id INTEGER,
    display_name TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS panel_role (
    id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, name TEXT NOT NULL, base TEXT NOT NULL, sections TEXT NOT NULL DEFAULT '',
    rights TEXT NOT NULL DEFAULT '', builtin INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '', removed TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS order_handoff (
    order_id INTEGER PRIMARY KEY, message_id TEXT NOT NULL UNIQUE, point_id INTEGER, sender TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
    need TEXT NOT NULL DEFAULT '', voice INTEGER NOT NULL DEFAULT 0, responsible TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, overdue_at TEXT
);
CREATE TABLE IF NOT EXISTS order_handoff_status (
    order_id INTEGER NOT NULL, status TEXT NOT NULL, at TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT '', PRIMARY KEY (order_id, status)
);
CREATE TABLE IF NOT EXISTS order_handoff_source (
    order_id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'vk', chat_row INTEGER, call_id TEXT NOT NULL DEFAULT '', size TEXT NOT NULL DEFAULT '',
    season TEXT NOT NULL DEFAULT '', brand TEXT NOT NULL DEFAULT '', comment TEXT NOT NULL DEFAULT '', taken_at TEXT, taken_by TEXT NOT NULL DEFAULT '',
    taken_how TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_handoff_source_chat ON order_handoff_source (chat_row);
CREATE TABLE IF NOT EXISTS client (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '', merged_into INTEGER
);
CREATE TABLE IF NOT EXISTS client_phone (phone TEXT PRIMARY KEY, client_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS client_phone_client ON client_phone (client_id);
CREATE TABLE IF NOT EXISTS client_peer (account_id INTEGER NOT NULL, peer_id TEXT NOT NULL, client_id INTEGER NOT NULL, PRIMARY KEY (account_id, peer_id));
CREATE TABLE IF NOT EXISTS client_order (order_id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL, how TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS client_order_client ON client_order (client_id);
CREATE TABLE IF NOT EXISTS order_oth_client (order_id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL, how TEXT NOT NULL DEFAULT '',
    linked_at TEXT NOT NULL DEFAULT '', detached_at TEXT NOT NULL, detached_by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS oth_return (item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, qty INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS oth_return_order ON oth_return (order_id);
-- the return of the goods of «На ОТХ» to the supplier (the owner 2026-10-29): agreed with the supplier for an odd date (the owner, the
-- partner), then the point signs the paper act МХ-3 and gives the tyres (order_oth.agree / sign_act)
CREATE TABLE IF NOT EXISTS oth_return_plan (order_id INTEGER PRIMARY KEY, agreed_at TEXT NOT NULL, agreed_by TEXT NOT NULL, return_date TEXT NOT NULL,
    signed_at TEXT, signed_by TEXT NOT NULL DEFAULT '');
-- the act of a return as a file (oth_return_act, the owner 2026-11-12): one PDF per point and date of the return, the file itself in `data`
CREATE TABLE IF NOT EXISTS oth_return_act (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, return_date TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
    data BLOB NOT NULL, uploaded_at TEXT NOT NULL, uploaded_by TEXT NOT NULL DEFAULT '', UNIQUE (point_id, return_date)
);
-- «Взять с ОТХ» (oth_sale, the owner 2026-10-29): the position item_id of a new order is `qty` tyres taken from the position from_item of the
-- order from_order standing on «На ОТХ» (its quantity was lowered by them). sale_id: its sale once written (counted at the purchase of the old
-- order, never at WebMIM's price of the new one). undone_at: given back by «Вернуть на ОТХ» (the row stays: the Google table follows it).
CREATE TABLE IF NOT EXISTS order_item_oth (item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, from_item INTEGER NOT NULL, from_order INTEGER NOT NULL,
    qty INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL, sale_id INTEGER, undone_at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS order_item_oth_from ON order_item_oth (from_order);
-- «Свой остаток (ОТХ)» of the catalog card (oth_manual, the owner 2026-11-03): tyres of ours at a point entered by hand, counted as «На ОТХ»;
-- a row is removed when its quantity is 0. The log keeps every change (before → after) with who, when and why.
CREATE TABLE IF NOT EXISTS oth_manual (id INTEGER PRIMARY KEY AUTOINCREMENT, goods_id TEXT NOT NULL, point_id INTEGER NOT NULL, qty INTEGER NOT NULL,
    author TEXT NOT NULL, at TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', UNIQUE (goods_id, point_id));
CREATE TABLE IF NOT EXISTS oth_manual_log (id INTEGER PRIMARY KEY AUTOINCREMENT, goods_id TEXT NOT NULL, point_id INTEGER NOT NULL,
    before INTEGER NOT NULL, after INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', why TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS oth_manual_log_goods ON oth_manual_log (goods_id);
-- «Вес и объём» of a position (tire_spec, the owner 2026-12-04): one tyre's weight (kg) and volume (m³) entered by hand, NULL = not given;
-- the log keeps every change (before → after as text). Nothing of the feed, the prices or the money reads them.
CREATE TABLE IF NOT EXISTS tire_spec (goods_id TEXT PRIMARY KEY, weight_kg REAL, volume_m3 REAL, at TEXT NOT NULL, author TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tire_spec_log (id INTEGER PRIMARY KEY AUTOINCREMENT, goods_id TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
    at TEXT NOT NULL, author TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS tire_spec_log_goods ON tire_spec_log (goods_id);
-- «Бренды» of an Avito account (account_brand_off, the owner 2026-12-07): a brand of the general «Бренды» this account does not carry.
-- No row: the account carries every brand (the feed as before). The general switch-off stays above it: an account only narrows.
CREATE TABLE IF NOT EXISTS account_brand_off (account_id INTEGER NOT NULL, brand_key TEXT NOT NULL, PRIMARY KEY (account_id, brand_key));
-- «Каналы продаж» (channels.py, the owner 2026-12-07). channel: «avito:<id>» or «site». channel_off: a value of a block of «Что выгружать»
-- (brands, seasons, studs, radii, cars, suppliers) this channel does not carry; none: «Как общие». channel_markup: the dated corrections
-- in percentage points over the general percent (brand '*' = all brands; season/size '*' = the whole brand); valid_from '' = since always
-- (moved once from account.price_delta and the config «brand_delta», channels.move_once), a later day = planned, cancelled_at = cancelled.
CREATE TABLE IF NOT EXISTS channel_off (channel TEXT NOT NULL, block TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (channel, block, value));
-- «Категории товаров» (categories.py, the owner 2026-12-17): a category of a supplier switched by the owner; no row: the category's default.
CREATE TABLE IF NOT EXISTS category_supplier (category TEXT NOT NULL, supplier_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
    at TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY (category, supplier_id));
CREATE TABLE IF NOT EXISTS channel_markup (id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, brand TEXT NOT NULL, season TEXT NOT NULL,
    size TEXT NOT NULL, delta REAL NOT NULL, valid_from TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, author TEXT NOT NULL,
    cancelled_at TEXT, cancelled_by TEXT);
CREATE INDEX IF NOT EXISTS channel_markup_channel ON channel_markup (channel, valid_from, id);
-- More channels (channels.py, the owner 2026-12-08): sales_channel — a channel added on «Каналы продаж» («ch:<id>»): another site or an own
-- channel (Дром, Маркет…), its link to a file of positions by `token`, switched off by `enabled`. channel_brand — a brand the general
-- «Бренды и наценки» do not carry, added to one channel only: its own percent per season (до R17 / от R18), on or off.
CREATE TABLE IF NOT EXISTS sales_channel (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, token TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, author TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS channel_brand (channel TEXT NOT NULL, brand_key TEXT NOT NULL, season TEXT NOT NULL, pct_small REAL NOT NULL,
    pct_large REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, at TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY (channel, brand_key, season));
-- channel_brand_pending (the owner 2026-12-24): a brand added to a channel's «Свои бренды» without a percent yet — «нужна наценка»; it goes
-- nowhere until a percent of some season is set (then its rows are in channel_brand and this row goes). Nothing of the feed reads it.
CREATE TABLE IF NOT EXISTS channel_brand_pending (channel TEXT NOT NULL, brand_key TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL,
    PRIMARY KEY (channel, brand_key));
-- «Свой склад» (stock_places, the owner 2026-12-02, step 2 of the map): only with «Модуль: Свой склад» on (off by default). The places of the
-- own warehouse and their moves; a move row is one effect ± pieces on one place (a transfer is two rows with the same `pair`), the balance is
-- the sum. Nothing of the feed, the prices, the money or the points reads them.
CREATE TABLE IF NOT EXISTS stock_place (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT 'own',
    active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS stock_move (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, author TEXT NOT NULL, kind TEXT NOT NULL,
    place_id INTEGER NOT NULL, goods_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', delta INTEGER NOT NULL, pair INTEGER,
    note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS stock_move_place ON stock_move (place_id, goods_id);
-- «Объединить заказы» (order_merge, the owner 2026-10-30): a merge of sources into a new order; each source as it stood (for «Разъединить»);
-- each position given (oth: through order_item_oth, the source stood on «На ОТХ»)
CREATE TABLE IF NOT EXISTS order_merge (id INTEGER PRIMARY KEY AUTOINCREMENT, into_order INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL,
    undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS order_merge_into ON order_merge (into_order);
CREATE TABLE IF NOT EXISTS order_merge_source (merge_id INTEGER NOT NULL, order_id INTEGER NOT NULL, position INTEGER NOT NULL DEFAULT 0,
    ref INTEGER NOT NULL DEFAULT 0, stage_id INTEGER NOT NULL, entered_at TEXT NOT NULL DEFAULT '', cancel_reason TEXT NOT NULL DEFAULT '',
    reserve_until TEXT NOT NULL DEFAULT '', chats TEXT NOT NULL DEFAULT '[]', calls TEXT NOT NULL DEFAULT '[]', callbacks TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (merge_id, order_id));
CREATE INDEX IF NOT EXISTS order_merge_source_order ON order_merge_source (order_id);
CREATE TABLE IF NOT EXISTS order_merge_item (item_id INTEGER PRIMARY KEY, merge_id INTEGER NOT NULL, from_item INTEGER NOT NULL,
    from_order INTEGER NOT NULL, qty INTEGER NOT NULL, oth INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS order_merge_item_from ON order_merge_item (from_order);
-- «Цепочка заказов» (order_chain, the owner 2026-11-19): the orders of one client tied, not merged; chain: the number they share
CREATE TABLE IF NOT EXISTS order_chain (order_id INTEGER PRIMARY KEY, chain INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL,
    made_from INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS order_chain_chain ON order_chain (chain);
CREATE TABLE IF NOT EXISTS client_chat (chat_row INTEGER PRIMARY KEY, client_id INTEGER NOT NULL, how TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS client_chat_client ON client_chat (client_id);
CREATE TABLE IF NOT EXISTS avito_call (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, call_id INTEGER NOT NULL, call_at TEXT NOT NULL,
    buyer_phone TEXT NOT NULL DEFAULT '', seller_phone TEXT NOT NULL DEFAULT '', virtual_phone TEXT NOT NULL DEFAULT '', item_id TEXT NOT NULL DEFAULT '',
    talk_seconds INTEGER NOT NULL DEFAULT 0, wait_seconds INTEGER NOT NULL DEFAULT 0, answered INTEGER NOT NULL DEFAULT 0, point_id INTEGER,
    order_id INTEGER, record_state TEXT NOT NULL DEFAULT '', record_file TEXT NOT NULL DEFAULT '', record_size INTEGER NOT NULL DEFAULT 0,
    record_until TEXT NOT NULL DEFAULT '', record_tries INTEGER NOT NULL DEFAULT 0, record_tried_at TEXT NOT NULL DEFAULT '',
    record_deleted_at TEXT NOT NULL DEFAULT '', synced_at TEXT NOT NULL DEFAULT '', UNIQUE (account_id, call_id)
);
CREATE INDEX IF NOT EXISTS avito_call_at ON avito_call (call_at);
CREATE INDEX IF NOT EXISTS avito_call_phone ON avito_call (buyer_phone);
CREATE INDEX IF NOT EXISTS avito_call_record ON avito_call (record_state);
CREATE TABLE IF NOT EXISTS client_call (call_row INTEGER PRIMARY KEY, client_id INTEGER NOT NULL, how TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS client_call_client ON client_call (client_id);
-- CRM (the owner 2026-10-23): the client's tags typed by hand («Прагматик», free ones; «передан точкой» is read from the handoffs, never kept)
-- and the pairs a person said are not one client (never proposed to join again; a < b)
CREATE TABLE IF NOT EXISTS client_tag (client_id INTEGER NOT NULL, tag TEXT NOT NULL, at TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', PRIMARY KEY (client_id, tag));
CREATE INDEX IF NOT EXISTS client_tag_tag ON client_tag (tag);
CREATE TABLE IF NOT EXISTS client_pair_skip (a INTEGER NOT NULL, b INTEGER NOT NULL, at TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', PRIMARY KEY (a, b));
CREATE TABLE IF NOT EXISTS panel_invite (
    token_hash TEXT PRIMARY KEY, role TEXT NOT NULL, point_id INTEGER, display_name TEXT NOT NULL DEFAULT '', created TEXT NOT NULL,
    expires TEXT NOT NULL, created_by TEXT NOT NULL, used_at TEXT, used_by TEXT, revoked_at TEXT
);
-- «Сбросить вход» (the owner 2026-11-03): a one-time link for one user to set a new password and, if wanted, a new login; only the hash
CREATE TABLE IF NOT EXISTS panel_login_reset (
    token_hash TEXT PRIMARY KEY, login TEXT NOT NULL, created TEXT NOT NULL, expires TEXT NOT NULL, created_by TEXT NOT NULL,
    used_at TEXT, used_as TEXT, revoked_at TEXT
);
-- the conditions of a client (a buyer; the owner 2026-10-29): subject '*' is the role's (the default), else a login. The price is the purchase
-- + the % of the brand by the diameter (pct_small up to R17, pct_large from R18); NULL: the role's. client_brand is the set of brands
-- (brands_mode 'own'; '*' always 'own') and the % of a brand (NULL: the subject's general one)
CREATE TABLE IF NOT EXISTS client_terms (
    subject TEXT PRIMARY KEY, pct_small REAL, pct_large REAL, brands_mode TEXT NOT NULL DEFAULT 'inherit',
    updated TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS client_brand (
    subject TEXT NOT NULL, brand_key TEXT NOT NULL, pct_small REAL, pct_large REAL, PRIMARY KEY (subject, brand_key)
);
-- since 2026-10-31 (the owner): a client's own % of a brand (bare key) as a shift in points from our % of the tyre (the feed's general
-- settings: its brand at its supplier, its season), up to R17 / from R18; `*_abs` = 1: the client's % as it is (we have no % of the brand).
-- client_brand and the rows of client_terms are not read any more (kept: nothing is deleted)
CREATE TABLE IF NOT EXISTS client_brand_pct (
    login TEXT NOT NULL, brand_key TEXT NOT NULL, small REAL, small_abs INTEGER NOT NULL DEFAULT 0, large REAL,
    large_abs INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (login, brand_key)
);
-- since 2026-12-17 (the owner): a brand switched on or off for ONE client over the channel «Панель клиента (B2B)» and the general
-- settings (client_brands.py): state 'on' (shown even when the channel or the general ones have it off) / 'off' (never shown to it)
CREATE TABLE IF NOT EXISTS client_brand_flag (login TEXT NOT NULL, brand_key TEXT NOT NULL, state TEXT NOT NULL,
    at TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', PRIMARY KEY (login, brand_key));
CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- «Пользователи → Входы и сессии» (users_admin.py, the owner 2026-12-17): every sign-in to the panel (ok or a wrong password, the login as
-- typed, the address and the browser as given) and every session (sid: a random mark in the person's cookie; ended: «Завершить»). New
-- tables only: nothing of before is changed; the journal keeps the login as written (a renamed login keeps its old rows)
CREATE TABLE IF NOT EXISTS panel_login_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, login TEXT NOT NULL, ok INTEGER NOT NULL, ip TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL DEFAULT '', sid TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS panel_login_log_login ON panel_login_log (login, at);
CREATE TABLE IF NOT EXISTS panel_session (
    sid TEXT PRIMARY KEY, login TEXT NOT NULL, started TEXT NOT NULL, seen TEXT NOT NULL, ip TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL DEFAULT '', ended TEXT NOT NULL DEFAULT '', ended_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS panel_session_login ON panel_session (login, ended);
CREATE TABLE IF NOT EXISTS login_attempt (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ip TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempt_ip_at ON login_attempt (ip, at);      -- the count of one address on every sign-in
CREATE INDEX IF NOT EXISTS login_attempt_at ON login_attempt (at);             -- the count of all addresses and the cleanup of the day before
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, feed_token TEXT NOT NULL UNIQUE,
    live INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, description_template TEXT,
    chats_enabled INTEGER NOT NULL DEFAULT 0, feed_enabled INTEGER NOT NULL DEFAULT 1, feed_mode TEXT NOT NULL DEFAULT 'generated', chats_send INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS avito_address (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, position INTEGER NOT NULL,
    name TEXT NOT NULL, address_id TEXT NOT NULL, enabled INTEGER NOT NULL, share REAL NOT NULL,
    UNIQUE (account_id, address_id)
);
CREATE TABLE IF NOT EXISTS point_rule (
    account_id INTEGER NOT NULL, brand_key TEXT NOT NULL, season TEXT NOT NULL, address_id TEXT NOT NULL,
    PRIMARY KEY (account_id, brand_key, season)
);
CREATE TABLE IF NOT EXISTS supplier (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS connection (
    kind TEXT NOT NULL, owner_id INTEGER NOT NULL DEFAULT 0, config TEXT NOT NULL DEFAULT '{}',
    last_check_at TEXT, last_check_status TEXT, PRIMARY KEY (kind, owner_id)
);
CREATE TABLE IF NOT EXISTS secret (
    kind TEXT NOT NULL, owner_id INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL,
    ciphertext TEXT NOT NULL, updated TEXT NOT NULL, PRIMARY KEY (kind, owner_id, name)
);
CREATE TABLE IF NOT EXISTS avito_ad (
    account_id INTEGER NOT NULL, avito_id INTEGER NOT NULL, ad_id TEXT, title TEXT NOT NULL DEFAULT '', price INTEGER,
    status TEXT NOT NULL DEFAULT '', seen_at TEXT NOT NULL, PRIMARY KEY (account_id, avito_id)
);
CREATE TABLE IF NOT EXISTS ad_stat (
    account_id INTEGER NOT NULL, avito_id INTEGER NOT NULL, day TEXT NOT NULL,
    views INTEGER NOT NULL DEFAULT 0, contacts INTEGER NOT NULL DEFAULT 0, favorites INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, avito_id, day)
);
-- «Аналитика рекламы» (the owner 2026-11-11, read only): what Avito took for an ad on a day, in rubles (stats v2 gives kopecks), with the
-- views and contacts of the same answer. avito_id 0 is the mark «the day was read» (a day without spending leaves no other row)
CREATE TABLE IF NOT EXISTS ad_spend_day (
    account_id INTEGER NOT NULL, avito_id INTEGER NOT NULL, day TEXT NOT NULL, spend REAL NOT NULL DEFAULT 0,
    presence REAL NOT NULL DEFAULT 0, promo REAL NOT NULL DEFAULT 0, views INTEGER NOT NULL DEFAULT 0, contacts INTEGER NOT NULL DEFAULT 0,
    read_at TEXT NOT NULL DEFAULT '', PRIMARY KEY (account_id, avito_id, day)
);
-- the last reading of an ad's price of a view (cpxpromo), in rubles; options: the JSON of Avito's bids[] as read (prices in rubles)
CREATE TABLE IF NOT EXISTS ad_bid (
    account_id INTEGER NOT NULL, avito_id INTEGER NOT NULL, taken_at TEXT NOT NULL, mode TEXT NOT NULL DEFAULT '',
    bid REAL, day_limit REAL, rec_bid REAL, min_bid REAL, max_bid REAL, options TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (account_id, avito_id)
);
CREATE TABLE IF NOT EXISTS retired_ad (
    account_id INTEGER NOT NULL, goods_id TEXT NOT NULL, ad_id TEXT NOT NULL, identity TEXT NOT NULL, removed_at TEXT NOT NULL,
    PRIMARY KEY (account_id, goods_id)
);
CREATE TABLE IF NOT EXISTS ad_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, account_id INTEGER NOT NULL, goods_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '', event TEXT NOT NULL, reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ad_event_at ON ad_event (at);
CREATE INDEX IF NOT EXISTS ad_event_goods ON ad_event (goods_id, at);
CREATE TABLE IF NOT EXISTS catalog_probe (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, source TEXT NOT NULL, items INTEGER NOT NULL,
    published INTEGER NOT NULL, present INTEGER NOT NULL, absent INTEGER NOT NULL, low INTEGER NOT NULL, waiting INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_item (
    goods_id TEXT PRIMARY KEY, supplier_id INTEGER NOT NULL DEFAULT 1, data TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    last_stock INTEGER NOT NULL DEFAULT 0, last_price REAL NOT NULL DEFAULT 0, gone_since TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS catalog_item_gone ON catalog_item (gone_since);
CREATE TABLE IF NOT EXISTS supplier_price_change (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, goods_id TEXT NOT NULL, was REAL NOT NULL, price REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS supplier_price_change_goods ON supplier_price_change (goods_id, id);
CREATE TABLE IF NOT EXISTS supplier_price_last (goods_id TEXT PRIMARY KEY, price REAL NOT NULL, since TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS purchase_alert (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, first_change INTEGER NOT NULL, last_change INTEGER NOT NULL, total INTEGER NOT NULL, head TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS order_stage (
    id INTEGER PRIMARY KEY AUTOINCREMENT, pipeline_id INTEGER NOT NULL DEFAULT 1, code TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#98A2B3', position INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'open',
    hint TEXT NOT NULL DEFAULT '', limit_hours INTEGER NOT NULL DEFAULT 0
);
-- the funnels of the orders (the owner 2026-12-01, step 1 of the map): «Воронка 1» (id 1) is the one every order had before; a stage
-- belongs to one funnel (order_stage.pipeline_id), an order to the funnel of its stage (order_card.pipeline_id, kept by a trigger)
CREATE TABLE IF NOT EXISTS order_pipeline (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS order_card (
    id INTEGER PRIMARY KEY AUTOINCREMENT, pipeline_id INTEGER NOT NULL DEFAULT 1, stage_id INTEGER NOT NULL,
    client_name TEXT NOT NULL DEFAULT '', client_phone TEXT NOT NULL DEFAULT '', avito_chat TEXT NOT NULL DEFAULT '',
    point_id INTEGER, delivery_date TEXT NOT NULL DEFAULT '', delivery_time TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '', comment TEXT NOT NULL DEFAULT '',
    webmim_id TEXT NOT NULL DEFAULT '', webmim_number TEXT NOT NULL DEFAULT '', webmim_status TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '', return_kind TEXT NOT NULL DEFAULT '', return_reason TEXT NOT NULL DEFAULT '',
    return_amount REAL NOT NULL DEFAULT 0, sale_ids TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT '', deal_kind TEXT NOT NULL DEFAULT 'webmim', transfer_number TEXT NOT NULL DEFAULT '',
    settled_point_at TEXT NOT NULL DEFAULT '', codes_written_off_at TEXT NOT NULL DEFAULT '', settled_supplier_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, created_by TEXT NOT NULL, entered_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, goods_id TEXT NOT NULL, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL,
    brand_key TEXT NOT NULL DEFAULT '', season TEXT NOT NULL DEFAULT 'all', diameter INTEGER NOT NULL DEFAULT 0,
    territory TEXT NOT NULL DEFAULT '', qty INTEGER NOT NULL, supplier_price REAL NOT NULL, sale_unit REAL NOT NULL,
    terms TEXT NOT NULL DEFAULT '{}', fee_pct REAL NOT NULL DEFAULT 0, promo_pct REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS order_item_order ON order_item (order_id);
-- a position removed from its order (orders.remove_item, 2026-11-02): kept for the client's history (clients.purchases_view, «удалён»);
-- `data` is the whole order_item row as JSON. Only added to, never read back into order_item.
CREATE TABLE IF NOT EXISTS order_item_removed (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL, order_id INTEGER NOT NULL, name TEXT NOT NULL DEFAULT '',
    qty INTEGER NOT NULL DEFAULT 0, sale_unit REAL NOT NULL DEFAULT 0, data TEXT NOT NULL DEFAULT '{}', removed_at TEXT NOT NULL,
    removed_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_item_removed_order ON order_item_removed (order_id);
-- «Передать клиента» from a point's chat (chat_handover.py, 2026-11-02): lit in «Чаты» while taken_at is NULL; `tasks`: JSON list of the
-- ids of its tasks «Взять клиента» (callback_task); taken_how: take (the button in the chat) | task (a task closed in «Задачи»).
CREATE TABLE IF NOT EXISTS chat_handover (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_row INTEGER NOT NULL, point_id INTEGER, point_name TEXT NOT NULL DEFAULT '', at TEXT NOT NULL,
    handed_by TEXT NOT NULL DEFAULT '', tasks TEXT NOT NULL DEFAULT '[]', taken_at TEXT, taken_by TEXT, taken_how TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS chat_handover_chat ON chat_handover (chat_row, taken_at);
-- «Доставка в другой город» of an order (order_intercity.py, the owner 2026-11-02): the city, the transport company (ПЭК, КИТ), the track
-- number; `enabled` is the checkbox. The labels of the transport company are PDF files of the order (order_label, the file itself in `data`).
CREATE TABLE IF NOT EXISTS order_intercity (
    order_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, city TEXT NOT NULL DEFAULT '', carrier TEXT NOT NULL DEFAULT '',
    track TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL, updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS order_label (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, data BLOB NOT NULL,
    uploaded_at TEXT NOT NULL, uploaded_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_label_order ON order_label (order_id);
-- «Товарный чек» sent to the order's chat (order_receipt.py, the owner 2026-11-13): the picture and the PDF, once per mark of the window
CREATE TABLE IF NOT EXISTS order_receipt (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, token TEXT NOT NULL UNIQUE, title TEXT NOT NULL, total REAL NOT NULL,
    chat_row INTEGER, image BLOB NOT NULL, pdf BLOB NOT NULL, made_at TEXT NOT NULL, made_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_receipt_order ON order_receipt (order_id);
CREATE TABLE IF NOT EXISTS order_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL,
    kind TEXT NOT NULL, text TEXT NOT NULL, level TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_event_order ON order_event (order_id, id);
CREATE TABLE IF NOT EXISTS order_event_seen (
    login TEXT NOT NULL, order_id INTEGER NOT NULL, last_id INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (login, order_id)
);
CREATE TABLE IF NOT EXISTS order_event_ack (
    event_id INTEGER NOT NULL, login TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL DEFAULT '', PRIMARY KEY (event_id, login)
);
-- the orders of the supplier's WebMIM as its API last gave them (webmim_match.sync; read only, never sent back). server: test / prod.
-- create_date: ISO, Moscow; sum: of the positions (the order has none), NULL until they are read; items: JSON of the positions, NULL the same.
CREATE TABLE IF NOT EXISTS webmim_order (
    server TEXT NOT NULL, id TEXT NOT NULL, number TEXT NOT NULL DEFAULT '', status_code TEXT NOT NULL DEFAULT '',
    status_text TEXT NOT NULL DEFAULT '', create_date TEXT NOT NULL DEFAULT '', external_number TEXT NOT NULL DEFAULT '',
    customer_name TEXT NOT NULL DEFAULT '', customer_phone_norm TEXT NOT NULL DEFAULT '', sum REAL, items TEXT,
    fingerprint TEXT NOT NULL DEFAULT '', seen_at TEXT NOT NULL, items_at TEXT NOT NULL DEFAULT '', PRIMARY KEY (server, id)
);
CREATE INDEX IF NOT EXISTS webmim_order_number ON webmim_order (server, number);
-- «Оформить в WebMIM» (webmim_create): one row per order of the panel. server: test / prod, where it is made; state: running (a press is at work),
-- unknown (the answer to the order was lost: it may be made), refused (WebMIM or a check said no, nothing made), partial (made, positions lacking),
-- done. first_at: the first press whose order may be made (kept by «Досоздать»; the WebMIM order carries no number of the panel, nothing looks
-- for it by one: a lost answer waits for a person, webmim_create.resolve); webmim_id: the order made by the button.
CREATE TABLE IF NOT EXISTS webmim_create (
    order_id INTEGER PRIMARY KEY, server TEXT NOT NULL, state TEXT NOT NULL, first_at TEXT NOT NULL, started_at TEXT NOT NULL,
    author TEXT NOT NULL, webmim_id TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
);
-- the owner's Google table of orders (order_sheet): an order placed while the table is on. rows: what the table confirmed per row (mark →
-- columns; _missing: the owner deleted the row, _gone: the position left the order); seen_event: the last record of the order's journal looked
-- at; failing/next_at: the streak of failures and the next try; claim_until: a sender is at it.
CREATE TABLE IF NOT EXISTS sheet_order (
    order_id INTEGER PRIMARY KEY, placed_at TEXT NOT NULL, rows TEXT NOT NULL DEFAULT '{}', sent_at TEXT NOT NULL DEFAULT '',
    seen_event INTEGER NOT NULL DEFAULT 0, failing INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', next_at TEXT NOT NULL DEFAULT '',
    claim_until TEXT NOT NULL DEFAULT ''
);
-- the person's own settings of the panel (user_prefs): login → key → JSON (the columns of the list of orders, later the filters).
CREATE TABLE IF NOT EXISTS user_pref (
    login TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (login, key)
);
-- the client's cart (shop_cart.py, the owner 2026-10-30): only what and how many; the price and the stock are taken anew at the checkout
CREATE TABLE IF NOT EXISTS shop_cart (
    login TEXT NOT NULL, goods_id TEXT NOT NULL, qty INTEGER NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (login, goods_id)
);
-- the client's own contacts for the orders (asked at the first order, kept for the next)
CREATE TABLE IF NOT EXISTS client_profile (login TEXT PRIMARY KEY, phone TEXT NOT NULL, address TEXT NOT NULL, updated_at TEXT NOT NULL);
-- the orders a client placed from the catalog: «Мои заказы» shows only these, of this login
CREATE TABLE IF NOT EXISTS shop_order (order_id INTEGER PRIMARY KEY, login TEXT NOT NULL, created_at TEXT NOT NULL,
    way TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '');      -- how the client chose to receive it: «point» (the point's name) / «delivery» (the address)
CREATE INDEX IF NOT EXISTS shop_order_login ON shop_order (login);
-- the section «B2B» (b2b_clients.py, the owner 2026-12-07): the office's card of a client login (role «client») — the kind, the legal
-- data, the manager, the status («paused»: signs in, never orders; «off» is panel_user_role.active = 0), the level (b2b_level, the office's
-- list), the source, the tags, the notes, the start; the contacts with their roles; the addresses of delivery the client picks at the
-- checkout (one «по умолчанию»; a removed one keeps its row with removed_at); the requests (b2b_request: «address» from the client's
-- profile now, «site» later) — accepted or rejected with a reason. The name is display_name, the main phone client_profile.phone.
CREATE TABLE IF NOT EXISTS b2b_client (login TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT '', legal_name TEXT NOT NULL DEFAULT '',
    inn TEXT NOT NULL DEFAULT '', legal_address TEXT NOT NULL DEFAULT '', manager TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active', level_id INTEGER, source TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '', started_on TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '');
-- «B2B → Компании» (b2b_groups.py, the owner 2026-12-25): a company of two and more points; a point is a b2b_client (company_id names
-- its company, its money stays by its login); a person (b2b_member) has a login of its own (role «client»), bound to a point
-- (point_login) or, with point_login '', the owner of the client (every point)
CREATE TABLE IF NOT EXISTS b2b_company (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, legal_name TEXT NOT NULL DEFAULT '',
    inn TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '', removed_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS b2b_member (login TEXT PRIMARY KEY, company_id INTEGER NOT NULL, point_login TEXT NOT NULL DEFAULT '',
    job TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, created_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS b2b_member_company ON b2b_member (company_id);
CREATE TABLE IF NOT EXISTS b2b_contact (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, removed_at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS b2b_contact_login ON b2b_contact (login);
CREATE TABLE IF NOT EXISTS b2b_level (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created_at TEXT NOT NULL,
    removed_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS b2b_address (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '', street TEXT NOT NULL DEFAULT '', house TEXT NOT NULL DEFAULT '', recipient TEXT NOT NULL DEFAULT '',
    recipient_phone TEXT NOT NULL DEFAULT '', driver_note TEXT NOT NULL DEFAULT '', is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, removed_at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS b2b_address_login ON b2b_address (login);
-- «Пункт выдачи» of a B2B client (b2b_methods.py, the owner 2026-12-10): the point of the panel made for the client once, bound to its login
CREATE TABLE IF NOT EXISTS b2b_point (login TEXT PRIMARY KEY, point_id INTEGER NOT NULL UNIQUE, created_at TEXT NOT NULL, author TEXT NOT NULL);
-- «Наличные за выдачу» (b2b_cash.py, the owner 2026-12-10): «Получено» — the partner handed its cash over; `op_id` — its transfer of ДДС
CREATE TABLE IF NOT EXISTS b2b_cash (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, day TEXT NOT NULL, amount REAL NOT NULL,
    wallet TEXT NOT NULL, op_id INTEGER NOT NULL, comment TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, author TEXT NOT NULL,
    undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS b2b_request (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, login TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'new', reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT '', decided_by TEXT NOT NULL DEFAULT '', result_id INTEGER);
CREATE INDEX IF NOT EXISTS b2b_request_status ON b2b_request (status, login);
-- The client's own prices and links (client_prices.py, client_share.py; the owner 2026-12-08): its markup rules (brand / season / radius,
-- the most exact one wins) and hand prices of tyres; a link «Поделиться» (3 days, a token made of a salt and the panel's secret, only its
-- hash looked up), the tyres of it with the client's final prices, the requests of its buyers («Хочу эти шины») that only the client sees.
CREATE TABLE IF NOT EXISTS client_markup (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, brand TEXT NOT NULL DEFAULT '',
    season TEXT NOT NULL DEFAULT '', radius INTEGER NOT NULL DEFAULT 0, pct REAL NOT NULL, created_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS client_markup_key ON client_markup (login, brand, season, radius);
CREATE TABLE IF NOT EXISTS client_hand_price (login TEXT NOT NULL, goods_id TEXT NOT NULL, price INTEGER NOT NULL, label TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL, PRIMARY KEY (login, goods_id));
CREATE TABLE IF NOT EXISTS client_share (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, salt TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL, show_price INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT NOT NULL DEFAULT '',
    views INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS client_share_login ON client_share (login, created_at);
CREATE TABLE IF NOT EXISTS client_share_item (share_id INTEGER NOT NULL, pos INTEGER NOT NULL, goods_id TEXT NOT NULL, qty INTEGER NOT NULL,
    price INTEGER NOT NULL, data TEXT NOT NULL DEFAULT '{}', PRIMARY KEY (share_id, pos));
CREATE TABLE IF NOT EXISTS client_share_request (id INTEGER PRIMARY KEY AUTOINCREMENT, share_id INTEGER NOT NULL, login TEXT NOT NULL,
    name TEXT NOT NULL, phone TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'new', created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS client_share_request_login ON client_share_request (login, status);
-- «B2B → Программы» (b2b_program.py, the owner 2026-12-07): the formats of a client («Продаёт» / «Выдаёт» / «Передаёт», any together;
-- only «Продаёт» acts now), its level of each month (kind «bought»: by the tyres bought the month before; «issued» — «Выдаёт», the next
-- PR; source first / recount / manual with a reason) and the program's prices of each position of a placed order (the recommended
-- price = our Avito price, the client's price; guarded: the hidden guard of our earning shrank the discount).
CREATE TABLE IF NOT EXISTS b2b_program_client (login TEXT PRIMARY KEY, sells INTEGER NOT NULL DEFAULT 0, issues INTEGER NOT NULL DEFAULT 0,
    hands INTEGER NOT NULL DEFAULT 0, sells_since TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS b2b_program_month (login TEXT NOT NULL, month TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'bought', tier TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, author TEXT NOT NULL,
    PRIMARY KEY (login, month, kind));
CREATE TABLE IF NOT EXISTS b2b_program_line (order_id INTEGER NOT NULL, goods_id TEXT NOT NULL, login TEXT NOT NULL, tier TEXT NOT NULL,
    rec_unit INTEGER NOT NULL, price_unit INTEGER NOT NULL, guarded INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
    PRIMARY KEY (order_id, goods_id));
-- «B2B → Программы (KPI)» (b2b_kpi.py, the owner 2026-12-25): a program and its versions («Действует с», undone_at: «Отменить»), the
-- decisions of a period (accrued / refused; undone_at: «Отменить начисление», the row stays), the bonus balance (award / writeoff)
CREATE TABLE IF NOT EXISTS b2b_kpi_program (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, created_by TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS b2b_kpi_version (id INTEGER PRIMARY KEY AUTOINCREMENT, program_id INTEGER NOT NULL, since TEXT NOT NULL,
    data TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL, undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS b2b_kpi_version_program ON b2b_kpi_version (program_id, since);
CREATE TABLE IF NOT EXISTS b2b_kpi_award (id INTEGER PRIMARY KEY AUTOINCREMENT, program_id INTEGER NOT NULL, version_id INTEGER NOT NULL,
    period TEXT NOT NULL, login TEXT NOT NULL, status TEXT NOT NULL, method TEXT NOT NULL, amount REAL NOT NULL DEFAULT 0,
    pct REAL NOT NULL DEFAULT 0, brands TEXT NOT NULL DEFAULT '', valid_from TEXT NOT NULL DEFAULT '', valid_to TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '', month TEXT NOT NULL DEFAULT '', facts TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, author TEXT NOT NULL, undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT '',
    undo_reason TEXT NOT NULL DEFAULT '', tier_was TEXT NOT NULL DEFAULT '');
CREATE UNIQUE INDEX IF NOT EXISTS b2b_kpi_award_one ON b2b_kpi_award (program_id, period, login) WHERE undone_at = '';
CREATE INDEX IF NOT EXISTS b2b_kpi_award_login ON b2b_kpi_award (login, method);
CREATE TABLE IF NOT EXISTS b2b_kpi_bonus (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, kind TEXT NOT NULL, amount REAL NOT NULL,
    award_id INTEGER, order_id INTEGER, comment TEXT NOT NULL DEFAULT '', day TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL,
    undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT '', undo_reason TEXT NOT NULL DEFAULT '', money_id INTEGER);
CREATE INDEX IF NOT EXISTS b2b_kpi_bonus_login ON b2b_kpi_bonus (login);
-- «Продажи → B2B»: the money of a client (b2b_money.py, the owner 2026-12-08): every payment and advance (kind deposit / withdraw /
-- balance_pay / pay; undone_at: undone, the row stays) and the limit set by hand (NULL: by the level)
CREATE TABLE IF NOT EXISTS b2b_money (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, kind TEXT NOT NULL, amount REAL NOT NULL,
    order_id INTEGER, day TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, author TEXT NOT NULL,
    undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS b2b_money_login ON b2b_money (login);
CREATE INDEX IF NOT EXISTS b2b_money_order ON b2b_money (order_id);
CREATE TABLE IF NOT EXISTS b2b_credit (login TEXT PRIMARY KEY, limit_manual INTEGER, updated_at TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT '');
-- «Передаёт» (b2b_referral.py, the owner 2026-12-08): a B2B partner's handoff of a client (status new / order / nothing; the order bound),
-- the level of a month set by hand, the payouts of the bonuses (undone_at: undone, the row stays)
CREATE TABLE IF NOT EXISTS b2b_referral (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '', need TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', order_id INTEGER,
    closed_at TEXT NOT NULL DEFAULT '', closed_by TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS b2b_referral_login ON b2b_referral (login, status);
CREATE UNIQUE INDEX IF NOT EXISTS b2b_referral_order ON b2b_referral (order_id) WHERE order_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS b2b_referral_level (login TEXT NOT NULL, month TEXT NOT NULL, tier TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY (login, month));
CREATE TABLE IF NOT EXISTS b2b_referral_paid (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, month TEXT NOT NULL, amount REAL NOT NULL,
    day TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, author TEXT NOT NULL, undone_at TEXT NOT NULL DEFAULT '',
    undone_by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS photo (
    id INTEGER PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, ext TEXT NOT NULL, width INTEGER, height INTEGER, bytes INTEGER,
    source TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS photo_set (
    key TEXT PRIMARY KEY, brand_key TEXT, model_key TEXT, season TEXT, studded INTEGER, size_class TEXT, ref_url TEXT,
    size_hint TEXT, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', rank INTEGER NOT NULL DEFAULT 0,
    brand_name TEXT NOT NULL DEFAULT '', model_name TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS set_frame (
    id INTEGER PRIMARY KEY, set_key TEXT NOT NULL, kind TEXT NOT NULL, photo_id INTEGER NOT NULL, status TEXT NOT NULL,
    created TEXT NOT NULL, decided TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS set_frame_approved ON set_frame (set_key, kind) WHERE status = 'approved';
CREATE TABLE IF NOT EXISTS set_alias (alias_key TEXT PRIMARY KEY, set_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS image_job (
    id INTEGER PRIMARY KEY, set_key TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS account_photo (
    account_id INTEGER NOT NULL, source_photo_id INTEGER NOT NULL, kind TEXT NOT NULL, variant TEXT NOT NULL DEFAULT '',
    photo_id INTEGER NOT NULL, PRIMARY KEY (account_id, source_photo_id, kind, variant)
);
CREATE TABLE IF NOT EXISTS order_alert_start (id INTEGER PRIMARY KEY CHECK (id = 1), last_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS point (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, avito_address_id TEXT NOT NULL DEFAULT '',
    manager_name TEXT NOT NULL DEFAULT '', manager_phone TEXT NOT NULL DEFAULT '', channel TEXT NOT NULL DEFAULT '',
    webmim_address_id TEXT NOT NULL DEFAULT '', default_time TEXT NOT NULL DEFAULT '', bind_code TEXT NOT NULL DEFAULT '',
    vk_peer_id TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '', hours TEXT NOT NULL DEFAULT '', map_url TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS order_field_value (
    order_id INTEGER NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (order_id, field)
);
CREATE TABLE IF NOT EXISTS order_template (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, audience TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_rule (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stage_id INTEGER NOT NULL, trigger TEXT NOT NULL, hours INTEGER NOT NULL DEFAULT 0,
    action TEXT NOT NULL, template_id INTEGER, arg TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'ask',
    point_id INTEGER, position INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS order_rule_stage ON order_rule (stage_id, trigger);
CREATE TABLE IF NOT EXISTS order_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, rule_id INTEGER NOT NULL, entered_at TEXT NOT NULL,
    kind TEXT NOT NULL, arg TEXT NOT NULL DEFAULT '', stage_id INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, done_at TEXT, UNIQUE (order_id, rule_id, entered_at)
);
CREATE INDEX IF NOT EXISTS order_task_order ON order_task (order_id, status);
CREATE TABLE IF NOT EXISTS vk_point_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, peer_id TEXT NOT NULL, message_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, client_name TEXT NOT NULL DEFAULT '', client_phone TEXT NOT NULL DEFAULT '',
    sent_at TEXT NOT NULL, edited_at TEXT, template TEXT, vals TEXT, wrap TEXT
);
CREATE INDEX IF NOT EXISTS vk_point_message_order ON vk_point_message (order_id);
CREATE TABLE IF NOT EXISTS order_want (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, brand TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0, profile INTEGER NOT NULL DEFAULT 0, radius INTEGER NOT NULL DEFAULT 0,
    season TEXT NOT NULL DEFAULT '', studded TEXT NOT NULL DEFAULT '', qty INTEGER NOT NULL DEFAULT 1, code TEXT NOT NULL DEFAULT '',
    any_brand INTEGER NOT NULL DEFAULT 0, any_size INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS order_want_order ON order_want (order_id);
CREATE TABLE IF NOT EXISTS order_command (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stage_id INTEGER NOT NULL, word TEXT NOT NULL, to_stage_id INTEGER NOT NULL,
    UNIQUE (stage_id, word)
);
CREATE TABLE IF NOT EXISTS order_command_log (
    message_id TEXT PRIMARY KEY, at TEXT NOT NULL, sender TEXT NOT NULL, word TEXT NOT NULL, order_id INTEGER, outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS manager_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL UNIQUE, at TEXT NOT NULL, point_id INTEGER, sender TEXT NOT NULL,
    text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', answer TEXT NOT NULL DEFAULT '', answered_at TEXT
);
CREATE TABLE IF NOT EXISTS bot_answer (
    id INTEGER PRIMARY KEY AUTOINCREMENT, keywords TEXT NOT NULL, answer TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chat_send_log (
    token TEXT PRIMARY KEY, chat_row INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL, status TEXT NOT NULL, message_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS imported_ad (
    account_id INTEGER NOT NULL, position INTEGER NOT NULL, ad_id TEXT NOT NULL, raw TEXT NOT NULL, imported_at TEXT NOT NULL,
    PRIMARY KEY (account_id, ad_id)
);
CREATE TABLE IF NOT EXISTS avito_chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, chat_id TEXT NOT NULL, item_id TEXT NOT NULL DEFAULT '',
    item_title TEXT NOT NULL DEFAULT '', item_url TEXT NOT NULL DEFAULT '', price_string TEXT NOT NULL DEFAULT '',
    peer_id TEXT NOT NULL DEFAULT '', peer_name TEXT NOT NULL DEFAULT '', last_text TEXT NOT NULL DEFAULT '', last_at TEXT NOT NULL DEFAULT '',
    last_dir TEXT NOT NULL DEFAULT '', unread INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', status_at TEXT NOT NULL DEFAULT '',
    order_id INTEGER, unlinked INTEGER NOT NULL DEFAULT 0, history_ok INTEGER NOT NULL DEFAULT 1, updated_ts INTEGER NOT NULL DEFAULT 0,
    created_ts INTEGER NOT NULL DEFAULT 0, synced_at TEXT NOT NULL DEFAULT '', history_tried_at TEXT NOT NULL DEFAULT '', UNIQUE (account_id, chat_id)
);
CREATE INDEX IF NOT EXISTS avito_chat_last ON avito_chat (last_at);
CREATE INDEX IF NOT EXISTS avito_chat_order ON avito_chat (order_id);
CREATE TABLE IF NOT EXISTS avito_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_row INTEGER NOT NULL, message_id TEXT NOT NULL, at TEXT NOT NULL, ts INTEGER NOT NULL,
    direction TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'text', text TEXT NOT NULL DEFAULT '', is_read INTEGER NOT NULL DEFAULT 0,
    UNIQUE (chat_row, message_id)
);
CREATE TABLE IF NOT EXISTS avito_webhook (
    account_id INTEGER PRIMARY KEY, secret_hash TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT '',
    subscribed_at TEXT NOT NULL DEFAULT '', last_event_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS avito_webhook_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, message_id TEXT NOT NULL, chat_id TEXT NOT NULL, at TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT '', UNIQUE (account_id, message_id)
);
CREATE TABLE IF NOT EXISTS vk_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, at TEXT NOT NULL, type TEXT NOT NULL,
    group_id TEXT NOT NULL, payload TEXT NOT NULL
);
-- a message of VK the bot took, once whichever way it came (vk_callback.claim): Callback or the backstop of vk_catchup
CREATE TABLE IF NOT EXISTS vk_message (
    message_id TEXT PRIMARY KEY, peer TEXT NOT NULL, at TEXT NOT NULL, source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS share_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    expires_at TEXT NOT NULL, revoked_at TEXT, show_price INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '',
    views INTEGER NOT NULL DEFAULT 0, last_view_at TEXT
);
CREATE TABLE IF NOT EXISTS deleted_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, record_id INTEGER NOT NULL, account_id INTEGER, chat_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL, data TEXT NOT NULL, deleted_at TEXT NOT NULL, deleted_by TEXT NOT NULL, restored_at TEXT, restored_by TEXT
);
CREATE INDEX IF NOT EXISTS deleted_record_chat ON deleted_record (kind, account_id, chat_id);
CREATE TABLE IF NOT EXISTS share_item (
    link_id INTEGER NOT NULL, pos INTEGER NOT NULL, data TEXT NOT NULL, photo TEXT, PRIMARY KEY (link_id, pos)
);
-- the inquiry of a client (inquiry.py): new → in work → ordered / refused; round_at starts the three days of the auto-refusal
CREATE TABLE IF NOT EXISTS client_inquiry (
    client_id INTEGER PRIMARY KEY, status TEXT NOT NULL, new_at TEXT NOT NULL DEFAULT '', round_at TEXT NOT NULL DEFAULT '',
    last_in_at TEXT NOT NULL DEFAULT '', worked_at TEXT NOT NULL DEFAULT '', ordered_at TEXT NOT NULL DEFAULT '', refused_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '', active_at TEXT NOT NULL DEFAULT '', looked_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS client_inquiry_status ON client_inquiry (status);
-- «Задачи» (tasks.py; «Перезвонить» of inquiry.py before 2026-10-31): a task to do by due_at by the assignee (a login), of an order, a chat,
-- a client or of none; `kind` callback|order|oth|other and `title` («что сделать») since 2026-10-31 (the table keeps its name)
CREATE TABLE IF NOT EXISTS callback_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER, order_id INTEGER, chat_row INTEGER, due_at TEXT NOT NULL,
    assignee TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    done_at TEXT, done_by TEXT NOT NULL DEFAULT '', cancelled_at TEXT
);
CREATE INDEX IF NOT EXISTS callback_task_open ON callback_task (done_at, cancelled_at, due_at);
-- «Заказы WebMIM» of an order (order_webmim.py, the owner 2026-11-07). order_item_mim: the numbers a person typed for one position «с ОТХ»
-- (the order's own number no longer stands for it). order_mim_base: the pieces of the supplier's positions when the order had its own number
-- (item_id 0: the mark of the snapshot, `number`: the own number it was taken for); order_mim_extra: the numbers of the pieces added past it
-- (the second order of WebMIM). New tables only: nothing of before is changed.
CREATE TABLE IF NOT EXISTS order_item_mim (
    item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, webmim_number TEXT NOT NULL DEFAULT '', transfer_number TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, author TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS order_item_mim_order ON order_item_mim (order_id);
CREATE TABLE IF NOT EXISTS order_mim_base (
    order_id INTEGER NOT NULL, item_id INTEGER NOT NULL, qty INTEGER NOT NULL, at TEXT NOT NULL, number TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (order_id, item_id)
);
CREATE TABLE IF NOT EXISTS order_mim_extra (
    order_id INTEGER NOT NULL, item_id INTEGER NOT NULL, webmim_number TEXT NOT NULL DEFAULT '', transfer_number TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY (order_id, item_id)
);
-- «Автосообщение клиенту» (order_autosend.py, the owner 2026-11-05/06): a message the manager set to go by itself at due_at (Moscow,
-- YYYY-MM-DDTHH:MM) into the order's Avito chat. kind ask|deal; status pending|sending|waiting|sent|cancelled|failed; reason: why it was
-- cancelled or did not go; task_id: the «Задачи» row of the responsible when it did not go. Only added to the base, never changes other tables
CREATE TABLE IF NOT EXISTS order_autosend (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, kind TEXT NOT NULL, due_at TEXT NOT NULL, text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL, updated_by TEXT NOT NULL DEFAULT '', done_at TEXT NOT NULL DEFAULT '', task_id INTEGER
);
CREATE INDEX IF NOT EXISTS order_autosend_open ON order_autosend (status, due_at);
CREATE INDEX IF NOT EXISTS order_autosend_order ON order_autosend (order_id);
-- «Не дошло клиенту» (unsent.py, the owner 2026-10-31): a message to the client that did not go, with its text (chat_send_log drops it on
-- «failed») and why, one per send token; closed by «Отправил вручную». Goes and comes back with the order (trash), moves with a merge
CREATE TABLE IF NOT EXISTS order_unsent (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, token TEXT NOT NULL UNIQUE, at TEXT NOT NULL, why TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'chat', closed_at TEXT, closed_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_unsent_order ON order_unsent (order_id, closed_at);
-- the number in stock sent to Avito per ad (avito_stock.py): the last value and how it went; `before_*` is what Avito showed before our first send
CREATE TABLE IF NOT EXISTS avito_stock (
    account_id INTEGER NOT NULL, avito_id INTEGER NOT NULL, ad_id TEXT NOT NULL DEFAULT '', code TEXT NOT NULL DEFAULT '',
    quantity INTEGER, status TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '',
    before_quantity INTEGER, before_at TEXT, PRIMARY KEY (account_id, avito_id)
);
-- the prices sent to Avito through the item API right after «Применить» (price_push.py): one row per ad, the last price queued and how it went
CREATE TABLE IF NOT EXISTS avito_price (
    account_id INTEGER NOT NULL, avito_id INTEGER NOT NULL, ad_id TEXT NOT NULL DEFAULT '', price INTEGER NOT NULL, old_price INTEGER,
    status TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', queued_at TEXT NOT NULL, at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (account_id, avito_id)
);
-- the prices of the competitors on Avito (market.py, the plan price-parser): a snapshot per position and run, the listings it was made of
-- (no phones, no names of private sellers); the listings live 60 days, the snapshots a year. Nothing of the feed reads them.
CREATE TABLE IF NOT EXISTS market_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goods_id TEXT NOT NULL, run_at TEXT NOT NULL, slot TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 0, min REAL, q1 REAL, median REAL, q3 REAL, max REAL, confidence REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS market_snapshot_goods ON market_snapshot (goods_id, id);
CREATE INDEX IF NOT EXISTS market_snapshot_run ON market_snapshot (run_at);
CREATE TABLE IF NOT EXISTS market_listing (
    id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_id INTEGER NOT NULL, goods_id TEXT NOT NULL, run_at TEXT NOT NULL,
    avito_id INTEGER NOT NULL, price REAL NOT NULL, lot INTEGER NOT NULL DEFAULT 1, per_unit REAL NOT NULL, title TEXT NOT NULL DEFAULT '',
    seller TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', listed_at TEXT NOT NULL DEFAULT '', year INTEGER, in_stock INTEGER,
    weight REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS market_listing_snapshot ON market_listing (snapshot_id);
CREATE INDEX IF NOT EXISTS market_listing_run ON market_listing (run_at);
-- the notifications of a point (point_notify, the owner 2026-11-25): on unless a row says off; who switched them and why
CREATE TABLE IF NOT EXISTS point_notify (
    point_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, at TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '',
    who TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT ''
);
-- the asks «Разрешите уведомления» shown to a person of a point: per login and calendar day (at most point_notify.ASKS_A_DAY)
CREATE TABLE IF NOT EXISTS point_notify_ask (
    login TEXT NOT NULL, day TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0, last_at TEXT NOT NULL DEFAULT '', PRIMARY KEY (login, day)
);
-- what the points and the office did with the notifications and «Оповещение» (point_notify.record): the history the office reads
CREATE TABLE IF NOT EXISTS point_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, point_id INTEGER NOT NULL, kind TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
    who TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', task_id INTEGER
);
CREATE INDEX IF NOT EXISTS point_event_point ON point_event (point_id, at);
CREATE INDEX IF NOT EXISTS point_event_at ON point_event (at);
-- a task of the office read by the point on «Оповещение» (the owner 2026-11-25): once per task
CREATE TABLE IF NOT EXISTS point_task_read (
    task_id INTEGER PRIMARY KEY, point_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL DEFAULT ''
);
-- «Аналитика → Финансы» (finance.py, the owner 2026-11-30): the expenses typed by hand and the money got on a card; deleted softly
CREATE TABLE IF NOT EXISTS finance_expense (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, article TEXT NOT NULL, amount REAL NOT NULL, comment TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT NOT NULL DEFAULT '',
    deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS finance_expense_day ON finance_expense (day);
CREATE TABLE IF NOT EXISTS finance_card_receipt (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, receiver TEXT NOT NULL, amount REAL NOT NULL, order_id INTEGER,
    comment TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS finance_card_receipt_day ON finance_card_receipt (day);
CREATE INDEX IF NOT EXISTS finance_card_receipt_order ON finance_card_receipt (order_id);
-- «Предоплата» of the card (order_prepay.py, the owner 2026-12-12): how it was got (card / cash / balance), the receiver of a transfer, our
-- row of «Получено на карту» or our payment from the B2B balance; full 1 — the whole order, 0 — «Частичная оплата» (2026-12-14); km_auto —
-- of «Списать КМ при выдаче», removed 2026-12-14: kept, never read nor written
CREATE TABLE IF NOT EXISTS order_prepay (
    order_id INTEGER PRIMARY KEY, way TEXT NOT NULL DEFAULT '', receiver TEXT NOT NULL DEFAULT '', receipt_id INTEGER, b2b_entry INTEGER,
    full INTEGER NOT NULL DEFAULT 0, km_auto INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT ''
);
-- «Получатели денег» (finance_recipients.py, the owner 2026-12-12): the owner's changes of the list «Кто получил» — a name of its own, hidden,
-- merged into another receiver, the wallet kept here («Общая касса» / «Наличные у точек»; a participant's — his logins), an own receiver
CREATE TABLE IF NOT EXISTS money_recipient (
    key TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', wallet TEXT NOT NULL DEFAULT '', hidden INTEGER NOT NULL DEFAULT 0,
    merged_into TEXT NOT NULL DEFAULT '', custom INTEGER NOT NULL DEFAULT 0, keep_apart INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT ''
);
-- «Сдал в кассу» (money_cash.py, the owner 2026-12-15): a person or a point handed over in cash what it took on its card; cancelled softly
CREATE TABLE IF NOT EXISTS money_handover (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, receiver TEXT NOT NULL, amount REAL NOT NULL, comment TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS money_handover_day ON money_handover (day);
-- «Вернули клиенту» (money_refund.py, the owner 2026-12-16): the client's money taken on a card for an order cancelled, deleted, returned to
-- the supplier (or more than sold) given back; `receiver` — who took it on the card (a key of «Получено на карту»), `from_kassa` 1 —
-- given back from Касса (his debt stays), 0 — by him (his debt to Касса lessens); cancelled softly; `way` '' — a transfer on a card, «cash» — a
-- prepayment left in cash at the point (the point gives it back from that cash, 2026-12-16; receiver — the point)
CREATE TABLE IF NOT EXISTS money_refund (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, order_id INTEGER NOT NULL, receiver TEXT NOT NULL, from_kassa INTEGER NOT NULL DEFAULT 0,
    amount REAL NOT NULL, comment TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT '', prepay_was TEXT NOT NULL DEFAULT '',
    way TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS money_refund_order ON money_refund (order_id);
-- What a «Сдал в кассу» of a point paid of the client's cash prepayment it kept for an order not in work (money_cash._store_cash_split,
-- the owner 2026-12-17 «деньги у точки — это уже касса»): written once with the hand-over, so the order back in work or sold later never
-- makes «Касса должна точке» nor counts that cash in Касса a second time; `order_id` — as the transfers count (merged: the order it lives in)
CREATE TABLE IF NOT EXISTS money_handover_cash (
    handover_id INTEGER NOT NULL, order_id INTEGER NOT NULL, receiver TEXT NOT NULL, amount REAL NOT NULL,
    PRIMARY KEY (handover_id, order_id, receiver)
);
CREATE TABLE IF NOT EXISTS finance_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, author TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, row_id INTEGER NOT NULL,
    action TEXT NOT NULL, text TEXT NOT NULL DEFAULT ''
);
-- «Финансы → Расчёт по файлу» (finance_file.py, the owner 2026-11-30): a saved count of the rows of an export of the table (no phone);
-- the file itself is never kept; deleted softly
CREATE TABLE IF NOT EXISTS finance_file_calc (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, start_day TEXT NOT NULL DEFAULT '', end_day TEXT NOT NULL DEFAULT '',
    rows_json TEXT NOT NULL, extra_json TEXT NOT NULL DEFAULT '{}', result_json TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
-- «Финансы → Раздел прибыли» (finance_split.py, the owner 2026-11-30): new tables only, nothing of before is changed.
-- «Выдано на расходы»: the money a participant gave another one for the expenses (giver, holder: ids of the participants of the settings)
CREATE TABLE IF NOT EXISTS finance_advance (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, giver INTEGER NOT NULL, holder INTEGER NOT NULL, amount REAL NOT NULL,
    comment TEXT NOT NULL DEFAULT '', batch_id INTEGER, author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS finance_advance_day ON finance_advance (day);
-- a period checked by the owner, imported from his file: its rows, «на руках» by participant (JSON), the report «было → станет»
CREATE TABLE IF NOT EXISTS finance_import (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, start_day TEXT NOT NULL, end_day TEXT NOT NULL, verified TEXT NOT NULL,
    hand_json TEXT NOT NULL DEFAULT '{}', report_json TEXT NOT NULL DEFAULT '{}', author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS finance_verified_row (
    id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER NOT NULL, line INTEGER NOT NULL, day TEXT NOT NULL, account TEXT NOT NULL,
    brand TEXT NOT NULL DEFAULT '', size TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', qty INTEGER NOT NULL DEFAULT 0,
    sum_mim REAL NOT NULL DEFAULT 0, sum_sale REAL NOT NULL DEFAULT 0, profit REAL NOT NULL DEFAULT 0, point TEXT NOT NULL DEFAULT '',
    code TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '', sold_qty INTEGER NOT NULL DEFAULT 0, pay_qty INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS finance_verified_row_batch ON finance_verified_row (batch_id, day);
-- a row of an import tied by the owner to an order of the panel (import_link, the owner 2026-12-24); order_id NULL: «нет в панели»;
-- a choice is never deleted: undone_at marks the one replaced or cancelled
CREATE TABLE IF NOT EXISTS finance_import_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT, row_id INTEGER NOT NULL, order_id INTEGER, at TEXT NOT NULL, by TEXT NOT NULL DEFAULT '',
    undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS finance_import_link_row ON finance_import_link (row_id, undone_at);
-- a closed period: the count as it was (result_json) and the settings it used; never changed, never deleted
CREATE TABLE IF NOT EXISTS finance_period (
    id INTEGER PRIMARY KEY AUTOINCREMENT, start_day TEXT NOT NULL, end_day TEXT NOT NULL, result_json TEXT NOT NULL,
    closed_at TEXT NOT NULL, closed_by TEXT NOT NULL DEFAULT ''
);
-- a correction of a closed period, written into a later one (± to the net profit of an account)
CREATE TABLE IF NOT EXISTS finance_split_adjust (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, account TEXT NOT NULL, amount REAL NOT NULL, reason TEXT NOT NULL,
    period_id INTEGER, author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, deleted_at TEXT NOT NULL DEFAULT '',
    deleted_by TEXT NOT NULL DEFAULT ''
);
-- «Раздел прибыли» гибко (the owner 2026-12-03, finance_split.py): the participants, the channels of sales and the versions of the shares of
-- a channel by «Действует с» (valid_from '' = since always). Moved 1:1 from app_state «finance_split_settings» once (move_settings); the
-- old value stays there untouched (the way back). A participant is never deleted once named anywhere: «выключен» (active 0) instead; a
-- channel is never deleted: «скрыт»; a version is deleted only outside a closed period (deleted_at).
CREATE TABLE IF NOT EXISTS split_member (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, logins TEXT NOT NULL DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS split_channel (
    id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'avito', aliases TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT '', hidden INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS split_share (
    id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER NOT NULL, valid_from TEXT NOT NULL DEFAULT '', shares TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT '', deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
-- «Финансы → Журнал операций и ДДС» (finance_ledger.py, the owner 2026-11-30): new tables only. A «приход» or a «перевод» between the
-- wallets (an expense stays in finance_expense, the money on a card in finance_card_receipt, «выдано на расходы» in finance_advance)
CREATE TABLE IF NOT EXISTS finance_op (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, kind TEXT NOT NULL, amount REAL NOT NULL, article TEXT NOT NULL,
    account TEXT NOT NULL DEFAULT '', wallet_from TEXT NOT NULL DEFAULT '', wallet_to TEXT NOT NULL DEFAULT '', order_id INTEGER,
    comment TEXT NOT NULL DEFAULT '', file_id INTEGER, author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS finance_op_day ON finance_op (day);
-- the balance of a wallet typed by hand: what it held at the start of the day (deleted softly)
CREATE TABLE IF NOT EXISTS finance_wallet_open (
    id INTEGER PRIMARY KEY AUTOINCREMENT, wallet TEXT NOT NULL, day TEXT NOT NULL, amount REAL NOT NULL, comment TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
-- a receipt of an operation (a picture or a PDF up to 5 MB), the file itself in `data` (as oth_return_act)
CREATE TABLE IF NOT EXISTS finance_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, data BLOB NOT NULL,
    uploaded_at TEXT NOT NULL, uploaded_by TEXT NOT NULL DEFAULT ''
);
-- the wallet one payment to a point («Рассчитан» of «Пункты выдачи», point_paid by point and paid_at) was paid from, when not the default
CREATE TABLE IF NOT EXISTS finance_point_paid_wallet (
    pay_key TEXT PRIMARY KEY, wallet TEXT NOT NULL, author TEXT NOT NULL DEFAULT '', at TEXT NOT NULL
);
-- «Финансы → ДДС»: the money of the clients and the purchase, counted by the panel from the sales of the orders (finance_dds.py, the owner
-- 2026-12-01). One row a key («o:<order>:cash|prepay|buy»); recounted on every look while its day is in an open period, never in a closed one
CREATE TABLE IF NOT EXISTS finance_auto (
    key TEXT PRIMARY KEY, day TEXT NOT NULL, kind TEXT NOT NULL, amount REAL NOT NULL, article TEXT NOT NULL, wallet_from TEXT NOT NULL DEFAULT '',
    wallet_to TEXT NOT NULL DEFAULT '', order_id INTEGER, comment TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS finance_auto_day ON finance_auto (day);
-- «Финансы → Отчёт за период» (period_report.py, the owner 2026-12-01): new tables only. A report of a week / a month / a chosen period:
-- a draft (made by the hourly tick) or closed (data_json: the report as it was closed; period_id: the one finance_period it closed, NULL when
-- none or several: data_json «covered» lists them); never deleted
CREATE TABLE IF NOT EXISTS period_report (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, start_day TEXT NOT NULL, end_day TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
    data_json TEXT NOT NULL DEFAULT '{}', made_at TEXT NOT NULL, made_by TEXT NOT NULL DEFAULT '', period_id INTEGER,
    closed_at TEXT NOT NULL DEFAULT '', closed_by TEXT NOT NULL DEFAULT '', UNIQUE (kind, start_day, end_day)
);
-- an item of «Требует решения» marked «Решено» (key: what it is about, the same in a week and its month)
CREATE TABLE IF NOT EXISTS period_issue_done (
    key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', done_by TEXT NOT NULL, done_at TEXT NOT NULL
);
-- «Выплачено» of «Кто кому сколько»: the transfer of the journal (finance_op) paying a line of a closed period; cancelled softly
CREATE TABLE IF NOT EXISTS period_settle (
    id INTEGER PRIMARY KEY AUTOINCREMENT, period_id INTEGER NOT NULL, op_id INTEGER NOT NULL, payer INTEGER, receiver INTEGER,
    amount REAL NOT NULL, day TEXT NOT NULL, author TEXT NOT NULL DEFAULT '', at TEXT NOT NULL,
    undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS period_settle_period ON period_settle (period_id);
-- a send of the cards of a report to a Telegram chat of the settings (the owner 2026-12-01): who, when, how many pictures went, the error
CREATE TABLE IF NOT EXISTS period_send (
    id INTEGER PRIMARY KEY AUTOINCREMENT, report_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
    recipient TEXT NOT NULL DEFAULT '', sent INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
);
-- «Отзывы» (avito_reviews.py, the owner 2026-12-01): new tables only. The switches of an Avito account (all off until the owner or the
-- partner turns them on): load the reviews, answer them, ask for a review after «Выполнено» (ask_since: the moment it was turned on)
CREATE TABLE IF NOT EXISTS review_account (
    account_id INTEGER PRIMARY KEY, load_on INTEGER NOT NULL DEFAULT 0, answer_on INTEGER NOT NULL DEFAULT 0, ask_on INTEGER NOT NULL DEFAULT 0,
    ask_since TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT ''
);
-- the rating of an account as Avito gave it last (error: why the last load failed, the old numbers stay)
CREATE TABLE IF NOT EXISTS review_rating (
    account_id INTEGER PRIMARY KEY, score REAL, reviews_count INTEGER NOT NULL DEFAULT 0, scored_count INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL DEFAULT '', tried_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT ''
);
-- a published review of an account (review_id: Avito's); order_id + link_kind: «manual» (a person tied it), «possible» (the same ad and the
-- same name as the chat of that order: a guess, shown as «возможно»)
CREATE TABLE IF NOT EXISTS avito_review (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, review_id INTEGER NOT NULL, score INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT '', sender_name TEXT NOT NULL DEFAULT '', item_id TEXT NOT NULL DEFAULT '',
    item_title TEXT NOT NULL DEFAULT '', stage TEXT NOT NULL DEFAULT '', can_answer INTEGER NOT NULL DEFAULT 0, answer_id INTEGER,
    answer_text TEXT NOT NULL DEFAULT '', answer_status TEXT NOT NULL DEFAULT '', answer_at TEXT NOT NULL DEFAULT '',
    answer_can_remove INTEGER NOT NULL DEFAULT 0, order_id INTEGER, link_kind TEXT NOT NULL DEFAULT '', link_by TEXT NOT NULL DEFAULT '',
    link_at TEXT NOT NULL DEFAULT '', fetched_at TEXT NOT NULL DEFAULT '', UNIQUE (account_id, review_id)
);
CREATE INDEX IF NOT EXISTS avito_review_order ON avito_review (order_id);
-- «Шаблоны ответов» on reviews: plain texts, kept by the owner and the partner (deleted softly)
CREATE TABLE IF NOT EXISTS review_template (
    id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL, created_at TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
    deleted INTEGER NOT NULL DEFAULT 0
);
-- «Попросить отзыв» (review_ask.py): one row per order once it is settled (sent, a task, skipped, unknown); a chain is asked once
CREATE TABLE IF NOT EXISTS review_ask (
    order_id INTEGER PRIMARY KEY, chain INTEGER, chat_row INTEGER, account_id INTEGER, status TEXT NOT NULL, why TEXT NOT NULL DEFAULT '',
    token TEXT NOT NULL DEFAULT '', at TEXT NOT NULL
);
-- «Отзывы» (2026-12-03): «Не тот» — the order a person said a review is not of; the guess never ties that review to that order again.
-- source: 'avito' (avito_review.id) or 'yandex' (yandex_review.id)
CREATE TABLE IF NOT EXISTS review_link_reject (
    source TEXT NOT NULL, review INTEGER NOT NULL, order_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, review, order_id)
);
-- «Отзывы → Яндекс Карты» (yandex_reviews.py, 2026-12-03): Yandex has no API for them, a person types them in. day: YYYY-MM-DD;
-- link_kind as avito_review ('possible' | 'manual' = confirmed | 'rejected' | ''); answered: «ответили в Яндексе» (only a mark, nothing sent)
CREATE TABLE IF NOT EXISTS yandex_review (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER, author TEXT NOT NULL DEFAULT '', score INTEGER NOT NULL DEFAULT 5,
    day TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', answered INTEGER NOT NULL DEFAULT 0,
    answer_text TEXT NOT NULL DEFAULT '', order_id INTEGER, link_kind TEXT NOT NULL DEFAULT '', link_by TEXT NOT NULL DEFAULT '',
    link_at TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '', deleted INTEGER NOT NULL DEFAULT 0
);
-- «Организация → Сообщения» (team_chat.py, ТЗ №82, the owner 2026-12-04): the inner chats of the team, new tables only (never the chats of
-- Avito). kind direct|group|point; point_id: the point of «Администраторы ↔ точка N»; admins_only: a channel (only the administrators write).
-- team_member: listed=1 a member of a direct chat or a group (removed_at: out of it); listed=0 only the mute of a person in a point's chat
-- (its members are counted). muted_until: '' | 'forever' | the moment it ends. Откат: the code back; the tables stay unread (DROP by hand).
CREATE TABLE IF NOT EXISTS team_chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', point_id INTEGER,
    admins_only INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '', last_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS team_member (
    chat_id INTEGER NOT NULL, login TEXT NOT NULL, listed INTEGER NOT NULL DEFAULT 1, added_at TEXT NOT NULL DEFAULT '',
    added_by TEXT NOT NULL DEFAULT '', removed_at TEXT NOT NULL DEFAULT '', removed_by TEXT NOT NULL DEFAULT '',
    muted_until TEXT NOT NULL DEFAULT '', muted_by TEXT NOT NULL DEFAULT '', PRIMARY KEY (chat_id, login)
);
CREATE INDEX IF NOT EXISTS team_member_login ON team_member (login);
CREATE TABLE IF NOT EXISTS team_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', file_id INTEGER,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS team_message_chat ON team_message (chat_id, id);
CREATE TABLE IF NOT EXISTS team_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, data BLOB NOT NULL,
    uploaded_at TEXT NOT NULL, uploaded_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS team_read (
    chat_id INTEGER NOT NULL, login TEXT NOT NULL, last_id INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, login)
);
CREATE TABLE IF NOT EXISTS team_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL DEFAULT '', action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT ''
);
-- «Команда → Новости для панелей» (panel_news.py, the owner 2026-12-27): new tables only. panel_news_to: whom — kind all|points|b2b|drivers|
-- company (company_id)|login (login); panel_news_mark: who saw it and who closed it, by the login; round: «Показать снова всем» adds one.
-- Откат: the code back; the tables stay unread.
CREATE TABLE IF NOT EXISTS panel_news (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
    date_from TEXT NOT NULL, date_to TEXT NOT NULL, round INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '', stopped_at TEXT NOT NULL DEFAULT '', stopped_by TEXT NOT NULL DEFAULT '',
    deleted_at TEXT NOT NULL DEFAULT '', deleted_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS panel_news_to (
    news_id INTEGER NOT NULL, kind TEXT NOT NULL, company_id INTEGER NOT NULL DEFAULT 0, login TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (news_id, kind, company_id, login)
);
CREATE TABLE IF NOT EXISTS panel_news_mark (
    news_id INTEGER NOT NULL, login TEXT NOT NULL, seen_at TEXT NOT NULL DEFAULT '', seen_round INTEGER NOT NULL DEFAULT 0,
    closed_at TEXT NOT NULL DEFAULT '', closed_round INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (news_id, login)
);
-- «Свои поля» (custom_fields.py, step 6 of the map, the owner 2026-12-02): the fields an admin adds to the card of an order or a client.
-- kind text|number|date|bool|list; options: JSON list (a list's values); pipeline_id NULL = every funnel, stages: JSON list of stage ids
-- (empty = every stage); hidden: not shown anywhere, its values kept. A field is never deleted. custom_value: one value of one field of one
-- order or client (entity order|client); no row = empty. Nothing else reads them: the columns and the rules of the orders stay as they are.
CREATE TABLE IF NOT EXISTS custom_field (
    id INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, options TEXT NOT NULL DEFAULT '[]',
    required INTEGER NOT NULL DEFAULT 0, pipeline_id INTEGER, stages TEXT NOT NULL DEFAULT '[]', position INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS custom_value (
    entity TEXT NOT NULL, entity_id INTEGER NOT NULL, field_id INTEGER NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT '', PRIMARY KEY (entity, entity_id, field_id)
);
CREATE INDEX IF NOT EXISTS custom_value_field ON custom_value (field_id, value);
-- «Виды задач» (tasks.py, the same step): code = a built-in kind of tasks.KINDS (its name and rules stay the code's; only the colour and
-- the default term are kept here) or '' for an own kind (callback_task.type_id; such a task's kind is «other»)
CREATE TABLE IF NOT EXISTS task_type (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, color TEXT NOT NULL DEFAULT 'violet',
    default_hours INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT ''
);
-- «Бренды и наценки» with dates (brand_history.py, the owner 2026-12-04): one row per field of a brand's % («BRAND|season»,
-- pct_small/pct_large): start (the value when the journal began, valid_from ''), done, planned («Действует с» in the future), cancelled.
-- Only added and moved planned → done/cancelled; the settings stay where they were (settings_version), nothing of them is changed here.
-- «История цены» (own_price_log.py, the owner 2026-12-10): the changes of the own prices read from settings_version (a new table only;
-- the settings are not touched). was/now: JSON {"price": n} | {"pct": x} or NULL (none).
CREATE TABLE IF NOT EXISTS own_price_hist (
    id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, goods_id TEXT NOT NULL, account_id INTEGER NOT NULL, at TEXT NOT NULL,
    author TEXT NOT NULL, note TEXT NOT NULL, version_id INTEGER NOT NULL, was TEXT, now TEXT
);
CREATE INDEX IF NOT EXISTS own_price_hist_goods ON own_price_hist (goods_id, id);
CREATE INDEX IF NOT EXISTS own_price_hist_key ON own_price_hist (key, id);
-- «Распродажа поставщика» (supplier_sale.py, the owner 2026-12-10): from valid_from to ended_day (the stock ended; '' — holds) the purchase
-- of goods_id is sale_price. own_price_end (own_price_end.py): an own price that ends by itself «до даты» / «пока есть остаток поставщика»,
-- `value` — the own price it belongs to (JSON). New tables only.
CREATE TABLE IF NOT EXISTS supplier_sale (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goods_id TEXT NOT NULL, code TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
    list_name TEXT NOT NULL DEFAULT '', discount_pct REAL, base_price REAL, sale_price REAL NOT NULL, mode TEXT NOT NULL,
    own_price TEXT NOT NULL DEFAULT '{}', valid_from TEXT NOT NULL, created TEXT NOT NULL, author TEXT NOT NULL, batch TEXT NOT NULL DEFAULT '',
    ended_day TEXT NOT NULL DEFAULT '', ended_why TEXT NOT NULL DEFAULT '', cancelled_at TEXT NOT NULL DEFAULT '',
    cancelled_by TEXT NOT NULL DEFAULT '', until_day TEXT NOT NULL DEFAULT '', until_stock INTEGER NOT NULL DEFAULT 1,
    stock_at_start INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS supplier_sale_goods ON supplier_sale (goods_id);
CREATE TABLE IF NOT EXISTS own_price_end (
    id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, goods_id TEXT NOT NULL, value TEXT NOT NULL, until_day TEXT NOT NULL DEFAULT '',
    until_stock INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, author TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
    ended_at TEXT NOT NULL DEFAULT '', ended_why TEXT NOT NULL DEFAULT '', prev TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS own_price_end_open ON own_price_end (ended_at, key);
CREATE INDEX IF NOT EXISTS own_price_end_goods ON own_price_end (goods_id);
CREATE TABLE IF NOT EXISTS brand_pricing_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, pkey TEXT NOT NULL, field TEXT NOT NULL, old_value REAL, new_value REAL,
    valid_from TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, created TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '', applied_at TEXT NOT NULL DEFAULT '', cancelled_at TEXT NOT NULL DEFAULT '',
    cancelled_by TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS brand_pricing_log_key ON brand_pricing_log (pkey, field, status);
CREATE INDEX IF NOT EXISTS brand_pricing_log_status ON brand_pricing_log (status, valid_from);
-- The site of the shop, API v1 (site_api.py, the owner 2026-12-07). site_api_idem: the reply kept by the Idempotency-Key of a POST (7 days).
-- site_callback: a request «Перезвоните мне» (one per site_id; tasks: JSON list of its callback_task ids; status new|called|no_answer|closed).
-- order_notice: «Уведомления клиенту» of an order — the site's sms/tg/max and the manager's «Позвонили клиенту» (source panel), once per
-- order+channel+at. site_order: the link of an order of the panel to the site's order (filled by stage 2). New tables only.
CREATE TABLE IF NOT EXISTS site_api_idem (key TEXT PRIMARY KEY, hash TEXT NOT NULL, status INTEGER NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS site_api_idem_at ON site_api_idem (at);
CREATE TABLE IF NOT EXISTS site_callback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, site_id TEXT NOT NULL UNIQUE, phone TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '', when_code TEXT NOT NULL DEFAULT 'asap', night INTEGER NOT NULL DEFAULT 0, page TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '', received_at TEXT NOT NULL, client_id INTEGER, tasks TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'new', status_at TEXT NOT NULL DEFAULT '', status_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS order_notice (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, channel TEXT NOT NULL, status TEXT NOT NULL, delivered INTEGER NOT NULL,
    at TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'site', author TEXT NOT NULL DEFAULT '', received_at TEXT NOT NULL,
    site_order_id TEXT NOT NULL DEFAULT '', UNIQUE (order_id, channel, at)
);
CREATE TABLE IF NOT EXISTS site_order (order_id INTEGER PRIMARY KEY, site_order_id TEXT NOT NULL UNIQUE, linked_at TEXT NOT NULL DEFAULT '');
-- site_lead: a lead of the site «Стать партнёром» (POST /leads) — its siteId → the request of «B2B → Заявки» (b2b_request kind «partner»).
CREATE TABLE IF NOT EXISTS site_lead (site_id TEXT PRIMARY KEY, request_id INTEGER NOT NULL, received_at TEXT NOT NULL);
-- The site, stage 2 (site_catalog / site_orders / site_hooks, 2026-12-07). New tables only.
-- site_catalog: a position as the site has it (data: TsTire without rev/updatedAt; inner: what an order needs, never sent), rev of its last
-- change, removed_rev > 0 — taken off the site at that rev. site_order_sync: the version, the rev and the hash of a site's order as the site
-- saw it last, the statuses for the buyer with their moments (history), the site's own fields. site_test_order: an order the site marked
-- «test» — never an order of the panel. site_outbox: the webhooks to the site (pending|sent|failed) with their tries.
CREATE TABLE IF NOT EXISTS site_catalog (
    goods_id TEXT PRIMARY KEY, hash TEXT NOT NULL, rev INTEGER NOT NULL, data TEXT NOT NULL, inner TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL, removed_rev INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS site_catalog_rev ON site_catalog (rev);
CREATE TABLE IF NOT EXISTS site_order_sync (
    order_id INTEGER PRIMARY KEY, version INTEGER NOT NULL DEFAULT 0, rev INTEGER NOT NULL DEFAULT 0, hash TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '', history TEXT NOT NULL DEFAULT '[]', site TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS site_order_sync_rev ON site_order_sync (rev);
CREATE TABLE IF NOT EXISTS site_test_order (
    id INTEGER PRIMARY KEY AUTOINCREMENT, site_order_id TEXT NOT NULL UNIQUE, data TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    rev INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS site_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, type TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', last_error TEXT NOT NULL DEFAULT '',
    done_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS site_outbox_due ON site_outbox (status, next_at);
-- «Заказы → Списание КМ» (km_queue, the owner 2026-12-07): an order taken out of the queue «К списанию» by hand, with its reason (also in
-- the order's journal); the row deleted puts it back. The queue itself is never stored: it is counted from the orders.
CREATE TABLE IF NOT EXISTS km_skip (
    order_id INTEGER PRIMARY KEY, reason TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL
);
-- «Списание КМ → Файлы» (km_files, the owner 2026-12-07, stage 2): our file «На списание» (kind ours) and the answer to a file of MIM
-- (kind answer: `source` — the file of MIM as uploaded, `data` — the answer); status draft (the columns of the file of MIM are to be chosen
-- by hand) → new («не отправлен») → sent («Отправил»). `orders`: JSON [{id, number}] of the orders that go as «Списать»; `marked`: JSON
-- [[order id, day]] of the marks «Отправил» put — the only ones «Отменить отправку» takes off. The files themselves are here, as the acts.
CREATE TABLE IF NOT EXISTS km_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    status TEXT NOT NULL, data BLOB NOT NULL DEFAULT x'', source BLOB NOT NULL DEFAULT x'', source_name TEXT NOT NULL DEFAULT '',
    file_day TEXT NOT NULL DEFAULT '', pieces INTEGER NOT NULL DEFAULT 0, write_off INTEGER NOT NULL DEFAULT 0, keep INTEGER NOT NULL DEFAULT 0,
    returned INTEGER NOT NULL DEFAULT 0, foreign_pcs INTEGER NOT NULL DEFAULT 0, orders TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '{}', sent_at TEXT NOT NULL DEFAULT '', sent_by TEXT NOT NULL DEFAULT '', mark_day TEXT NOT NULL DEFAULT '',
    marked TEXT NOT NULL DEFAULT '[]', undone_at TEXT NOT NULL DEFAULT '', undone_by TEXT NOT NULL DEFAULT ''
);
-- «Списание КМ → Расписание и отправка» (km_auto, the owner 2026-12-07, stage 3): the schedules of «Сформировать файл на списание»
-- (weekday 0 = Monday, at «ЧЧ:ММ» Moscow); km_run — a schedule run on a day (one file a slot; file_id NULL: the queue was empty);
-- km_remind — the open reminder of an event («made:<file>», «unsent:<file>», «answer:<file>», «old») with its task and the day it was told.
CREATE TABLE IF NOT EXISTS km_schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT, weekday INTEGER NOT NULL, at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, created_by TEXT NOT NULL, UNIQUE (weekday, at)
);
CREATE TABLE IF NOT EXISTS km_run (
    schedule_id INTEGER NOT NULL, day TEXT NOT NULL, at TEXT NOT NULL, file_id INTEGER, PRIMARY KEY (schedule_id, day)
);
CREATE TABLE IF NOT EXISTS km_remind (
    event TEXT PRIMARY KEY, task_id INTEGER, told_day TEXT NOT NULL
);
-- «Письма поставщику» (supplier_mail, the owner 2026-12-08): the owner's subject/text of a template (empty: the default) and its switch;
-- every letter sent by a person (or later an automatic action) with its status (sent / error), kept for «Повторить».
CREATE TABLE IF NOT EXISTS supplier_mail_template (
    key TEXT PRIMARY KEY, subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL, updated_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS supplier_mail (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, author TEXT NOT NULL, template TEXT NOT NULL, order_id INTEGER,
    km_file_id INTEGER, to_addr TEXT NOT NULL, cc_addr TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL, body TEXT NOT NULL,
    attachment TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', sent_at TEXT NOT NULL DEFAULT '',
    tries INTEGER NOT NULL DEFAULT 1, auto INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS supplier_mail_order ON supplier_mail (order_id);
-- «Работа с поставщиком → Возвраты» (supplier_returns, the owner 2026-12-24): one letter of a point names several orders (supplier_mail_link:
-- which orders a letter was about), and the drafts of these letters (made by the schedule or by a person; sent only by a person).
CREATE TABLE IF NOT EXISTS supplier_mail_link (
    mail_id INTEGER NOT NULL, order_id INTEGER NOT NULL, PRIMARY KEY (mail_id, order_id)
);
CREATE INDEX IF NOT EXISTS supplier_mail_link_order ON supplier_mail_link (order_id);
CREATE TABLE IF NOT EXISTS supplier_return_draft (
    id INTEGER PRIMARY KEY AUTOINCREMENT, point_id INTEGER NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL, orders TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'draft', mail_id INTEGER,
    done_at TEXT NOT NULL DEFAULT '', done_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS supplier_return_draft_point ON supplier_return_draft (point_id, status);
-- Several senders (Gmail boxes, the app password of each — a secret kind «mail_sender», owner = id) and the book of recipients (name, e-mail,
-- role) of «Подключения → Почта» (the owner 2026-12-09); a row is switched off, never deleted (the letters keep their addresses).
CREATE TABLE IF NOT EXISTS mail_sender (
    id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL UNIQUE, label TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, created_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_recipient (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL, role TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT NOT NULL
);
-- The bot-seller (bot.py, the owner 2026-12-04/08): a dialog of a buyer with the bot of one transport (tg — Telegram, max — Max): its chat,
-- the name the messenger gives, the phone the buyer sent, the state of the search (JSON), the unread count of the office. bot_message: the
-- journal of a dialog (dir in/out; author: '' the buyer or the bot, else the login who answered by hand; failed 1 — not delivered).
-- bot_seen: the updates already taken (a messenger repeats one it thinks lost). New tables only.
CREATE TABLE IF NOT EXISTS bot_dialog (
    id INTEGER PRIMARY KEY AUTOINCREMENT, transport TEXT NOT NULL, chat_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, unread INTEGER NOT NULL DEFAULT 0, UNIQUE (transport, chat_id)
);
CREATE TABLE IF NOT EXISTS bot_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT, dialog_id INTEGER NOT NULL, at TEXT NOT NULL, dir TEXT NOT NULL, text TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '', failed INTEGER NOT NULL DEFAULT 0, order_id INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS bot_message_dialog ON bot_message (dialog_id, id);
CREATE TABLE IF NOT EXISTS bot_seen (transport TEXT NOT NULL, update_id TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (transport, update_id));
-- bot_inbox (bot_inbox.py, 2026-12-26): an incoming update of a bot's webhook kept until answered — state new / busy (taken, taken_at)
-- / done / skipped (given up: the journal and the bell); body: the update's JSON, removed once done or skipped. New table only.
CREATE TABLE IF NOT EXISTS bot_inbox (
    transport TEXT NOT NULL, update_id TEXT NOT NULL, at TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'new',
    taken_at TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0, done_at TEXT NOT NULL DEFAULT '', PRIMARY KEY (transport, update_id)
);
CREATE INDEX IF NOT EXISTS bot_inbox_state ON bot_inbox (state, at);
-- bot_order (bot_order.py, the owner 2026-12-10): an order the buyer confirmed in the bot — token: the button «Подтвердить» pressed (one
-- order a token: a second press finds it), order_id 0 while it is being made; told: the last step the buyer was told in the bot
-- (bot_notify: 0 принят, 1 оформлен у поставщика, 2 на точке, 3 выдан), tries: the failed tries of the next step. New table only.
CREATE TABLE IF NOT EXISTS bot_order (
    token TEXT PRIMARY KEY, dialog_id INTEGER NOT NULL, order_id INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
    told INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS bot_order_dialog ON bot_order (dialog_id, created_at);
CREATE INDEX IF NOT EXISTS bot_order_order ON bot_order (order_id);
-- «Тик-Так» (tiktak.py, the owner 2026-12-08): the administrator's own automations «Когда → Если → Сделать». trigger/conds/actions: JSON;
-- enabled_at: since when it is on (what happened before is never acted on); cursor: the last message / journal record looked at;
-- ran_at: its last run. A new one is off. deleted: put aside (its journal stays). Nothing of before is changed by these tables.
CREATE TABLE IF NOT EXISTS tiktak (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, trigger TEXT NOT NULL DEFAULT '{}',
    conds TEXT NOT NULL DEFAULT '[]', actions TEXT NOT NULL DEFAULT '[]', hours_from INTEGER NOT NULL DEFAULT 10, hours_to INTEGER NOT NULL DEFAULT 20,
    per_order INTEGER NOT NULL DEFAULT 3, per_day INTEGER NOT NULL DEFAULT 100, enabled_at TEXT NOT NULL DEFAULT '',
    cursor INTEGER NOT NULL DEFAULT 0, ran_at TEXT NOT NULL DEFAULT '', preset TEXT NOT NULL DEFAULT '', deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL DEFAULT ''
);
-- one row per firing (an automation, an order, the occasion `okey`: never twice); status running / done / partial / error / skipped
CREATE TABLE IF NOT EXISTS tiktak_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, auto_id INTEGER NOT NULL, order_id INTEGER NOT NULL, okey TEXT NOT NULL, at TEXT NOT NULL,
    status TEXT NOT NULL, result TEXT NOT NULL DEFAULT '', UNIQUE (auto_id, order_id, okey)
);
CREATE INDEX IF NOT EXISTS tiktak_log_at ON tiktak_log (at);
CREATE INDEX IF NOT EXISTS tiktak_log_order ON tiktak_log (order_id, at);
-- a message to the client an automation set (order_autosend, kind «tiktak»): checked again before it goes (tiktak.send_stop); closed: the
-- order was closed already when it was set (a thank you on «Выполнено»)
CREATE TABLE IF NOT EXISTS tiktak_send (
    autosend_id INTEGER PRIMARY KEY, auto_id INTEGER NOT NULL, template_id INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0
);
-- a letter to the supplier of an automation set outside the hours of the letters (tiktak.mail_hours): it goes at their start (run_mail)
CREATE TABLE IF NOT EXISTS tiktak_mail (
    id INTEGER PRIMARY KEY AUTOINCREMENT, log_id INTEGER NOT NULL, auto_id INTEGER NOT NULL, order_id INTEGER NOT NULL, mail_key TEXT NOT NULL,
    due_at TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, done_at TEXT NOT NULL DEFAULT '',
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tiktak_mail_due ON tiktak_mail (status, due_at);
-- the value an automation «Изменилось поле» / «Оплата» last saw on an order (what a change is measured from)
CREATE TABLE IF NOT EXISTS tiktak_seen (
    auto_id INTEGER NOT NULL, order_id INTEGER NOT NULL, value TEXT NOT NULL DEFAULT '', PRIMARY KEY (auto_id, order_id)
);
-- «Доставки» (delivery.py, the owner 2026-12-17, the mockup 5): an order on a driver's day, its place in the run, the driver's marks;
-- delivery_money: the rows of «Получено на карту» the driver's «Получил деньги» made; delivery_press: a press of the driver taken once.
-- New tables only.
CREATE TABLE IF NOT EXISTS delivery (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, driver TEXT NOT NULL, order_id INTEGER NOT NULL, position INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'planned', note TEXT NOT NULL DEFAULT '', money_note TEXT NOT NULL DEFAULT '', picked_at TEXT NOT NULL DEFAULT '',
    done_at TEXT NOT NULL DEFAULT '', seen_at TEXT NOT NULL DEFAULT '', seen_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    created_by TEXT NOT NULL, removed_at TEXT NOT NULL DEFAULT '', removed_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS delivery_day ON delivery (driver, day);
CREATE INDEX IF NOT EXISTS delivery_order ON delivery (order_id);
CREATE TABLE IF NOT EXISTS delivery_money (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER NOT NULL, order_id INTEGER NOT NULL, receipt_id INTEGER NOT NULL,
    amount REAL NOT NULL, way TEXT NOT NULL, at TEXT NOT NULL, author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery_press (token TEXT PRIMARY KEY, at TEXT NOT NULL);
-- form_press: the keys of the money forms already written (form_once): the same form sent twice writes once; `mark`: the hash of what was sent; kept for 7 days.
CREATE TABLE IF NOT EXISTS form_press (token TEXT PRIMARY KEY, mark TEXT NOT NULL DEFAULT '', at TEXT NOT NULL);
"""


def _migrate_stage_roles(conn) -> None:
    """«Роль этапа» (the owner 2026-12-01): the system meaning of a stage, apart from its name — the code it had (1:1; the own stages have
    none: «обычный этап»). The code and the role are always the same (orders.add_stage, orders.create_pipeline): the rules that look at the
    code look at the role. «Воронка 1» (id 1): the funnel of every stage and order made before. An order's funnel is its stage's (trigger)."""
    _add_column(conn, "order_stage", "role", "TEXT NOT NULL DEFAULT ''")
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'order_%'")}
    wanted = ("order_stage_role_insert", "order_stage_role_update", "order_card_pipeline_insert", "order_card_pipeline_move")
    if (all(t in triggers for t in wanted)                       # nothing to do (every start after the first): no write, no lock
            and conn.execute("SELECT 1 FROM order_pipeline WHERE id = 1").fetchone()
            and not conn.execute("SELECT 1 FROM order_stage WHERE role IS NOT COALESCE(code, '') LIMIT 1").fetchone()):
        return
    conn.execute("UPDATE order_stage SET role = COALESCE(code, '') WHERE role IS NOT COALESCE(code, '')")
    conn.execute("INSERT OR IGNORE INTO order_pipeline (id, name, position, created_at) VALUES (1, 'Воронка 1', 0, '')")
    for event in ("INSERT", "UPDATE OF code"):                        # the role is the code, whoever writes the stage
        conn.execute("CREATE TRIGGER IF NOT EXISTS order_stage_role_%s AFTER %s ON order_stage WHEN NEW.role IS NOT COALESCE(NEW.code, '') "
                     "BEGIN UPDATE order_stage SET role = COALESCE(NEW.code, '') WHERE id = NEW.id; END" % (event.split()[0].lower(), event))
    for event in ("INSERT", "UPDATE OF stage_id"):
        name = "order_card_pipeline_" + ("insert" if event == "INSERT" else "move")
        conn.execute("CREATE TRIGGER IF NOT EXISTS %s AFTER %s ON order_card BEGIN UPDATE order_card SET pipeline_id = "
                     "COALESCE((SELECT pipeline_id FROM order_stage WHERE id = NEW.stage_id), NEW.pipeline_id) WHERE id = NEW.id "
                     "AND pipeline_id IS NOT COALESCE((SELECT pipeline_id FROM order_stage WHERE id = NEW.stage_id), NEW.pipeline_id); END" % (name, event))
    conn.commit()


def _add_column(conn, table: str, column: str, ddl: str) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)}
    if column in columns:
        return
    try:
        conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, ddl))
        conn.commit()
    except sqlite3.OperationalError as err:
        if "duplicate column" not in str(err):
            raise


def _rebuild_with_account(conn, table: str, columns: str) -> None:
    if "account_id" in {row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)}:
        return
    try:
        conn.executescript(
            "BEGIN IMMEDIATE; ALTER TABLE %(t)s RENAME TO %(t)s_old;" % {"t": table}
            + {"published_state": """CREATE TABLE published_state (
                account_id INTEGER NOT NULL DEFAULT 1, goods_id TEXT NOT NULL, price INTEGER NOT NULL,
                base_price REAL NOT NULL, point TEXT NOT NULL, location TEXT NOT NULL DEFAULT 'supplier',
                first_hold TEXT, snapshot TEXT NOT NULL, PRIMARY KEY (account_id, goods_id));""",
               "suppressed": """CREATE TABLE suppressed (
                account_id INTEGER NOT NULL DEFAULT 1, goods_id TEXT NOT NULL, PRIMARY KEY (account_id, goods_id));"""}[table]
            + "INSERT INTO %(t)s (account_id, %(c)s) SELECT 1, %(c)s FROM %(t)s_old; DROP TABLE %(t)s_old; COMMIT;"
            % {"t": table, "c": columns})
    except sqlite3.OperationalError:
        conn.rollback()
        if "account_id" not in {row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)}:
            raise


def _add_sale_point_id(conn) -> None:
    """2026-10-26: the sale is tied to its point by the id (a renamed point keeps its money in one line). Once, in one transaction: the column
    and its filling from the point with exactly the name written in the sale; the name stays as it was (history). A point named so later is
    never tied backwards: the filling runs only with the column's birth."""
    if "point_id" in {row[1] for row in conn.execute("PRAGMA table_info(sale)")}:
        return
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if "point_id" not in {row[1] for row in conn.execute("PRAGMA table_info(sale)")}:      # another process may have done it meanwhile
            conn.execute("ALTER TABLE sale ADD COLUMN point_id INTEGER")
            conn.execute("UPDATE sale SET point_id = (SELECT p.id FROM point p WHERE p.name = sale.point) WHERE point != ''")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate(conn) -> None:
    _rebuild_with_account(conn, "published_state", "goods_id, price, base_price, point, location, first_hold, snapshot")
    _rebuild_with_account(conn, "suppressed", "goods_id")
    _add_column(conn, "published_state", "snapshot4", "TEXT")
    _add_column(conn, "avito_ad", "first_seen", "TEXT")
    _add_column(conn, "retired_ad", "snapshot", "TEXT")          # the last ad, from 2026-10-29: a position that goes to «На ОТХ» comes back on it
    if conn.execute("SELECT 1 FROM avito_ad WHERE first_seen IS NULL LIMIT 1").fetchone():          # an UPDATE that changes nothing still takes the write lock
        conn.execute("UPDATE avito_ad SET first_seen = seen_at WHERE first_seen IS NULL")
        conn.commit()
    _add_column(conn, "account", "description_template", "TEXT")
    # 2026-12-26 (login_policy.py): the last action of the person ('' — not known yet: `seen`, which the polls of an open tab move too);
    # the login a wrong password was for and the attempts the limit of a login turned away
    _add_column(conn, "panel_session", "acted", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "login_attempt", "login", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "login_attempt", "refused", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS login_attempt_login_at ON login_attempt (login, at)")
    if "own_photos" not in {row[1] for row in conn.execute("PRAGMA table_info(account)")}:
        # owner, 2026-10-27: own tire photos only in the accounts chosen for them; at first only the primary one.
        # The column and the primary's «on» land together: a crash in between must not leave the primary without photos.
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            if "own_photos" not in {row[1] for row in conn.execute("PRAGMA table_info(account)")}:   # another process was first
                conn.execute("ALTER TABLE account ADD COLUMN own_photos INTEGER NOT NULL DEFAULT 0")
                conn.execute("UPDATE account SET own_photos = 1 WHERE id = 1")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    _add_column(conn, "photo_set", "positions", "INTEGER NOT NULL DEFAULT 0")     # in stock now: sizes of the model and pieces
    _add_column(conn, "photo_set", "stock", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "photo_set", "in_feed", "INTEGER NOT NULL DEFAULT 0")       # the owner sent this model's own photos to the feed
    _add_column(conn, "run", "account_id", "INTEGER")
    _add_column(conn, "account", "point_mode", "TEXT")
    _add_column(conn, "account", "point_rest", "TEXT")
    _add_column(conn, "account", "address_mode", "TEXT")
    _add_column(conn, "account", "price_delta", "REAL")
    _add_column(conn, "account", "min_stock", "INTEGER")
    _add_column(conn, "avito_address", "address_text", "TEXT")
    for column, ddl in (("source", "TEXT NOT NULL DEFAULT ''"), ("deal_kind", "TEXT NOT NULL DEFAULT 'webmim'"), ("transfer_number", "TEXT NOT NULL DEFAULT ''"),
                        ("settled_point_at", "TEXT NOT NULL DEFAULT ''"), ("codes_written_off_at", "TEXT NOT NULL DEFAULT ''"),
                        ("settled_supplier_at", "TEXT NOT NULL DEFAULT ''"), ("responsible", "TEXT NOT NULL DEFAULT ''"),
                        ("reserve_until", "TEXT NOT NULL DEFAULT ''"), ("special_terms", "TEXT NOT NULL DEFAULT ''"),
                        ("special_amount", "REAL NOT NULL DEFAULT 0"), ("receipt_needed", "INTEGER NOT NULL DEFAULT 0")):
        _add_column(conn, "order_card", column, ddl)
    _add_column(conn, "order_card", "supplier_number", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "order_card", "prepay", "INTEGER NOT NULL DEFAULT 0")          # «Предоплата» of «Дополнительно» (the owner 2026-11-28): 1 = ticked
    _add_column(conn, "order_card", "prepay_amount", "REAL NOT NULL DEFAULT 0")      # its sum, ₽: required while ticked (orders.needs_prepay_sum)
    _add_column(conn, "order_card", "wait_wish", "TEXT NOT NULL DEFAULT ''")         # «Лист ожидания» of the new order (2026-11-26): what the client waits for, in words
    _add_column(conn, "order_card", "wait_analogs", "INTEGER NOT NULL DEFAULT 0")    # 1: «можно другие бренды» (was «подойдут аналоги»)
    _add_column(conn, "order_card", "sale_channel", "INTEGER NOT NULL DEFAULT 0")    # «Канал» chosen by hand (2026-12-04): split_channel.id, 0 = found as before (order_channel)
    _add_column(conn, "order_card", "wait_other_sizes", "INTEGER NOT NULL DEFAULT 0")   # 1: «можно другие размеры» (a neighbour size)   # the number of the order of 4 Точки, «Оформил вручную» (order_supplier)
    # order_arrival of the first version (2026-11-25): the point, the tyres and the day it left came after (the review 2026-11-26)
    _add_column(conn, "order_arrival", "point_id", "INTEGER")
    _add_column(conn, "order_arrival", "pieces", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "order_arrival", "left_at", "TEXT")
    _add_column(conn, "order_item", "code", "TEXT NOT NULL DEFAULT ''")
    # «Попросить отзыв» by a person (2026-12-03): how it was asked ('auto' | 'manual' | 'task'; '' = before: told by the status), who, and
    # for «в очередь до начала окна» the moment it goes (status 'queued')
    _add_column(conn, "review_ask", "how", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "review_ask", "by_user", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "review_ask", "due_at", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "order_item", "purchase_manual", "INTEGER NOT NULL DEFAULT 0")   # 1: the purchase was typed by hand, WebMIM does not overwrite it
    _add_column(conn, "order_item", "purchase_auto", "REAL NOT NULL DEFAULT 0")   # the purchase a hand one (purchase_manual 2) replaced: «Вернуть автоматическую»
    _add_column(conn, "order_item", "sale_mark", "INTEGER NOT NULL DEFAULT 0")   # 1: «Распродажа» marked by hand — no bonus of the brand (the owner 2026-12-25)
    _add_column(conn, "account", "chats_enabled", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "account", "feed_enabled", "INTEGER NOT NULL DEFAULT 1")
    _add_column(conn, "avito_chat", "history_tried_at", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "avito_chat", "responsible", "TEXT NOT NULL DEFAULT ''")          # who answers the chat (a panel login; '' = nobody)
    _add_column(conn, "avito_message", "media", "TEXT NOT NULL DEFAULT ''")          # the link to a client's photo on Avito's storage
    _add_column(conn, "account", "chats_send", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "chat_send_log", "error", "TEXT NOT NULL DEFAULT ''")          # Avito's answer to the last failed try of the send ('' = none)
    # 2026-10-25 send-retry: what the minute's sync needs to check an unknown send and to try a 402 again (chats.settle_sends)
    _add_column(conn, "chat_send_log", "text", "TEXT NOT NULL DEFAULT ''")           # the text sent (a photo: Avito's id of the picture); '' once settled
    _add_column(conn, "chat_send_log", "photo", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "chat_send_log", "tries", "INTEGER NOT NULL DEFAULT 0")        # «retry»: the 402s so far; «unknown»: the reads of the chat
    _add_column(conn, "chat_send_log", "next_at", "TEXT NOT NULL DEFAULT ''")        # when the sync takes it next ('' = not its business)
    _add_column(conn, "chat_send_log", "verdict", "TEXT NOT NULL DEFAULT ''")        # why an unknown send cannot be checked ('' = it can)
    _add_column(conn, "chat_send_log", "again_at", "TEXT NOT NULL DEFAULT ''")       # when the sync sent a lost one again by itself (once)
    _add_column(conn, "chat_send_log", "first_at", "TEXT NOT NULL DEFAULT ''")       # the first 402 of the send: the retries end RETRY_FOR after it
    _add_column(conn, "chat_send_log", "orig_at", "TEXT NOT NULL DEFAULT ''")        # the first start of the send, never moved: the chat is looked at from it
    _add_column(conn, "account", "feed_mode", "TEXT NOT NULL DEFAULT 'generated'")
    _add_column(conn, "account", "addr_split", "INTEGER NOT NULL DEFAULT 0")     # «Не повторять адрес позиции на других аккаунтах» (addr_split, 2026-12-05)
    _add_column(conn, "order_task", "arg", "TEXT NOT NULL DEFAULT ''")
    for column in ("template", "vals", "wrap"):                      # the template a point's VK message was built from (vk_point_fix, 2026-11-25)
        _add_column(conn, "vk_point_message", column, "TEXT")
    _add_column(conn, "order_task", "stage_id", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "order_event", "level", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "callback_task", "kind", "TEXT NOT NULL DEFAULT 'callback'")   # «Задачи» (2026-10-31): the old rows are «перезвонить»
    _add_column(conn, "callback_task", "title", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "callback_task", "type_id", "INTEGER")           # an own kind of «Виды задач» (2026-12-02); NULL: a built-in kind
    for column in ("way", "place"):                                   # «Получение» of «Мои заказы»: as the client chose it at the checkout
        _add_column(conn, "shop_order", column, "TEXT NOT NULL DEFAULT ''")
    for column in ("address", "hours", "map_url"):                     # what the client is told on the arrival (order_templates)
        _add_column(conn, "point", column, "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "point", "where_text", "TEXT NOT NULL DEFAULT ''")   # «Где (для описания)»: the first line of an ad with its tyres on OTH (oth_stock)
    _add_column(conn, "point", "avito_account_id", "INTEGER")          # the Avito account of the point: its manager sees its chats (none: no chat)
    _add_sale_point_id(conn)
    for column, ddl in (("car_brand", "TEXT NOT NULL DEFAULT ''"), ("car_model", "TEXT NOT NULL DEFAULT ''"), ("car_year", "INTEGER")):
        _add_column(conn, "client", column, ddl)                       # the client's car, typed by hand (CRM, the owner 2026-10-23)
    if not conn.execute("SELECT 1 FROM order_alert_start").fetchone():                      # once: the journal written before the alerts counts as seen
        conn.execute("INSERT OR IGNORE INTO order_alert_start (id, last_id) SELECT 1, COALESCE(MAX(id), 0) FROM order_event")
        conn.commit()
    for column in ("active_at", "looked_at"):                         # the inquiry: the last word of either side; the last look at its orders
        _add_column(conn, "client_inquiry", column, "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "panel_invite", "client_terms", "TEXT NOT NULL DEFAULT ''")     # the conditions a client's invitation puts in the profile (JSON)
    for column in ("city", "street", "house", "recipient", "recipient_phone", "driver_note"):   # the delivery of «Новый вид» (2026-11-02)
        _add_column(conn, "client_profile", column, "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "client_profile", "pickup", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "client_profile", "share_phone", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "client_share_request", "items", "TEXT NOT NULL DEFAULT ''")   # the tyres «Хочу эту» and their quantities (2026-12-09)   # «Показывать мой телефон покупателям» (2026-12-08)   # «Пункт выдачи по умолчанию» of the client (2026-12-08): point:N / address:N
    if not conn.execute("SELECT 1 FROM client_terms WHERE subject = '*'").fetchone():          # the role's conditions: empty (no price, no brand)
        conn.execute("INSERT OR IGNORE INTO client_terms (subject, brands_mode) VALUES ('*', 'own')")
        conn.commit()
    _add_column(conn, "order_stage", "on_board", "INTEGER NOT NULL DEFAULT 1")       # «Показывать на доске» (the owner 2026-11-03)
    _migrate_stage_roles(conn)                                        # «Роль этапа» and «Воронка 1» (the owner 2026-12-01)
    from . import orders                                              # the owner 2026-11-03: the new names of the stages, once
    orders.rename_default_stages(conn, moscow_iso())
    orders.hide_default_off_board(conn, moscow_iso())
    from . import order_oth                                           # the owner 2026-11-03: «На возврат», the orders of the old flow, once
    order_oth.migrate(conn, moscow_iso())
    order_oth.migrate_agreement_stage(conn, moscow_iso())
    _add_column(conn, "order_mim_base", "number", "TEXT NOT NULL DEFAULT ''")      # a base of the first draft of the table
    from . import order_webmim                                        # the owner 2026-11-07: «Заказы WebMIM», the old orders kept as they read, once
    order_webmim.migrate(conn, moscow_iso())
    from . import calc_terms                                          # the owner 2026-11-30: «Условия поставщика» → «Условия расчёта», once
    calc_terms.move_supplier_terms(conn, moscow_iso())
    # «Финансы → Раздел прибыли» (the owner 2026-11-30): «Расходы» get «чей расход», «кто платил» and the import a row came from; optional,
    # the rows of before keep '' / NULL (counted «авто», nobody to pay back)
    _add_column(conn, "finance_expense", "split_to", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "finance_expense", "payer", "INTEGER")
    _add_column(conn, "finance_expense", "batch_id", "INTEGER")
    # «Журнал операций и ДДС» (the owner 2026-11-30): where the money of an expense came from (a wallet), its order and its receipt;
    # optional, the rows of before keep '' / NULL (counted as before: «Кто платил»)
    _add_column(conn, "finance_expense", "wallet", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "finance_expense", "order_id", "INTEGER")
    _add_column(conn, "finance_expense", "file_id", "INTEGER")
    _add_column(conn, "finance_advance", "file_id", "INTEGER")
    from . import finance_split                                       # the owner 2026-12-03: the settings of «Раздел прибыли» → tables, once
    finance_split.move_settings(conn, moscow_iso())
    try:                                                              # «Офис», «Точки», «B2B» (the owner 2026-12-08), once each
        finance_split.ensure_auto_channels(conn, moscow_iso())
    except Exception:                                                 # never the start of the panel over it: the next start tries again
        conn.rollback()
        import logging
        logging.getLogger(__name__).exception("the channels «Офис», «Точки», «B2B» are not made")
    # «Настройки → Роли и права» (the owner 2026-12-01, roles.py): the own role of a person and the person's own ticks over the role;
    # NULL / '' = the built-in role as before (its rights: users.MATRIX). The old code reads `role` only: the основа of an own role.
    _add_column(conn, "panel_user_role", "role_id", "INTEGER")
    _add_column(conn, "panel_user_role", "perms", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "panel_user_role", "deleted_at", "TEXT NOT NULL DEFAULT ''")       # «Удалить» (users_admin, 2026-12-17): out of the list,
    _add_column(conn, "panel_user_role", "deleted_by", "TEXT NOT NULL DEFAULT ''")       # the sign-in closed; 30 days «Восстановить»
    _add_column(conn, "panel_invite", "role_id", "INTEGER")
    _add_column(conn, "panel_invite", "b2b_setup", "TEXT NOT NULL DEFAULT ''")    # a client's company, point and ways of work (b2b_groups.invite_setup)
    _add_column(conn, "b2b_client", "manager_phone", "TEXT NOT NULL DEFAULT ''")  # the phone of the client's manager (b2b_clients.manager_contact)
    _add_column(conn, "b2b_client", "orders_off", "INTEGER NOT NULL DEFAULT 0")   # «Заказывает у нас» off (b2b_methods.may_order): on for everyone by default
    _add_column(conn, "b2b_client", "look", "TEXT NOT NULL DEFAULT ''")          # ⚙ «Вид кабинета»: the style ('' — «Классик», b2b_look)
    _add_column(conn, "b2b_client", "nav_order", "TEXT NOT NULL DEFAULT ''")     # ⚙ «Вид кабинета»: the menu's hrefs as JSON ('' — the default order)
    _seed_builtin_roles(conn)
    # the switches of «роль × функция» (2026-12-11, roles._switches): '' = as the code (a built-in role) / the functions by default
    _add_column(conn, "panel_role", "funcs", "TEXT NOT NULL DEFAULT ''")
    # the funnel «B2B» (2026-12-04, order_channel): made once where the base has orders of the clients' catalog; a new base gets it with
    # its first such order
    if conn.execute("SELECT 1 FROM shop_order LIMIT 1").fetchone() and not conn.execute(
            "SELECT 1 FROM app_state WHERE key = 'b2b_pipeline'").fetchone():
        from . import order_channel
        try:
            order_channel.ensure_b2b(conn, moscow_iso())
        except Exception:                                             # never the start of the panel over it: the first order tries again
            import logging
            logging.getLogger(__name__).exception("the funnel «B2B» is not made")
    from . import brand_history                  # the start rows of «Бренды и наценки» (the values as they are: nothing changes)
    brand_history.seed_from_active(conn, datetime.utcnow().isoformat(timespec="seconds"))
    # «Передать клиента» of every way is a request (chat_handover, the owner 2026-12-05): its source (chat, call, page, vk), the call, the
    # phone and what the client wants (a chat's request: chat_row; the others: chat_row 0), the press it was made by, and its outcome — the
    # order made of it, «нечего предложить», or cancelled by the point. The rows of before: chats, no outcome (their bound orders: move_marks).
    for column, ddl in (("kind", "TEXT NOT NULL DEFAULT 'chat'"), ("call_id", "TEXT NOT NULL DEFAULT ''"), ("phone", "TEXT NOT NULL DEFAULT ''"),
                        ("need", "TEXT NOT NULL DEFAULT ''"), ("want", "TEXT NOT NULL DEFAULT ''"), ("message_id", "TEXT"), ("order_id", "INTEGER"),
                        ("outcome", "TEXT NOT NULL DEFAULT ''"), ("outcome_at", "TEXT"), ("outcome_by", "TEXT NOT NULL DEFAULT ''")):
        _add_column(conn, "chat_handover", column, ddl)
    conn.execute("CREATE INDEX IF NOT EXISTS chat_handover_open ON chat_handover (outcome, taken_at)")
    # «B2B → Программы» (2026-12-08): the orders of the month a level was counted by (the level: N orders OR M tyres) and the level the
    # administrator pinned to a client («закрепить»: it acts from pin_since on, the recount does not change it; '' — not pinned)
    _add_column(conn, "b2b_program_month", "orders", "INTEGER NOT NULL DEFAULT 0")
    for column in ("pin_tier", "pin_since", "pin_reason"):
        _add_column(conn, "b2b_program_client", column, "TEXT NOT NULL DEFAULT ''")
    # «Списание КМ → Файлы» (km_files, the owner 2026-12-08): a file not sent deleted by a person (status «deleted», its files emptied);
    # the record stays for «История» with who and when
    _add_column(conn, "km_file", "deleted_at", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "km_file", "deleted_by", "TEXT NOT NULL DEFAULT ''")
    # «Письма поставщику»: the sender of each letter (several Gmail boxes, the owner 2026-12-09)
    _add_column(conn, "supplier_mail", "from_addr", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "supplier_mail", "sender_id", "INTEGER")
    # «Шаблоны писем поставщику»: the owner's own templates (the owner 2026-12-24) — a name, made by whom; deleted ones stay (the letters
    # and the automatic actions keep their names)
    _add_column(conn, "supplier_mail_template", "name", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "supplier_mail_template", "custom", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "supplier_mail_template", "deleted", "INTEGER NOT NULL DEFAULT 0")
    # «Списание КМ»: the seen № of a file (№1, №2… in the order the files were made, never given again after a delete; a draft gets it
    # when its answer is made — the owner 2026-12-09). The files with none (those there before; a start killed half-way) get the next ones
    # after the highest, in the order of their id, in one transaction: a file made meanwhile by another process never shares a №.
    first = "no" not in {row[1] for row in conn.execute("PRAGMA table_info(km_file)")}
    _add_column(conn, "km_file", "no", "INTEGER")
    unnumbered = "no IS NULL AND status != 'draft'" + ("" if first else " AND status != 'deleted'")   # later: a draft deleted keeps none
    if conn.execute("SELECT 1 FROM km_file WHERE %s LIMIT 1" % unnumbered).fetchone():
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            top = conn.execute("SELECT COALESCE(MAX(no), 0) FROM km_file").fetchone()[0]
            for n, (file_id,) in enumerate(conn.execute("SELECT id FROM km_file WHERE %s ORDER BY id" % unnumbered).fetchall(),
                                           start=top + 1):
                conn.execute("UPDATE km_file SET no = ? WHERE id = ?", (n, file_id))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS km_file_no ON km_file (no)")
    # the money of the B2B clients (b2b_money): the orders are counted from the day this came to the panel (the orders of before are no debts)
    _add_column(conn, "b2b_money", "wallet", "TEXT NOT NULL DEFAULT ''")       # the wallet of ДДС the money came into (2026-12-09)
    # «Поставщик включён / выключен» (connections.set_supplier_on, the owner 2026-12-09): 0 = on, as every supplier was before
    _add_column(conn, "supplier", "off", "INTEGER NOT NULL DEFAULT 0")
    # «Адреса» of a B2B client (the owner 2026-12-10): «подтверждён» — offered to the client; 1 = as every address was before
    _add_column(conn, "b2b_address", "confirmed", "INTEGER NOT NULL DEFAULT 1")
    # «B2B → Компании» (b2b_groups, the owner 2026-12-25): the company of a point; NULL — a client on its own, as every client was before
    _add_column(conn, "b2b_client", "company_id", "INTEGER")
    # «Вернули клиенту» of a prepayment (money_refund, the owner 2026-12-16): what «Предоплата» of the cards was before (JSON), for «Отменить»
    _add_column(conn, "money_refund", "prepay_was", "TEXT NOT NULL DEFAULT ''")
    # «Вернули клиенту» of a prepayment left in cash at the point (the owner 2026-12-16): '' — a transfer on a card (every row before), «cash»
    _add_column(conn, "money_refund", "way", "TEXT NOT NULL DEFAULT ''")
    # «Чаты → Точки / Клиенты B2B» (messenger.py, the owner 2026-12-17): the dialogs of the office with the points and the B2B clients in the
    # tables of «Команда»: the client of a dialog, its responsible, the wait of an answer and its task; the side and the order of a message;
    # a file emptied by the keeping (14 days)
    _add_column(conn, "team_chat", "client_login", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "team_chat", "responsible", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "team_chat", "wait_since", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "team_chat", "wait_task", "INTEGER")
    _add_column(conn, "team_message", "side", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "team_message", "order_id", "INTEGER")
    _add_column(conn, "team_file", "expired_at", "TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS team_chat_client ON team_chat (client_login) WHERE kind = 'client'")   # one dialog a client
    # «Доставки», step 2 (delivery.py, the owner 2026-12-18): the money a driver took from a point («Сдал в кассу» of the point made by the
    # driver: via_driver) or from a B2B partner («Получено» by the driver, op_id 0: no transfer of ДДС of its own), the expenses of a run.
    # Откат: the code back; the columns and the table stay unread.
    _add_column(conn, "money_handover", "via_driver", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "b2b_cash", "via_driver", "TEXT NOT NULL DEFAULT ''")
    # «Распродажа пока есть остаток» (the owner 2026-12-22): it holds only for the stock it started with (stock_at_start). stock_seen — the
    # supplier's stock the hourly cycle saw last (-1: none yet, the start), stock_sold — the falls of it added up (a new batch between two
    # cycles is not a sale). Откат: the code back; the columns stay unread.
    _add_column(conn, "supplier_sale", "stock_seen", "INTEGER NOT NULL DEFAULT -1")
    _add_column(conn, "supplier_sale", "stock_sold", "INTEGER NOT NULL DEFAULT 0")
    # «Работа с поставщиком → Адресаты» (mail_book, 2026-12-25): what a recipient is for, its point (NULL: all), deleted (hidden, can come back)
    _add_column(conn, "mail_recipient", "uses", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "mail_recipient", "point_id", "INTEGER")
    _add_column(conn, "mail_recipient", "deleted", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE TABLE IF NOT EXISTS driver_expense (expense_id INTEGER PRIMARY KEY, driver TEXT NOT NULL, source TEXT NOT NULL, "
                 "at TEXT NOT NULL, author TEXT NOT NULL)")
    # «Чаты → Точки / Клиенты B2B» in Telegram (messenger_tg.py, the owner 2026-12-17): the notifications sent (a reply to one goes to its
    # dialog) and the «Ответить» pressed (the next text of that chat goes there). Откат: the code back; the tables stay unread.
    conn.execute("CREATE TABLE IF NOT EXISTS msgr_tg (tg_chat TEXT NOT NULL, tg_msg INTEGER NOT NULL, chat_id INTEGER NOT NULL, "
                 "login TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (tg_chat, tg_msg))")
    conn.execute("CREATE TABLE IF NOT EXISTS msgr_tg_wait (tg_chat TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, login TEXT NOT NULL, "
                 "until TEXT NOT NULL)")
    if conn.execute("SELECT 1 FROM team_message m JOIN team_chat c ON c.id = m.chat_id WHERE m.side = '' AND c.kind = 'point' LIMIT 1").fetchone():
        # the old messages of «Администраторы ↔ точка»: written by a point's manager — the point's side, else the office's (once)
        conn.execute("UPDATE team_message SET side = CASE WHEN author IN (SELECT login FROM panel_user_role WHERE role = 'point') "
                     "THEN 'them' ELSE 'office' END WHERE side = '' AND chat_id IN (SELECT id FROM team_chat WHERE kind = 'point')")
        conn.commit()
    if conn.execute("SELECT 1 FROM app_state WHERE key = 'b2b_credit_since'").fetchone() is None:     # once: no write on every start
        conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES ('b2b_credit_since', ?)", (moscow_iso()[:10],))
    # «Вопросы точек и бота» (/orders/inbox) is removed (the owner 2026-12-25): the lines still waiting are closed without an answer, their
    # texts kept; nothing writes a new one. Откат: the code back; the lines stay closed (status 'ignored').
    if conn.execute("SELECT 1 FROM manager_message WHERE status = 'new' LIMIT 1").fetchone():
        conn.execute("UPDATE manager_message SET status = 'ignored', answered_at = ? WHERE status = 'new'", (moscow_iso(),))
        conn.commit()
    # The bot-seller, the scenario of 2026-12-25: cancel_told — the buyer was told in the bot that the order was cancelled (bot_notify: 1 told,
    # 0 again once the order is back in work); bot_ask — a question of a buyer queued for the manager in Telegram (bot_ask.py: sent_at '' —
    # waits, else when it went or 'off' / 'none' / 'failed'). Откат: the code back; the column and the table stay unread.
    _add_column(conn, "bot_order", "cancel_told", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE TABLE IF NOT EXISTS bot_ask (id INTEGER PRIMARY KEY AUTOINCREMENT, dialog_id INTEGER NOT NULL, at TEXT NOT NULL, "
                 "text TEXT NOT NULL, sent_at TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0)")
    # The owner 2026-12-26 (bot_ask.py): the same queue carries the new order and the partner's request of the bot (kind 'order' / 'lead', ref —
    # the order or the request), the buyer's request to cancel an order ('cancel', ref — the order) and a photo of the buyer ('photo', file —
    # Telegram's file_id); 'q' — a question as before. Откат: the code back; the columns stay unread.
    _add_column(conn, "bot_ask", "kind", "TEXT NOT NULL DEFAULT 'q'")
    _add_column(conn, "bot_ask", "ref", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "bot_ask", "file", "TEXT NOT NULL DEFAULT ''")
    # The contacts of the bot (bot_contacts.py, the owner 2026-12-25, variant Б): bot_consent — the consent a buyer gave with his number (the
    # dialog, when, the version of the consent's text, how: contact — the button, typed — written by hand); bot_tip — the dialogs told the
    # advice after the issue (once a dialog). Откат: the code back; the tables stay unread.
    conn.execute("CREATE TABLE IF NOT EXISTS bot_consent (id INTEGER PRIMARY KEY AUTOINCREMENT, dialog_id INTEGER NOT NULL, at TEXT NOT NULL, "
                 "version INTEGER NOT NULL, how TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '')")
    conn.execute("CREATE INDEX IF NOT EXISTS bot_consent_dialog ON bot_consent (dialog_id, id)")
    conn.execute("CREATE TABLE IF NOT EXISTS bot_tip (dialog_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL)")
    # «Копия событий заказа в ВК точки» (order_vk_copy.py, the owner 2026-12-25): one row per event of an order (key UNIQUE: never twice).
    # Откат: the code back; the table stays unread.
    conn.execute("CREATE TABLE IF NOT EXISTS order_vk_copy (key TEXT PRIMARY KEY, order_id INTEGER NOT NULL, event TEXT NOT NULL, "
                 "at TEXT NOT NULL, peer_id TEXT NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '')")
    from . import chat_handover
    chat_handover.move_marks(conn)
    # «Каналы продаж» (channels.py, 2026-12-07): the account's delta, its markups of brands and its «Бренды» moved once, 1:1
    from . import channels
    channels.move_once(conn, datetime.utcnow().isoformat(timespec="seconds"))
    # 2026-12-05: the open tasks given to «owner», a login nobody has, go to the owner found by the role (order_notify.get_owner_login)
    from . import order_notify
    try:
        order_notify.reassign_lost_owner_tasks(conn, moscow_iso())
    except Exception:                                                 # never the start of the panel over it: the next start tries again
        conn.rollback()
        import logging
        logging.getLogger(__name__).exception("the tasks of «owner» are not given to the owner")


def _seed_builtin_roles(conn) -> None:
    """The six built-in roles as rows of panel_role (builtin=1; their rights stay users.MATRIX, the rows name them). Once; a role the code
    adds later gets its row on the next start."""
    from . import users
    have = {row[0] for row in conn.execute("SELECT key FROM panel_role WHERE builtin = 1")}
    missing = [(key, name) for key, name in users.ROLES.items() if key not in have]
    if missing:
        conn.executemany("INSERT OR IGNORE INTO panel_role (key, name, base, builtin, created, created_by) VALUES (?,?,?,1,'','server')",
                         [(key, name, key) for key, name in missing])
        conn.commit()


BUSY_SECONDS = 15.0          # how long a connection waits for another one's write before «database is locked»


def open_db(path, timeout: float = BUSY_SECONDS) -> sqlite3.Connection:
    """Every connection to a base file (state.db and its copies) is opened here. The journal mode (delete or WAL) lives in the
    file and is switched by hand on the server, never here. synchronous is FULL in both modes, so a committed write survives a power
    cut (some builds of sqlite, Apple's, default to NORMAL in WAL)."""
    conn = sqlite3.connect(str(path), timeout=timeout)
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def connect(path, timeout: float = BUSY_SECONDS) -> sqlite3.Connection:
    conn = open_db(path, timeout=timeout)
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


class StateError(Exception):
    pass


def _upsert(conn, item: PublishedItem, snapshot: str, account_id: int, snapshot4: Optional[str] = None) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO published_state "
        "(account_id, goods_id, price, base_price, point, location, first_hold, snapshot, snapshot4) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (account_id, item.goods_id, item.price, item.base_price, item.point, item.location,
         item.first_hold.isoformat() if item.first_hold else None, snapshot, snapshot4),
    )
    conn.execute("DELETE FROM suppressed WHERE account_id = ? AND goods_id = ?", (account_id, item.goods_id))


def _delete(conn, goods_id: str, suppress: bool, account_id: int) -> None:
    conn.execute("DELETE FROM published_state WHERE account_id = ? AND goods_id = ?", (account_id, goods_id))
    if suppress:
        conn.execute("INSERT OR IGNORE INTO suppressed (account_id, goods_id) VALUES (?,?)", (account_id, goods_id))


def upsert_published(conn, item: PublishedItem, snapshot: str, account_id: int = 1) -> None:
    _upsert(conn, item, snapshot, account_id)
    conn.commit()


def _parse_hold(text):
    """A hold is written as a date (older ones) or as a date with the time (waiting for the morning refill)."""
    if not text:
        return None
    return datetime.fromisoformat(text) if "T" in text else date.fromisoformat(text)


def load_published(conn, account_id: int = 1) -> Dict[str, PublishedItem]:
    rows = conn.execute(
        "SELECT goods_id, price, base_price, point, location, first_hold FROM published_state WHERE account_id = ?",
        (account_id,))
    return {
        r[0]: PublishedItem(r[0], r[1], r[2], r[3], r[4], _parse_hold(r[5]))
        for r in rows
    }


def get_snapshot(conn, goods_id: str, account_id: int = 1) -> Optional[str]:
    row = conn.execute(
        "SELECT snapshot FROM published_state WHERE account_id = ? AND goods_id = ?", (account_id, goods_id)).fetchone()
    return row[0] if row else None


def count_published_ads(conn, account_id: int = 1, twins: bool = True) -> int:
    """Ads of this account's last published feed: one per position plus, while «за 4 шт.» is on, one per twin."""
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(snapshot4 IS NOT NULL), 0) FROM published_state WHERE account_id = ?",
        (account_id,)).fetchone()
    return int(row[0]) + (int(row[1]) if twins else 0)


def get_snapshot4(conn, goods_id: str, account_id: int = 1) -> Optional[str]:
    row = conn.execute(
        "SELECT snapshot4 FROM published_state WHERE account_id = ? AND goods_id = ?", (account_id, goods_id)).fetchone()
    return row[0] if row else None


def delete_published(conn, goods_id: str, suppress: bool, account_id: int = 1) -> None:
    _delete(conn, goods_id, suppress, account_id)
    conn.commit()


def load_suppressed(conn, account_id: int = 1) -> Set[str]:
    return {r[0] for r in conn.execute("SELECT goods_id FROM suppressed WHERE account_id = ?", (account_id,))}


def save_pending(conn, account_id: int, feed_bytes: bytes, items: List[dict]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO pending_state (account_id, feed_sha, payload) VALUES (?,?,?)",
        (account_id, hashlib.sha256(feed_bytes).hexdigest(), json.dumps(items, ensure_ascii=False)))
    conn.commit()


def rebind_pending(conn, account_id: int, feed_bytes: bytes) -> None:
    """The plan of a cycle stays, but is now the plan of this (larger) feed: a mirror adds its own ads to the generated ones."""
    conn.execute("UPDATE pending_state SET feed_sha = ? WHERE account_id = ?", (hashlib.sha256(feed_bytes).hexdigest(), account_id))
    from . import oth_manual
    oth_manual.rebind_carried(conn, account_id, feed_bytes)
    conn.commit()


def pending_matches(conn, account_id: int, feed_bytes: bytes) -> bool:
    row = conn.execute("SELECT feed_sha FROM pending_state WHERE account_id = ?", (account_id,)).fetchone()
    return row is not None and row[0] == hashlib.sha256(feed_bytes).hexdigest()


def has_pending(conn, account_id: int) -> bool:
    return conn.execute("SELECT 1 FROM pending_state WHERE account_id = ?", (account_id,)).fetchone() is not None


_TITLE = re.compile(r"<Title>(.*?)</Title>", re.S)


def _title(snapshot: Optional[str]) -> str:
    match = _TITLE.search(snapshot or "")
    return " ".join(html.unescape(match.group(1)).split())[:200] if match else ""


def record_event(conn, at: str, account_id: int, goods_id: str, name: str, event: str, reason: str = "") -> None:
    """The life of a position: published, waiting (for the morning refill or held by the guard), returned, removed. No commit here."""
    conn.execute("INSERT INTO ad_event (at, account_id, goods_id, name, event, reason) VALUES (?,?,?,?,?,?)",
                 (at, account_id, goods_id, name, event, reason))


def retire_ad(conn, account_id: int, goods_id: str, snapshot, at: str, ad_id: Optional[str] = None) -> None:
    """Remember the Id and the tire of an ad that leaves the feed, for good (owner, 2026-10-15): the same tire under a new supplier code takes
    over this Id, otherwise Avito blocks the new ad as a repeat and publishes the first one again. No commit here."""
    from . import same_tire
    try:
        key = same_tire.identity_of_ad(snapshot) if snapshot else None
        ad_id = ad_id or (ET.fromstring(snapshot).findtext("Id") if snapshot else None)    # the Id of the feed beats the one of an old snapshot
    except ET.ParseError:
        return
    if key is None or not ad_id:
        return
    conn.execute("INSERT OR REPLACE INTO retired_ad (account_id, goods_id, ad_id, identity, removed_at, snapshot) VALUES (?,?,?,?,?,?)",
                 (account_id, goods_id, ad_id, json.dumps(list(key), ensure_ascii=False), at, snapshot))


def retired_ad_of(conn, account_id: int, goods_id: str):
    """(Id, the last ad) of a position taken off this account's feed, or None: none, or taken off before the ads were kept (2026-10-29)."""
    row = conn.execute("SELECT ad_id, snapshot FROM retired_ad WHERE account_id = ? AND goods_id = ?", (account_id, goods_id)).fetchone()
    return (row[0], row[1]) if row and row[1] else None


def truck_bound_codes(conn, account_id: Optional[int] = None) -> Set[str]:
    """Codes of the positions this account (None: any account) has an ad of in the truck section (truck.PRODUCT_TYPE): in its last
    published feed, or taken off and kept with its Id (retired_ad: it comes back on that ad). Such a «C» stays in the truck section
    (truck.resolve_c). The Ids of those ads are in the set too: a code returning under its own Id that another code's truck ad carried
    stays in the truck section as well (an Id never changes its category). An Id with the tail of its own account (`<code>_a2` in the
    second) gives the code without it as well: that is the own Id of the code there; another account's tail is left as it is. So does an Id
    the account adopted for a code (mirror_feed.adopted_maps: the Ids the cabinet already had, without a tail). Reads only."""
    mark = "<ProductType>Шины для грузовиков и спецтехники</ProductType>"
    where, args = ("instr(snapshot, ?) > 0", (mark,)) if account_id is None else ("account_id = ? AND instr(snapshot, ?) > 0", (account_id, mark))
    codes = set()
    adopted: Dict[int, Dict[str, Set[str]]] = {}   # account → {adopted Id: its codes}, read once per account

    def id_codes(ad_id: str, acct: int) -> Set[str]:
        if acct not in adopted:
            from .mirror_feed import adopted_maps  # mirror_feed imports store: imported here, not at the top
            adopted[acct] = {}
            for code, bound in adopted_maps(conn, acct)[0].items():
                adopted[acct].setdefault(bound, set()).add(code)
        return _id_codes(ad_id, acct) | adopted[acct].get(ad_id, set())

    for acct, goods_id, snapshot in conn.execute("SELECT account_id, goods_id, snapshot FROM published_state WHERE " + where, args):
        codes.add(goods_id)
        found = re.search(r"<Id>(.*?)</Id>", snapshot or "")
        if found:                                  # the Id itself: a code whose own Id it is (another code took it over, same_tire)
            codes |= id_codes(html.unescape(found.group(1)).strip(), acct)
    for acct, goods_id, ad_id in conn.execute("SELECT account_id, goods_id, ad_id FROM retired_ad WHERE " + where, args):
        codes |= {goods_id} | id_codes(ad_id or "", acct)
    codes.discard("")
    return codes


def _id_codes(ad_id: str, account_id: int) -> Set[str]:
    """The Id and the code whose own Id it is in this account (connections: the first account has plain Ids, account N `<code>_aN`)."""
    from .connections import PRIMARY_ACCOUNT
    tail = "_a%d" % account_id
    if account_id != PRIMARY_ACCOUNT and ad_id.endswith(tail):
        return {ad_id, ad_id[:-len(tail)]}
    return {ad_id}


def load_retired(conn, account_id: int, today) -> list:
    """[(goods_id, Id, identity, removed_at)] of every ad that was taken off the feed (they are kept for good)."""
    out = []
    for goods_id, ad_id, identity, removed_at in conn.execute(
            "SELECT goods_id, ad_id, identity, removed_at FROM retired_ad WHERE account_id = ?", (account_id,)):
        out.append((goods_id, ad_id, tuple(json.loads(identity)), removed_at))
    return out


def moscow_iso() -> str:
    """Moscow time whatever the server's zone (the life of positions and the retired ads have been kept in it from the start)."""
    return (datetime.utcnow() + timedelta(hours=3)).isoformat(timespec="seconds")


def commit_pending(conn, account_id: int, published_feed: bytes, at: Optional[str] = None) -> int:
    """Record as published what the just-promoted feed contains; refuses if the feed is not the one the plan was made for."""
    row = conn.execute("SELECT feed_sha, payload FROM pending_state WHERE account_id = ?", (account_id,)).fetchone()
    if row is None:
        raise StateError("Нет ожидающего состояния: сначала нужен цикл.")
    if hashlib.sha256(published_feed).hexdigest() != row[0]:
        raise StateError("Опубликованный фид не совпадает с последним циклом: состояние не записано.")
    at = at or moscow_iso()             # Moscow, as always: same_tire picks the latest retired ad by this stamp, so the clock never changes
    try:
        for item in json.loads(row[1]):
            action = item["action"]
            gid = item["goods_id"]
            before = conn.execute("SELECT first_hold, snapshot FROM published_state WHERE account_id = ? AND goods_id = ?",
                                  (account_id, gid)).fetchone()
            if action in ("publish", "update"):
                _upsert(conn, PublishedItem(gid, item["price"], item["base_price"], item["point"]),
                        item["snapshot"], account_id, item.get("snapshot4"))
                if before is None:
                    record_event(conn, at, account_id, gid, _title(item["snapshot"]), "published")
                    try:                                                                  # the Id is alive again: nothing left to take over
                        conn.execute("DELETE FROM retired_ad WHERE account_id = ? AND ad_id = ?",
                                     (account_id, ET.fromstring(item["snapshot"]).findtext("Id") or ""))
                    except ET.ParseError:
                        pass
                elif before[0]:
                    record_event(conn, at, account_id, gid, _title(item["snapshot"]), "returned")
            elif action == "remove":
                _delete(conn, gid, bool(item.get("suppressed")), account_id)
                if before is not None:
                    record_event(conn, at, account_id, gid, _title(before[1]), "removed", item.get("reason", ""))
                    retire_ad(conn, account_id, gid, before[1], at, item.get("ad_id"))
            elif action == "keep":
                if item.get("back_only"):
                    conn.execute("UPDATE published_state SET first_hold = ? WHERE account_id = ? AND goods_id = ?",
                                 (item.get("first_hold"), account_id, gid))
                else:
                    conn.execute(
                        "UPDATE published_state SET snapshot4 = ?, first_hold = ? WHERE account_id = ? AND goods_id = ?",
                        (item.get("snapshot4"), item.get("first_hold"), account_id, gid))       # a position that is back is no longer waiting
                if before is not None and before[0]:
                    record_event(conn, at, account_id, gid, _title(before[1]), "returned")
            elif action == "hold":
                conn.execute(
                    "UPDATE published_state SET first_hold = ? WHERE account_id = ? AND goods_id = ?",
                    (item.get("first_hold"), account_id, gid))
                if before is not None and not before[0]:
                    record_event(conn, at, account_id, gid, _title(before[1]), "waiting", item.get("reason", ""))
        from . import oth_manual
        oth_manual.publish_carried(conn, account_id, published_feed)
        conn.execute("DELETE FROM pending_state WHERE account_id = ?", (account_id,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(json.loads(row[1]))


def load_known_points(conn) -> Dict[str, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT goods_id, point FROM known_point")}


def upsert_mapping(conn, avito_brand: str, model_raw: str, avito_model: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO mapping VALUES (?,?,?)", (avito_brand, normalize_model(model_raw), avito_model)
    )
    conn.execute("DELETE FROM app_state WHERE key = 'nav_pending_pairs'")
    conn.commit()


def load_confirmed_mappings(conn) -> Dict[Tuple[str, str], str]:
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT avito_brand, model_norm, avito_model FROM mapping")}


def save_run(conn, started: str, dry_run: bool, input_sha: str, summary: str, account_id: Optional[int] = None) -> int:
    cur = conn.execute(
        "INSERT INTO run (started, dry_run, input_sha, summary, account_id) VALUES (?,?,?,?,?)",
        (started, 1 if dry_run else 0, input_sha, summary, account_id),
    )
    conn.execute("DELETE FROM app_state WHERE key = 'nav_pending_pairs'")
    conn.commit()
    return cur.lastrowid


def actor(login: str) -> str:
    """Who the journals name for `login`: itself, except while the owner or the partner works as that client or that driver («Работать
    как …», panel/common.current_user puts it in flask.g) — then «<name> за клиента «X»». The client's pages write with the client's
    login; through here nothing of the office ever looks done by the client or by the driver."""
    try:
        from flask import g, has_app_context
    except ImportError:                                     # the server's commands without the panel
        return login
    return (g.get("acting_author") or {}).get(login, login) if has_app_context() else login


def write_audit(conn, at: str, author: str, action: str, detail: dict, commit: bool = True) -> None:
    """`commit` False: a part of a bigger write, its caller commits."""
    author = actor(author)
    conn.execute(
        "INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
        (at, author, action, json.dumps(detail, ensure_ascii=False)),
    )
    if commit:
        conn.commit()


SYSTEM_AUTHORS = ("system", "cli", "server")


def list_audit(conn, limit: int = 50, kind: str = "", author: str = "") -> List[dict]:
    """The journal, newest first. kind: "mine" (the given author), "system" (the service itself), "errors" (alerts)."""
    where, args = "", []
    if kind == "mine":
        where, args = "WHERE author = ?", [author]
    elif kind == "system":
        where, args = "WHERE author IN (%s) OR action IN ('alert', 'notice')" % ",".join("?" * len(SYSTEM_AUTHORS)), list(SYSTEM_AUTHORS)
    elif kind == "errors":
        where = "WHERE action = 'alert'"
    rows = conn.execute("SELECT at, author, action, detail FROM audit %s ORDER BY id DESC LIMIT ?" % where, args + [limit])
    return [{"at": r[0], "author": r[1], "action": r[2], "detail": json.loads(r[3])} for r in rows]


def _day_before(at: str) -> str:
    try:
        return (datetime.fromisoformat(at) - timedelta(days=1)).isoformat(timespec="seconds")
    except ValueError:
        return ""


def add_login_failure(conn, ip: str, at: str, login: str = "", refused: bool = False) -> None:
    """A failed sign-in: the address and the login it was for ("" — a one-time link). `refused`: turned away unread by the limit of the
    login; the alert about guessing counts it, the limits do not (else a guesser would keep the login closed for good)."""
    conn.execute("INSERT INTO login_attempt (ip, at, login, refused) VALUES (?,?,?,?)", (ip, at, login, int(refused)))
    conn.execute("DELETE FROM login_attempt WHERE at < ?", (_day_before(at),))
    conn.commit()


def claim_login_try(conn, ip: str, at: str, login: str, since: str) -> Optional[int]:
    """The one try an address has while the limit of a login is over: written as a failure before the password is read, in one statement (of
    two requests at once only one gets it). Its id, None when the address has a wrong password for this login since `since`."""
    cursor = conn.execute("INSERT INTO login_attempt (ip, at, login, refused) SELECT ?, ?, ?, 0 WHERE NOT EXISTS "
                          "(SELECT 1 FROM login_attempt WHERE ip = ? AND login = ? AND at >= ? AND refused = 0)", (ip, at, login, ip, login, since))
    conn.commit()
    return cursor.lastrowid if cursor.rowcount == 1 else None


def drop_login_try(conn, row_id: int) -> None:
    """The try was with the right password: no failure."""
    conn.execute("DELETE FROM login_attempt WHERE id = ?", (row_id,))
    conn.commit()


def count_login_failures(conn, ip: Optional[str], since: str, login: Optional[str] = None) -> int:
    """The wrong passwords since `since`: of one address (None — of all), of one login (None — of all)."""
    where, args = "at >= ? AND refused = 0", [since]
    if ip is not None:
        where, args = where + " AND ip = ?", args + [ip]
    if login is not None:
        where, args = where + " AND login = ?", args + [login]
    return conn.execute("SELECT COUNT(*) FROM login_attempt WHERE " + where, args).fetchone()[0]


class SynonymConflict(ValueError):
    pass


def add_model_synonym(conn, brand: str, alias: str, canonical: str, author: str, at: str) -> bool:
    """One model of a brand under another name (tire_match): rows are only added, never changed or removed. The forms come normalized
    (tire_match.brand_form / model_form). True: added; False: the same pair is there already. Another name for a known alias raises."""
    if not (brand and alias and canonical) or alias == canonical:
        raise SynonymConflict("пустой бренд или модель, либо модель совпадает сама с собой")
    row = conn.execute("SELECT canonical FROM model_synonym WHERE brand = ? AND alias = ?", (brand, alias)).fetchone()
    if row is not None:
        if row[0] == canonical:
            return False
        raise SynonymConflict("у «%s» (%s) уже записано основное название «%s»" % (alias, brand, row[0]))
    if conn.execute("SELECT 1 FROM model_synonym WHERE brand = ? AND canonical = ?", (brand, alias)).fetchone():
        raise SynonymConflict("«%s» (%s) уже основное название другой модели: запишите пару к нему" % (alias, brand))
    chained = conn.execute("SELECT canonical FROM model_synonym WHERE brand = ? AND alias = ?", (brand, canonical)).fetchone()
    if chained is not None:                                   # one level only: A = B and B = C would leave A apart from C
        raise SynonymConflict("«%s» (%s) само записано как другое название «%s»: укажите «%s»" % (canonical, brand, chained[0], chained[0]))
    conn.execute("INSERT INTO model_synonym (brand, alias, canonical, author, created_at) VALUES (?,?,?,?,?)",
                 (brand, alias, canonical, author, at))
    conn.commit()
    return True


def load_model_synonyms(conn) -> Dict[Tuple[str, str], str]:
    """{(brand form, alias form): canonical form} of the model synonyms (tire_match)."""
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT brand, alias, canonical FROM model_synonym ORDER BY brand, alias")}


def add_tire_pairs(conn, pairs, at: str) -> int:
    """Remember the pairs of one tire at two suppliers [(code, code, identity of the first, identity of the second)] (tire_match): rows are
    only added, a pair that is there already keeps its first date. Returns how many were added."""
    added = 0
    for code_a, code_b, ident_a, ident_b in pairs:
        if code_a == code_b:
            continue
        if code_b < code_a:
            code_a, code_b, ident_a, ident_b = code_b, code_a, ident_b, ident_a
        added += conn.execute("INSERT OR IGNORE INTO tire_pair (code_a, code_b, identity_a, identity_b, found_at) VALUES (?,?,?,?,?)",
                              (code_a, code_b, ident_a, ident_b, at)).rowcount
    conn.commit()
    return added


def load_tire_pairs(conn) -> List[Tuple[str, str, str, str, str]]:
    """[(code_a, code_b, identity_a, identity_b, found_at)] of the remembered pairs (tire_match), by code."""
    return [tuple(r) for r in conn.execute("SELECT code_a, code_b, identity_a, identity_b, found_at FROM tire_pair ORDER BY code_a, code_b")]


def mark_tire_pair(conn, code_a: str, code_b: str, forgotten: bool, at: str, author: str) -> bool:
    """The owner forgets a remembered pair (`forgotten`) or brings it back (tire_match): a row is added, nothing is changed nor deleted; no
    commit (the journal of actions goes into the same one). False: no such remembered pair, or it is so already."""
    if code_b < code_a:
        code_a, code_b = code_b, code_a
    if not conn.execute("SELECT 1 FROM tire_pair WHERE code_a = ? AND code_b = ?", (code_a, code_b)).fetchone():
        return False
    if ((code_a, code_b) in forgotten_tire_pairs(conn)) == bool(forgotten):
        return False
    conn.execute("INSERT INTO tire_pair_forget (code_a, code_b, forgotten, at, author) VALUES (?,?,?,?,?)",
                 (code_a, code_b, 1 if forgotten else 0, at, author))
    return True


def forgotten_tire_pairs(conn) -> Dict[Tuple[str, str], Tuple[str, str]]:
    """{(code_a, code_b): (at, author)} of the remembered pairs the owner has forgotten (the last mark of a pair counts)."""
    last: Dict[Tuple[str, str], Tuple[int, str, str]] = {}
    for code_a, code_b, forgotten, at, author in conn.execute(
            "SELECT code_a, code_b, forgotten, at, author FROM tire_pair_forget ORDER BY id"):
        last[(code_a, code_b)] = (forgotten, at, author)
    return {pair: (at, author) for pair, (forgotten, at, author) in last.items() if forgotten}


def mark_not_pair(conn, code_a: str, code_b: str, apart: bool, at: str, author: str) -> bool:
    """The owner says two positions are not one tire (`apart`) or takes it back (tire_match): a row is added, nothing is changed nor
    deleted; no commit (the journal of actions goes into the same one). False: it is so already."""
    if code_b < code_a:
        code_a, code_b = code_b, code_a
    if ((code_a, code_b) in not_tire_pairs(conn)) == bool(apart):
        return False
    conn.execute("INSERT INTO tire_not_pair (code_a, code_b, apart, at, author) VALUES (?,?,?,?,?)",
                 (code_a, code_b, 1 if apart else 0, at, author))
    return True


def not_tire_pairs(conn) -> Dict[Tuple[str, str], Tuple[str, str]]:
    """{(code_a, code_b): (at, author)} of the two positions the owner said are not one tire (the last mark of a pair counts)."""
    last: Dict[Tuple[str, str], Tuple[int, str, str]] = {}
    for code_a, code_b, apart, at, author in conn.execute("SELECT code_a, code_b, apart, at, author FROM tire_not_pair ORDER BY id"):
        last[(code_a, code_b)] = (apart, at, author)
    return {pair: (at, author) for pair, (apart, at, author) in last.items() if apart}


def add_match_switch(conn, account_id: int, ad_id: str, from_code: str, to_code: str, at: str) -> None:
    """An ad of a pair went over to the code of another supplier (tire_match): rows are only added."""
    conn.execute("INSERT INTO tire_match_switch (account_id, ad_id, from_code, to_code, at) VALUES (?,?,?,?,?)",
                 (account_id, ad_id, from_code, to_code, at))
    conn.commit()


def last_match_switches(conn, account_id: int) -> Dict[str, Tuple[str, str, str]]:
    """{Id: (from code, to code, at)} of the last change of supplier of every ad of the account that had one (tire_match)."""
    out: Dict[str, Tuple[str, str, str]] = {}
    for ad_id, from_code, to_code, at in conn.execute(
            "SELECT ad_id, from_code, to_code, at FROM tire_match_switch WHERE account_id = ? ORDER BY at, id", (account_id,)):
        out[ad_id] = (from_code, to_code, at)
    return out


def upsert_brand_map(conn, brand_key: str, avito_brand: str) -> None:
    conn.execute("INSERT OR REPLACE INTO brand_map VALUES (?,?)", (brand_key, avito_brand))
    conn.execute("DELETE FROM app_state WHERE key = 'nav_pending_pairs'")
    conn.commit()


def load_brand_map(conn) -> Dict[str, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT brand_key, avito_brand FROM brand_map")}


def load_old_model_names(conn) -> Dict[Tuple[str, str], str]:
    """(Avito brand, Avito model) -> the former name of the model, for the description variable {old_model}."""
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT avito_brand, avito_model, old_name FROM old_model_name")}


def set_old_model_name(conn, avito_brand: str, avito_model: str, old_name: str, now: str, author: str, commit: bool = True) -> None:
    """Save the former name of an Avito model; an empty one removes it. The caller checks the brand, the model and the text
    (commit=False: the caller commits it together with its journal line)."""
    if old_name:
        conn.execute("INSERT OR REPLACE INTO old_model_name VALUES (?,?,?,?,?)", (avito_brand, avito_model, old_name, now, author))
    else:
        conn.execute("DELETE FROM old_model_name WHERE avito_brand = ? AND avito_model = ?", (avito_brand, avito_model))
    if commit:
        conn.commit()


def record_seen(conn, run_id: int, offers) -> None:
    for o in offers:
        conn.execute("INSERT OR IGNORE INTO seen_goods VALUES (?,?,?,?,?)",
                     (o.goods_id, o.brand_key, o.model_raw, o.name_orig or o.name, run_id))
        conn.execute("INSERT OR IGNORE INTO seen_brand VALUES (?,?)", (o.brand_key, run_id))
    conn.commit()


def last_run(conn):
    row = conn.execute(
        "SELECT id, started, dry_run, summary, account_id FROM run "
        "WHERE account_id IS NULL OR account_id = (SELECT MIN(id) FROM account) ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    return {"id": row[0], "started": row[1], "dry_run": bool(row[2]), "summary": json.loads(row[3]),
            "account_id": row[4]}


def new_positions(conn, run_id: int) -> dict:
    first = conn.execute("SELECT MIN(id) FROM run").fetchone()[0]
    goods = [
        {"goods_id": r[0], "brand_key": r[1], "model_raw": r[2], "name": r[3]}
        for r in conn.execute(
            "SELECT goods_id, brand_key, model_raw, name FROM seen_goods WHERE first_run = ? "
            "ORDER BY brand_key, name", (run_id,))
    ]
    brands = [r[0] for r in conn.execute(
        "SELECT brand_key FROM seen_brand WHERE first_run = ? ORDER BY brand_key", (run_id,))]
    return {"baseline": run_id == first, "goods": goods, "brands": brands}


NEW_MARKER_KEY = "new_seen_run"


def get_new_marker(conn) -> int:
    value = get_state(conn, NEW_MARKER_KEY)
    return int(value) if value and value.isdigit() else 0


def mark_new_seen(conn, run_id: int) -> None:
    set_state(conn, NEW_MARKER_KEY, str(int(run_id)))


def run_before(conn, started: str) -> int:
    """Id of the latest run that started before the given moment (0 when there is none)."""
    row = conn.execute("SELECT MAX(id) FROM run WHERE started < ?", (started,)).fetchone()
    return row[0] or 0


def new_since(conn, after_run: int) -> dict:
    """Goods and brands first seen after the given run, across all later runs; the very first run is only a baseline."""
    first = conn.execute("SELECT MIN(id) FROM run").fetchone()[0] or 0
    goods = [
        {"goods_id": r[0], "brand_key": r[1], "model_raw": r[2], "name": r[3], "seen_at": r[4]}
        for r in conn.execute(
            "SELECT g.goods_id, g.brand_key, g.model_raw, g.name, r.started FROM seen_goods g "
            "JOIN run r ON r.id = g.first_run WHERE g.first_run > ? AND g.first_run != ? "
            "ORDER BY g.first_run DESC, g.brand_key, g.name", (after_run, first))
    ]
    brands = [r[0] for r in conn.execute(
        "SELECT brand_key FROM seen_brand WHERE first_run > ? AND first_run != ? ORDER BY brand_key", (after_run, first))]
    return {"goods": goods, "brands": brands}


def count_new_since(conn, after_run: int) -> int:
    first = conn.execute("SELECT MIN(id) FROM run").fetchone()[0] or 0
    return conn.execute(
        "SELECT COUNT(*) FROM seen_goods WHERE first_run > ? AND first_run != ?", (after_run, first)).fetchone()[0]


def get_state(conn, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_state(conn, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (key, value))
    conn.commit()


def claim_state(conn, key: str, value: str, older_than: str) -> bool:
    """Writes value when the key is missing or its value is below older_than, in one statement: of two processes only one gets True."""
    cursor = conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value "
                          "WHERE app_state.value < ?", (key, value, older_than))
    conn.commit()
    return cursor.rowcount == 1


def _epoch_key(login) -> str:
    return "session_epoch" if not login else "session_epoch:%s" % login


def get_session_epoch(conn, login=None) -> int:
    """Sessions of one user end together; login None is the owner of the shared password."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (_epoch_key(login),)).fetchone()
    return int(row[0]) if row else 0


def bump_session_epoch(conn, login=None) -> int:
    epoch = get_session_epoch(conn, login) + 1
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (_epoch_key(login), str(epoch)))
    conn.commit()
    return epoch
