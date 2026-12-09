
-- Tender definitions and evaluation requirements
CREATE TABLE IF NOT EXISTS Tenders (
    tender_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'OPEN',
    requirements_json TEXT,
    criteria_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    opens_on TEXT,
    closes_on TEXT,
    notes TEXT
);

-- Supplier master data
CREATE TABLE IF NOT EXISTS Suppliers (
    supplier_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    website TEXT,
    product_categories TEXT,
    notes TEXT,
    contact_name TEXT
);

-- Offers submitted by suppliers
CREATE TABLE IF NOT EXISTS Offers (
    offer_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tender_id TEXT NOT NULL,
    supplier_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'NEW',
    submitted_at TEXT,
    amount_minor INTEGER CHECK (amount_minor >= 0),
    currency TEXT CHECK (currency GLOB '[A-Z][A-Z][A-Z]'),
    delivery_days INTEGER CHECK (delivery_days >= 0),
    warranty_months INTEGER CHECK (warranty_months >= 0),
    extra_json TEXT CHECK (json_valid(extra_json)),
    notes TEXT,
    FOREIGN KEY (tender_id) REFERENCES Tenders(tender_id),
    FOREIGN KEY (supplier_id) REFERENCES Suppliers(supplier_id)
);

-- PDF files associated with offers
CREATE TABLE IF NOT EXISTS OfferDocuments (
    document_id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
    document_type TEXT,
    sha256 TEXT CHECK (length(sha256) = 64),
    FOREIGN KEY (offer_id) REFERENCES Offers(offer_id)
);

-- Detailed evaluation of individual criteria
CREATE TABLE IF NOT EXISTS OfferEvaluations (
    evaluation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id INTEGER NOT NULL,
    criterion_name TEXT NOT NULL,
    score REAL,
    max_score REAL,
    justification TEXT,
    source_document_id INTEGER,
    source_page INTEGER,
    evaluated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (offer_id) REFERENCES Offers(offer_id),
    FOREIGN KEY (source_document_id)
        REFERENCES OfferDocuments(document_id)
);

-- Final summaries and rankings
CREATE TABLE IF NOT EXISTS OfferSummaries (
    summary_id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id INTEGER NOT NULL,
    evaluation_version INTEGER NOT NULL DEFAULT 1,
    total_score REAL,
    strengths TEXT,
    weaknesses TEXT,
    risks TEXT,
    recommendation TEXT,
    criteria_snapshot TEXT,
    evaluated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (offer_id) REFERENCES Offers(offer_id),
    UNIQUE (offer_id, evaluation_version)
);

-- Index common lookups and prevent duplicate document imports
CREATE UNIQUE INDEX offer_documents_sha256 ON OfferDocuments(sha256) WHERE sha256 IS NOT NULL;
CREATE INDEX offers_tender_supplier ON Offers(tender_id, supplier_id);
CREATE INDEX documents_offer ON OfferDocuments(offer_id);
CREATE INDEX evaluations_offer ON OfferEvaluations(offer_id);
