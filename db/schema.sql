-- =============================================================================
-- Нормализованная схема PostgreSQL (1НФ -> 2НФ -> 3НФ / BCNF)
-- =============================================================================
-- Этапы нормализации исходной плоской таблицы продаж (19 колонок):
--   1НФ: атомарные значения (дата/время выделены из «Регистратор», дробные
--        числа приведены к NUMERIC, уникальность (document_id, product_id) в чеке).
--   2НФ: устранена частичная зависимость — заголовки чеков (sales_documents)
--        отделены от строк чеков (sales_items), атрибуты товара вынесены в products.
--   3НФ / BCNF: устранены транзитивные зависимости и текстовое дублирование:
--        - Базы-источники         -> source_bases
--        - Бренды                 -> brands
--        - Категории товаров      -> product_categories
--        - Сегменты клиентов      -> partner_segments
--        - Филиалы/подразделения  -> departments
--        - Организации / Менеджеры / Клиенты -> отдельные справочники
--        - Удалены вычисляемые и искусственные поля (год документа, итого по чеку,
--          проданный литраж) — все показатели считаются строго по фактам продаж.
-- =============================================================================

CREATE TABLE IF NOT EXISTS source_bases (
    id         BIGSERIAL PRIMARY KEY,
    code       VARCHAR(64) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS organizations (
    id             BIGSERIAL PRIMARY KEY,
    external_id    INTEGER NOT NULL UNIQUE,
    code           VARCHAR(64) NOT NULL,
    source_base_id BIGINT NOT NULL REFERENCES source_bases(id) ON DELETE RESTRICT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS departments (
    id         BIGSERIAL PRIMARY KEY,
    name       VARCHAR(160) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS managers (
    id          BIGSERIAL PRIMARY KEY,
    external_id INTEGER NOT NULL UNIQUE,
    code        VARCHAR(64) NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS partner_segments (
    id         BIGSERIAL PRIMARY KEY,
    name       VARCHAR(120) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS clients (
    id          BIGSERIAL PRIMARY KEY,
    external_id INTEGER NOT NULL UNIQUE,
    code        VARCHAR(64) NOT NULL,
    segment_id  BIGINT NOT NULL REFERENCES partner_segments(id) ON DELETE RESTRICT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS brands (
    id         BIGSERIAL PRIMARY KEY,
    name       VARCHAR(120) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS product_categories (
    id         BIGSERIAL PRIMARY KEY,
    name       VARCHAR(160) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS products (
    id            BIGSERIAL PRIMARY KEY,
    sku           VARCHAR(80) NOT NULL UNIQUE,
    brand_id      BIGINT NOT NULL REFERENCES brands(id) ON DELETE RESTRICT,
    category_id   BIGINT NOT NULL REFERENCES product_categories(id) ON DELETE RESTRICT,
    name          VARCHAR(320) NOT NULL,
    volume_liters NUMERIC(10, 3) NOT NULL DEFAULT 0 CHECK (volume_liters >= 0),
    shelf_price   NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (shelf_price >= 0),
    is_service    BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sales_documents (
    id              BIGSERIAL PRIMARY KEY,
    doc_number      VARCHAR(64) NOT NULL UNIQUE,
    registrator     VARCHAR(255) NOT NULL DEFAULT '',
    doc_datetime    TIMESTAMPTZ NOT NULL,
    organization_id BIGINT NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    department_id   BIGINT NOT NULL REFERENCES departments(id) ON DELETE RESTRICT,
    manager_id      BIGINT NOT NULL REFERENCES managers(id) ON DELETE RESTRICT,
    client_id       BIGINT NOT NULL REFERENCES clients(id) ON DELETE RESTRICT,
    status          VARCHAR(32) NOT NULL DEFAULT 'posted' CHECK (status IN ('posted', 'draft', 'cancelled')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sales_items (
    id          BIGSERIAL PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES sales_documents(id) ON DELETE CASCADE,
    product_id  BIGINT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    qty         NUMERIC(12, 3) NOT NULL CHECK (qty > 0),
    unit_price  NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
    line_total  NUMERIC(14, 2) GENERATED ALWAYS AS (ROUND(qty * unit_price, 2)) STORED,
    CONSTRAINT uq_sales_items_doc_product UNIQUE (document_id, product_id)
);

CREATE TABLE IF NOT EXISTS import_logs (
    id                BIGSERIAL PRIMARY KEY,
    source_name       VARCHAR(255) NOT NULL,
    source_type       VARCHAR(32) NOT NULL DEFAULT 'csv',
    rows_total        INTEGER NOT NULL DEFAULT 0 CHECK (rows_total >= 0),
    documents_created INTEGER NOT NULL DEFAULT 0 CHECK (documents_created >= 0),
    documents_skipped INTEGER NOT NULL DEFAULT 0 CHECK (documents_skipped >= 0),
    items_created     INTEGER NOT NULL DEFAULT 0 CHECK (items_created >= 0),
    warnings_count    INTEGER NOT NULL DEFAULT 0 CHECK (warnings_count >= 0),
    warnings_json     JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Индексы под фильтры и аналитические агрегации
CREATE INDEX IF NOT EXISTS idx_org_source_base          ON organizations (source_base_id);
CREATE INDEX IF NOT EXISTS idx_clients_segment          ON clients (segment_id);
CREATE INDEX IF NOT EXISTS idx_products_brand_cat       ON products (brand_id, category_id);
CREATE INDEX IF NOT EXISTS idx_sales_docs_dt_dept       ON sales_documents (doc_datetime DESC, department_id);
CREATE INDEX IF NOT EXISTS idx_sales_docs_mgr_dt        ON sales_documents (manager_id, doc_datetime DESC);
CREATE INDEX IF NOT EXISTS idx_sales_docs_client        ON sales_documents (client_id);
CREATE INDEX IF NOT EXISTS idx_sales_items_product_doc  ON sales_items (product_id, document_id);

-- Представление продаж по документам
CREATE OR REPLACE VIEW v_sales_documents_totals AS
SELECT
    d.id,
    d.doc_number,
    d.doc_datetime,
    dep.name AS department_name,
    m.code   AS manager_code,
    c.code   AS client_code,
    ps.name  AS segment_name,
    COUNT(si.id)                               AS items_count,
    COALESCE(SUM(si.qty * si.unit_price), 0)   AS total_amount,
    COALESCE(SUM(si.qty * p.volume_liters), 0) AS total_liters
FROM sales_documents d
JOIN departments dep      ON dep.id = d.department_id
JOIN managers m           ON m.id = d.manager_id
JOIN clients c            ON c.id = d.client_id
JOIN partner_segments ps  ON ps.id = c.segment_id
LEFT JOIN sales_items si  ON si.document_id = d.id
LEFT JOIN products p      ON p.id = si.product_id
GROUP BY d.id, dep.name, m.code, c.code, ps.name;

-- Представление статистики продаж по номенклатуре
CREATE OR REPLACE VIEW v_product_sales_stats AS
SELECT
    p.id,
    p.sku,
    p.name,
    b.name  AS brand_name,
    pc.name AS category_name,
    p.volume_liters,
    p.shelf_price,
    COUNT(DISTINCT si.document_id)             AS docs_count,
    COALESCE(SUM(si.qty), 0)                   AS sold_qty,
    COALESCE(SUM(si.qty * p.volume_liters), 0) AS sold_liters,
    COALESCE(SUM(si.qty * si.unit_price), 0)   AS total_revenue
FROM products p
JOIN brands b             ON b.id = p.brand_id
JOIN product_categories pc ON pc.id = p.category_id
LEFT JOIN sales_items si  ON si.product_id = p.id
GROUP BY p.id, b.name, pc.name;
