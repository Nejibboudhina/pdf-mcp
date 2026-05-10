-- =============================================================================
-- DMC Supplier Contracting Schema (PostgreSQL 14+)
--
-- Reference data model for the contracting layer of a Destination Management
-- Company / tour operator system: suppliers, products, contracts, seasons,
-- rates, allotments, special offers, cancellation/child policies, markups.
--
-- Conventions:
--   * UUID primary keys (gen_random_uuid()), requires pgcrypto.
--   * All money stored as NUMERIC(12,2) in the contract currency.
--   * All currencies stored as ISO-4217 CHAR(3).
--   * Contracts are versioned via parent_contract_id + version_no; bookings
--     should snapshot the rate/policy IDs they were sold under.
--   * Soft-deletes are NOT used; status enums govern lifecycle.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS btree_gist;   -- for EXCLUDE constraints on date ranges

-- -----------------------------------------------------------------------------
-- ENUM TYPES
-- -----------------------------------------------------------------------------
CREATE TYPE supplier_type      AS ENUM ('HOTEL','TRANSFER','EXCURSION','GUIDE','RESTAURANT','TRANSPORT','CRUISE','RENTAL','OTHER');
CREATE TYPE product_type       AS ENUM ('ROOM','TRANSFER_ROUTE','TOUR','MEAL','VEHICLE','TICKET','PACKAGE','OTHER');
CREATE TYPE contract_type      AS ENUM ('FIT','GROUP','MICE','ALLOTMENT','FREESALE','ON_REQUEST');
CREATE TYPE contract_status    AS ENUM ('DRAFT','ACTIVE','EXPIRED','TERMINATED');
CREATE TYPE net_or_gross       AS ENUM ('NET','COMMISSIONABLE');
CREATE TYPE city_tax_handling  AS ENUM ('INCLUDED','EXCLUDED','PER_NIGHT_PER_PERSON','PER_NIGHT_PER_ROOM');
CREATE TYPE rate_type          AS ENUM ('PER_ROOM_PER_NIGHT','PER_PERSON_PER_NIGHT','PER_UNIT','PER_KM','PER_HOUR','PER_STAY');
CREATE TYPE occupancy_code     AS ENUM ('SGL','DBL','TPL','QUAD','QUINT','CHILD_WITH_2A','CHILD_WITH_1A','CHILD_ALONE','EXTRA_BED','INFANT');
CREATE TYPE board_basis        AS ENUM ('RO','BB','HB','FB','AI','UAI');
CREATE TYPE offer_type         AS ENUM ('EARLY_BIRD','LAST_MINUTE','LONG_STAY','FREE_NIGHTS','DISCOUNT_PCT','DISCOUNT_FIXED','HONEYMOON','REPEATER','UPGRADE');
CREATE TYPE charge_type_canc   AS ENUM ('PCT_OF_TOTAL','FIRST_NIGHT','FIXED','FREE');
CREATE TYPE child_pricing      AS ENUM ('FREE','PCT_OF_ADULT','FIXED','FULL');
CREATE TYPE supplement_charge  AS ENUM ('PER_PERSON_PER_NIGHT','PER_ROOM_PER_NIGHT','PER_STAY','PER_UNIT');
CREATE TYPE stop_sale_source   AS ENUM ('MANUAL','SUPPLIER_FEED','OVERSOLD');
CREATE TYPE markup_type        AS ENUM ('PCT','FIXED','REPLACE_NET');
CREATE TYPE markup_rounding    AS ENUM ('NONE','UP_5','UP_10','NEAREST_INT');

