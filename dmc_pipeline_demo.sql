-- =============================================================================
-- DMC Supplier Contracting — Full Pipeline Demo
--
-- Loads sample data (one hotel, one contract, four seasons, rates, an offer,
-- allotments, policies, an agent, markup rules) and defines a quote-resolution
-- function that walks the full pricing pipeline:
--
--     night → season (priority) → rate → stop-sale/allotment → special offer
--                  → supplements → markup → gross
--
-- Prereq: dmc_supplier_contracting_schema.sql must be loaded first.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- SEED DATA
-- -----------------------------------------------------------------------------

-- Supplier: a hotel in Bali (USD net rates)
INSERT INTO supplier (id, code, name, type, country, city, currency, timezone)
VALUES (
  '11111111-1111-1111-1111-111111111111',
  'HTL-BALI-001', 'Padma Resort Ubud', 'HOTEL', 'ID', 'Ubud', 'USD', 'Asia/Makassar'
);

-- Product: deluxe pool villa
INSERT INTO supplier_product (id, supplier_id, code, name, product_type, attributes)
VALUES (
  '22222222-2222-2222-2222-222222222222',
  '11111111-1111-1111-1111-111111111111',
  'DLX-RM', 'Deluxe Pool Villa', 'ROOM',
  '{"max_occupancy": 3, "view": "pool", "size_sqm": 65}'::jsonb
);

-- Contract for the 2026 season
INSERT INTO contract (
  id, supplier_id, code, name, contract_type, currency,
  valid_from, valid_to, signed_date, signed_by, net_or_gross,
  default_commission_pct, payment_terms_days, vat_pct, status, version_no
) VALUES (
  '33333333-3333-3333-3333-333333333333',
  '11111111-1111-1111-1111-111111111111',
  'CTR-PADMA-2026', 'Padma Ubud — DMC Net Rates 2026', 'ALLOTMENT', 'USD',
  '2026-01-01', '2026-12-31', '2025-11-15', 'ops@dmc.example', 'NET',
  0, 30, 11.0, 'ACTIVE', 1
);

-- Seasons (Easter overrides High via priority; Peak/Xmas overrides everything)
INSERT INTO season (id, contract_id, name, start_date, end_date, priority) VALUES
  ('44444444-0001-0000-0000-000000000000', '33333333-3333-3333-3333-333333333333', 'Low Season',  '2026-01-10', '2026-03-31',  10),
  ('44444444-0002-0000-0000-000000000000', '33333333-3333-3333-3333-333333333333', 'High Season', '2026-04-01', '2026-10-31',  20),
  ('44444444-0003-0000-0000-000000000000', '33333333-3333-3333-3333-333333333333', 'Easter',      '2026-04-03', '2026-04-12',  50),
  ('44444444-0004-0000-0000-000000000000', '33333333-3333-3333-3333-333333333333', 'Peak/Xmas',   '2026-12-20', '2026-12-31', 100);