-- -----------------------------------------------------------------------------
-- 1. SUPPLIER & PRODUCTS
-- -----------------------------------------------------------------------------
CREATE TABLE supplier (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    type            supplier_type NOT NULL,
    country         CHAR(2) NOT NULL,            -- ISO 3166-1 alpha-2
    city            TEXT,
    currency        CHAR(3) NOT NULL,            -- ISO 4217
    timezone        TEXT,
    payment_terms   TEXT,
    contact         JSONB NOT NULL DEFAULT '{}'::jsonb,
    status          TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_supplier_country_city ON supplier (country, city);

CREATE TABLE supplier_product (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supplier_id     UUID NOT NULL REFERENCES supplier(id) ON DELETE RESTRICT,
    code            TEXT NOT NULL,
    name            TEXT NOT NULL,
    product_type    product_type NOT NULL,
    attributes      JSONB NOT NULL DEFAULT '{}'::jsonb,   -- room_type, max_occ, vehicle_pax, duration...
    status          TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (supplier_id, code)
);
CREATE INDEX idx_product_supplier_type ON supplier_product (supplier_id, product_type);

-- -----------------------------------------------------------------------------
-- 2. CONTRACT HEADER (versioned)
-- -----------------------------------------------------------------------------
CREATE TABLE contract (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supplier_id              UUID NOT NULL REFERENCES supplier(id) ON DELETE RESTRICT,
    code                     TEXT NOT NULL,
    name                     TEXT NOT NULL,
    contract_type            contract_type NOT NULL,
    currency                 CHAR(3) NOT NULL,
    valid_from               DATE NOT NULL,
    valid_to                 DATE NOT NULL,
    signed_date              DATE,
    signed_by                TEXT,
    net_or_gross             net_or_gross NOT NULL DEFAULT 'NET',
    default_commission_pct   NUMERIC(5,2) NOT NULL DEFAULT 0,
    payment_terms_days       INT,
    deposit_pct              NUMERIC(5,2),
    vat_pct                  NUMERIC(5,2) NOT NULL DEFAULT 0,
    city_tax_handling        city_tax_handling NOT NULL DEFAULT 'EXCLUDED',
    status                   contract_status NOT NULL DEFAULT 'DRAFT',
    parent_contract_id       UUID REFERENCES contract(id) ON DELETE SET NULL,
    version_no               INT NOT NULL DEFAULT 1,
    document_url             TEXT,
    notes                    TEXT,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (supplier_id, code, version_no),
    CHECK (valid_to >= valid_from)
);
CREATE INDEX idx_contract_supplier_status ON contract (supplier_id, status);
CREATE INDEX idx_contract_validity ON contract (valid_from, valid_to);

-- -----------------------------------------------------------------------------
-- 3. SEASONS
-- -----------------------------------------------------------------------------
CREATE TABLE season (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id  UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    start_date   DATE NOT NULL,
    end_date     DATE NOT NULL,
    priority     INT  NOT NULL DEFAULT 0,        -- higher wins on overlap
    CHECK (end_date >= start_date)
);
CREATE INDEX idx_season_contract_dates ON season (contract_id, start_date, end_date);

-- -----------------------------------------------------------------------------
-- 4. RATES
-- -----------------------------------------------------------------------------
CREATE TABLE rate (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id            UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    season_id              UUID NOT NULL REFERENCES season(id)   ON DELETE CASCADE,
    supplier_product_id    UUID NOT NULL REFERENCES supplier_product(id) ON DELETE CASCADE,
    rate_type              rate_type NOT NULL,
    occupancy              occupancy_code,                       -- NULL for non-accommodation
    board_basis            board_basis,                          -- NULL when N/A
    pax_min                INT,
    pax_max                INT,
    amount                 NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
    currency               CHAR(3) NOT NULL,
    min_nights             INT,
    max_nights             INT,
    min_lead_days          INT,
    max_lead_days          INT,
    applicable_days_mask   SMALLINT NOT NULL DEFAULT 127,        -- bit0=Mon..bit6=Sun, 127=all
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (pax_max IS NULL OR pax_min IS NULL OR pax_max >= pax_min),
    CHECK (max_nights IS NULL OR min_nights IS NULL OR max_nights >= min_nights)
);
CREATE INDEX idx_rate_lookup
    ON rate (supplier_product_id, season_id, occupancy, board_basis);
CREATE INDEX idx_rate_contract ON rate (contract_id);

-- -----------------------------------------------------------------------------
-- 5. SPECIAL OFFERS
-- -----------------------------------------------------------------------------
CREATE TABLE special_offer (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id   UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    offer_type    offer_type NOT NULL,
    stay_from     DATE NOT NULL,
    stay_to       DATE NOT NULL,
    book_from     DATE,
    book_to       DATE,
    conditions    JSONB NOT NULL DEFAULT '{}'::jsonb,            -- {min_nights:7, free_nights:1, lead_days:60}
    combinable    BOOLEAN NOT NULL DEFAULT FALSE,
    priority      INT NOT NULL DEFAULT 0,
    CHECK (stay_to >= stay_from),
    CHECK (book_to IS NULL OR book_from IS NULL OR book_to >= book_from)
);
CREATE INDEX idx_offer_contract_stay ON special_offer (contract_id, stay_from, stay_to);

-- products an offer applies to (empty = all products in contract)
CREATE TABLE special_offer_product (
    offer_id              UUID NOT NULL REFERENCES special_offer(id)    ON DELETE CASCADE,
    supplier_product_id   UUID NOT NULL REFERENCES supplier_product(id) ON DELETE CASCADE,
    PRIMARY KEY (offer_id, supplier_product_id)
);

-- -----------------------------------------------------------------------------
-- 6. ALLOTMENTS & STOP-SALE
-- -----------------------------------------------------------------------------
CREATE TABLE allotment (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id            UUID NOT NULL REFERENCES contract(id)         ON DELETE CASCADE,
    supplier_product_id    UUID NOT NULL REFERENCES supplier_product(id) ON DELETE CASCADE,
    date                   DATE NOT NULL,
    quantity               INT NOT NULL CHECK (quantity >= 0),
    sold                   INT NOT NULL DEFAULT 0 CHECK (sold >= 0),
    blocked                INT NOT NULL DEFAULT 0 CHECK (blocked >= 0),
    release_days           INT NOT NULL DEFAULT 0,                       -- auto-release N days before date
    UNIQUE (contract_id, supplier_product_id, date),
    CHECK (sold + blocked <= quantity)
);
CREATE INDEX idx_allotment_product_date ON allotment (supplier_product_id, date);

CREATE TABLE stop_sale (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supplier_product_id    UUID NOT NULL REFERENCES supplier_product(id) ON DELETE CASCADE,
    date_from              DATE NOT NULL,
    date_to                DATE NOT NULL,
    reason                 TEXT,
    source                 stop_sale_source NOT NULL DEFAULT 'MANUAL',
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (date_to >= date_from),
    EXCLUDE USING gist (
        supplier_product_id WITH =,
        daterange(date_from, date_to, '[]') WITH &&
    )
);

-- -----------------------------------------------------------------------------
-- 7. CANCELLATION & CHILD POLICIES
-- -----------------------------------------------------------------------------
CREATE TABLE cancellation_policy (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id  UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    name         TEXT NOT NULL
);

CREATE TABLE cancellation_rule (
    id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_id                   UUID NOT NULL REFERENCES cancellation_policy(id) ON DELETE CASCADE,
    days_before_arrival_from    INT NOT NULL,
    days_before_arrival_to      INT NOT NULL,
    charge_type                 charge_type_canc NOT NULL,
    charge_value                NUMERIC(12,2) NOT NULL DEFAULT 0,
    CHECK (days_before_arrival_to >= days_before_arrival_from)
);
CREATE INDEX idx_canc_rule_policy ON cancellation_rule (policy_id);

CREATE TABLE child_policy (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id           UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    age_from              INT NOT NULL,
    age_to                INT NOT NULL,
    pricing               child_pricing NOT NULL,
    value                 NUMERIC(12,2),                       -- pct or fixed depending on pricing
    requires_adults_min   INT NOT NULL DEFAULT 1,
    CHECK (age_to >= age_from)
);

-- -----------------------------------------------------------------------------
-- 8. SUPPLEMENTS
-- -----------------------------------------------------------------------------
CREATE TABLE supplement (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contract_id         UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    charge_type         supplement_charge NOT NULL,
    amount              NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
    mandatory           BOOLEAN NOT NULL DEFAULT FALSE,
    applies_to_dates    JSONB NOT NULL DEFAULT '{}'::jsonb     -- e.g. {"gala": ["2026-12-31"]}
);

-- -----------------------------------------------------------------------------
-- 9. MARKUP / AGENT PRICING
-- -----------------------------------------------------------------------------
-- Travel-agent (B2B) directory; minimal — extend with your CRM as needed.
CREATE TABLE agent (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    tier          TEXT,                                         -- e.g. PLATINUM/GOLD/SILVER
    market        CHAR(2),                                      -- ISO country
    currency      CHAR(3) NOT NULL,
    status        TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE markup_rule (
    id                         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                       TEXT NOT NULL,
    priority                   INT NOT NULL DEFAULT 0,         -- higher applied first
    -- selectors (NULL = wildcard)
    agent_id                   UUID REFERENCES agent(id)             ON DELETE CASCADE,
    agent_tier                 TEXT,
    market_country             CHAR(2),
    supplier_id                UUID REFERENCES supplier(id)          ON DELETE CASCADE,
    product_type               product_type,
    contract_id                UUID REFERENCES contract(id)          ON DELETE CASCADE,
    date_from                  DATE,
    date_to                    DATE,
    -- action
    markup_type                markup_type NOT NULL,
    markup_value               NUMERIC(12,4) NOT NULL,
    rounding                   markup_rounding NOT NULL DEFAULT 'NONE',
    combinable_with_commission BOOLEAN NOT NULL DEFAULT TRUE,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (date_to IS NULL OR date_from IS NULL OR date_to >= date_from)
);
CREATE INDEX idx_markup_selectors
    ON markup_rule (agent_id, supplier_id, product_type, contract_id, priority DESC);

-- -----------------------------------------------------------------------------
-- 10. OPTIONAL: FLAT RATE CACHE (denormalized for hot lookups)
-- -----------------------------------------------------------------------------
-- One row per (product, date, occupancy, board) — recompute when contract or
-- season changes. Mirrors the openratecache pattern.
CREATE TABLE rate_cache (
    supplier_product_id    UUID NOT NULL REFERENCES supplier_product(id) ON DELETE CASCADE,
    date                   DATE NOT NULL,
    occupancy              occupancy_code NOT NULL,
    board_basis            board_basis NOT NULL,
    rate_id                UUID NOT NULL REFERENCES rate(id) ON DELETE CASCADE,
    contract_id            UUID NOT NULL REFERENCES contract(id) ON DELETE CASCADE,
    amount                 NUMERIC(12,2) NOT NULL,
    currency               CHAR(3) NOT NULL,
    PRIMARY KEY (supplier_product_id, date, occupancy, board_basis)
);

-- -----------------------------------------------------------------------------
-- 11. UPDATED-AT TRIGGER (lightweight)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at := NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_supplier_updated         BEFORE UPDATE ON supplier         FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_supplier_product_updated BEFORE UPDATE ON supplier_product FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_contract_updated         BEFORE UPDATE ON contract         FOR EACH ROW EXECUTE FUNCTION set_updated_at();