-- Rates: DBL occupancy, BB and HB
INSERT INTO rate (contract_id, season_id, supplier_product_id, rate_type, occupancy, board_basis, amount, currency) VALUES
  ('33333333-3333-3333-3333-333333333333', '44444444-0001-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'BB', 180.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0001-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'HB', 230.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0002-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'BB', 260.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0002-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'HB', 320.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0003-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'BB', 340.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0003-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'HB', 410.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0004-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'BB', 480.00, 'USD'),
  ('33333333-3333-3333-3333-333333333333', '44444444-0004-0000-0000-000000000000', '22222222-2222-2222-2222-222222222222', 'PER_ROOM_PER_NIGHT', 'DBL', 'HB', 560.00, 'USD');

-- Special offer: 15% off when booked 60+ days in advance for High Season stays
INSERT INTO special_offer (
  id, contract_id, name, offer_type, stay_from, stay_to, book_from, book_to,
  conditions, combinable, priority
) VALUES (
  '55555555-5555-5555-5555-555555555555',
  '33333333-3333-3333-3333-333333333333',
  'Early Bird 60D', 'EARLY_BIRD',
  '2026-04-01', '2026-10-31',
  '2025-10-01', '2026-08-31',
  '{"min_lead_days": 60, "discount_pct": 15, "min_nights": 3}'::jsonb,
  FALSE, 10
);

-- Allotment: 10 villas/night for July
INSERT INTO allotment (contract_id, supplier_product_id, date, quantity, sold, blocked, release_days)
SELECT
  '33333333-3333-3333-3333-333333333333',
  '22222222-2222-2222-2222-222222222222',
  d::DATE, 10, 0, 0, 14
FROM generate_series('2026-07-01'::DATE, '2026-07-31'::DATE, '1 day'::INTERVAL) d;

-- Cancellation policy
INSERT INTO cancellation_policy (id, contract_id, name)
VALUES ('66666666-6666-6666-6666-666666666666', '33333333-3333-3333-3333-333333333333', 'Standard FIT');

INSERT INTO cancellation_rule (policy_id, days_before_arrival_from, days_before_arrival_to, charge_type, charge_value) VALUES
  ('66666666-6666-6666-6666-666666666666', 31, 9999, 'FREE',         0),
  ('66666666-6666-6666-6666-666666666666', 15, 30,   'PCT_OF_TOTAL', 30),
  ('66666666-6666-6666-6666-666666666666',  8, 14,   'PCT_OF_TOTAL', 50),
  ('66666666-6666-6666-6666-666666666666',  0,  7,   'PCT_OF_TOTAL', 100);

-- Child policy (free 0-2, 50% 3-11, 75% 12-17)
INSERT INTO child_policy (contract_id, age_from, age_to, pricing, value, requires_adults_min) VALUES
  ('33333333-3333-3333-3333-333333333333',  0,  2, 'FREE',         0,    1),
  ('33333333-3333-3333-3333-333333333333',  3, 11, 'PCT_OF_ADULT', 50,   2),
  ('33333333-3333-3333-3333-333333333333', 12, 17, 'PCT_OF_ADULT', 75,   1);

-- Mandatory NYE gala dinner supplement
INSERT INTO supplement (contract_id, name, charge_type, amount, mandatory, applies_to_dates) VALUES
  ('33333333-3333-3333-3333-333333333333', 'NYE Gala Dinner', 'PER_PERSON_PER_NIGHT', 120.00, TRUE,
   '{"dates":["2026-12-31"]}'::jsonb);

-- Agent + markup rules
INSERT INTO agent (id, code, name, tier, market, currency)
VALUES ('77777777-7777-7777-7777-777777777777', 'AGT-EU-PLAT', 'Wanderlust Travel GmbH', 'PLATINUM', 'DE', 'EUR');

INSERT INTO markup_rule (
  name, priority, agent_tier, market_country, supplier_id, product_type,
  markup_type, markup_value, rounding, combinable_with_commission
) VALUES
  ('Platinum DE Hotels', 100, 'PLATINUM', 'DE',
   '11111111-1111-1111-1111-111111111111', 'ROOM', 'PCT', 18.00, 'NEAREST_INT', TRUE),
  ('Default Hotel Markup', 0, NULL, NULL,
   NULL, 'ROOM', 'PCT', 25.00, 'NEAREST_INT', TRUE);

COMMIT;

-- -----------------------------------------------------------------------------
-- QUOTE RESOLUTION FUNCTION
-- -----------------------------------------------------------------------------
-- Returns a per-night breakdown showing every step of the pipeline, so a UI
-- can render either the line items or just SUM(gross) for a total.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION resolve_quote(
    p_agent_id     UUID,
    p_product_id   UUID,
    p_check_in     DATE,
    p_check_out    DATE,
    p_occupancy    occupancy_code,
    p_board        board_basis,
    p_adults       INT,
    p_children     INT  DEFAULT 0,
    p_book_date    DATE DEFAULT CURRENT_DATE
) RETURNS TABLE (
    night             DATE,
    season_name       TEXT,
    base_rate         NUMERIC,
    offer_applied     TEXT,
    offer_discount    NUMERIC,
    net_after_offer   NUMERIC,
    supplement_total  NUMERIC,
    markup_rule_name  TEXT,
    markup_pct        NUMERIC,
    gross             NUMERIC,
    currency          CHAR(3),
    available         BOOLEAN,
    notes             TEXT
) LANGUAGE plpgsql STABLE AS $$
BEGIN
    RETURN QUERY
    WITH nights AS (
        SELECT g::DATE AS d
        FROM generate_series(p_check_in, p_check_out - 1, '1 day'::INTERVAL) g
    ),
    -- For each night, choose the highest-priority season covering it
    night_season AS (
        SELECT n.d, s.id AS season_id, s.name AS season_name, s.contract_id, s.priority,
               ROW_NUMBER() OVER (PARTITION BY n.d ORDER BY s.priority DESC) AS rn
        FROM nights n
        JOIN season s   ON n.d BETWEEN s.start_date AND s.end_date
        JOIN contract c ON c.id = s.contract_id
        WHERE c.status = 'ACTIVE'
          AND n.d BETWEEN c.valid_from AND c.valid_to
          AND EXISTS (
              SELECT 1 FROM rate r
              WHERE r.season_id           = s.id
                AND r.supplier_product_id = p_product_id
                AND r.occupancy           = p_occupancy
                AND r.board_basis         = p_board
          )
    ),
    night_rate AS (
        SELECT ns.d, ns.season_name, ns.contract_id,
               r.amount, r.currency, r.id AS rate_id
        FROM night_season ns
        JOIN rate r ON r.season_id           = ns.season_id
                   AND r.supplier_product_id = p_product_id
                   AND r.occupancy           = p_occupancy
                   AND r.board_basis         = p_board
        WHERE ns.rn = 1
    ),
    -- Stop-sale and allotment availability per night
    night_avail AS (
        SELECT
            nr.d,
            NOT EXISTS (
                SELECT 1 FROM stop_sale ss
                WHERE ss.supplier_product_id = p_product_id
                  AND nr.d BETWEEN ss.date_from AND ss.date_to
            ) AS no_stop_sale,
            COALESCE(
                (SELECT (a.quantity - a.sold - a.blocked) > 0
                   FROM allotment a
                  WHERE a.supplier_product_id = p_product_id
                    AND a.date = nr.d
                  LIMIT 1),
                TRUE  -- no allotment row → treat as freesale
            ) AS has_inventory
        FROM night_rate nr
    ),
    -- Pick best applicable special offer for the whole stay
    chosen_offer AS (
        SELECT so.id, so.name, so.conditions, so.priority
        FROM special_offer so
        WHERE so.contract_id = (SELECT contract_id FROM night_rate LIMIT 1)
          AND p_check_in        >= so.stay_from
          AND p_check_out - 1   <= so.stay_to
          AND (so.book_from IS NULL OR p_book_date >= so.book_from)
          AND (so.book_to   IS NULL OR p_book_date <= so.book_to)
          AND (NOT (so.conditions ? 'min_lead_days')
               OR (p_check_in - p_book_date) >= (so.conditions->>'min_lead_days')::INT)
          AND (NOT (so.conditions ? 'min_nights')
               OR (p_check_out - p_check_in) >= (so.conditions->>'min_nights')::INT)
        ORDER BY so.priority DESC
        LIMIT 1
    ),
    -- Mandatory supplements per night (date-targeted)
    night_supp AS (
        SELECT nr.d,
               COALESCE(SUM(
                   CASE sup.charge_type
                       WHEN 'PER_PERSON_PER_NIGHT' THEN sup.amount * (p_adults + p_children)
                       WHEN 'PER_ROOM_PER_NIGHT'   THEN sup.amount
                       ELSE 0
                   END
               ), 0) AS supp_total
        FROM night_rate nr
        LEFT JOIN supplement sup
               ON sup.contract_id = nr.contract_id
              AND sup.mandatory = TRUE
              AND (
                  NOT (sup.applies_to_dates ? 'dates')
                  OR sup.applies_to_dates->'dates' @> to_jsonb(nr.d::TEXT)
              )
        GROUP BY nr.d
    ),
    -- Highest-priority matching markup rule
    chosen_markup AS (
        SELECT mr.name, mr.markup_type, mr.markup_value, mr.rounding, mr.priority
        FROM markup_rule mr
        LEFT JOIN agent a ON a.id = p_agent_id
        WHERE (mr.agent_id       IS NULL OR mr.agent_id       = p_agent_id)
          AND (mr.agent_tier     IS NULL OR mr.agent_tier     = a.tier)
          AND (mr.market_country IS NULL OR mr.market_country = a.market)
          AND (mr.product_type   IS NULL OR mr.product_type   =
               (SELECT product_type FROM supplier_product WHERE id = p_product_id))
          AND (mr.supplier_id    IS NULL OR mr.supplier_id    =
               (SELECT supplier_id  FROM supplier_product WHERE id = p_product_id))
          AND (mr.date_from      IS NULL OR p_check_in >= mr.date_from)
          AND (mr.date_to        IS NULL OR p_check_in <= mr.date_to)
        ORDER BY mr.priority DESC
        LIMIT 1
    )
    SELECT
        nr.d                                                         AS night,
        nr.season_name,
        nr.amount                                                    AS base_rate,
        co.name                                                      AS offer_applied,
        COALESCE(
            CASE WHEN co.conditions ? 'discount_pct'
                 THEN ROUND(nr.amount * (co.conditions->>'discount_pct')::NUMERIC / 100, 2)
                 ELSE 0
            END, 0)                                                  AS offer_discount,
        nr.amount - COALESCE(
            CASE WHEN co.conditions ? 'discount_pct'
                 THEN ROUND(nr.amount * (co.conditions->>'discount_pct')::NUMERIC / 100, 2)
                 ELSE 0
            END, 0)                                                  AS net_after_offer,
        ns.supp_total                                                AS supplement_total,
        cm.name                                                      AS markup_rule_name,
        cm.markup_value                                              AS markup_pct,
        ROUND(
            (nr.amount
             - COALESCE(CASE WHEN co.conditions ? 'discount_pct'
                             THEN nr.amount * (co.conditions->>'discount_pct')::NUMERIC / 100
                             ELSE 0 END, 0)
             + ns.supp_total
            ) * (1 + COALESCE(cm.markup_value, 0) / 100),
        2)                                                           AS gross,
        nr.currency,
        (na.no_stop_sale AND na.has_inventory)                       AS available,
        CASE
            WHEN NOT na.no_stop_sale  THEN 'STOP_SALE'
            WHEN NOT na.has_inventory THEN 'NO_ALLOTMENT'
            ELSE NULL
        END                                                          AS notes
    FROM night_rate nr
    JOIN night_avail na ON na.d = nr.d
    LEFT JOIN night_supp    ns ON ns.d = nr.d
    LEFT JOIN chosen_offer  co ON TRUE
    LEFT JOIN chosen_markup cm ON TRUE
    ORDER BY nr.d;
END;
$$;

-- -----------------------------------------------------------------------------
-- EXAMPLE QUERIES
-- -----------------------------------------------------------------------------

-- Example 1: 3 nights in Low Season (March), booked late — no offer applies
SELECT * FROM resolve_quote(
    p_agent_id   := '77777777-7777-7777-7777-777777777777',
    p_product_id := '22222222-2222-2222-2222-222222222222',
    p_check_in   := '2026-03-15',
    p_check_out  := '2026-03-18',
    p_occupancy  := 'DBL',
    p_board      := 'BB',
    p_adults     := 2,
    p_children   := 0,
    p_book_date  := '2026-03-01'
);

-- Example 2: 5 nights in July (High Season), booked 90 days out → Early Bird 15% off
SELECT * FROM resolve_quote(
    p_agent_id   := '77777777-7777-7777-7777-777777777777',
    p_product_id := '22222222-2222-2222-2222-222222222222',
    p_check_in   := '2026-07-10',
    p_check_out  := '2026-07-15',
    p_occupancy  := 'DBL',
    p_board      := 'HB',
    p_adults     := 2,
    p_children   := 1,
    p_book_date  := '2026-04-01'
);

-- Example 3: 5 nights spanning Easter (Apr 6 → Apr 11) — Easter season overrides High
SELECT * FROM resolve_quote(
    p_agent_id   := '77777777-7777-7777-7777-777777777777',
    p_product_id := '22222222-2222-2222-2222-222222222222',
    p_check_in   := '2026-04-06',
    p_check_out  := '2026-04-11',
    p_occupancy  := 'DBL',
    p_board      := 'BB',
    p_adults     := 2,
    p_book_date  := '2026-01-15'
);

-- Example 4: 3 nights over NYE — mandatory gala supplement on Dec 31
SELECT * FROM resolve_quote(
    p_agent_id   := '77777777-7777-7777-7777-777777777777',
    p_product_id := '22222222-2222-2222-2222-222222222222',
    p_check_in   := '2026-12-30',
    p_check_out  := '2027-01-02',
    p_occupancy  := 'DBL',
    p_board      := 'HB',
    p_adults     := 2,
    p_book_date  := '2026-09-01'
);

-- Total summary view (what you'd return to the booking UI)
SELECT
    MIN(night)                                  AS check_in,
    MAX(night) + 1                              AS check_out,
    COUNT(*)                                    AS nights,
    bool_and(available)                         AS bookable,
    SUM(base_rate)                              AS total_rack,
    SUM(offer_discount)                         AS total_discount,
    SUM(net_after_offer + supplement_total)     AS total_net,
    SUM(gross)                                  AS total_gross,
    MAX(currency)                               AS currency
FROM resolve_quote(
    '77777777-7777-7777-7777-777777777777',
    '22222222-2222-2222-2222-222222222222',
    '2026-07-10', '2026-07-15', 'DBL', 'HB', 2, 1, '2026-04-01'
);
