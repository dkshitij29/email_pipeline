CREATE TABLE IF NOT EXISTS raw_emails (
    id TEXT PRIMARY KEY,
    thread_id TEXT,
    subject TEXT,
    from_address TEXT,
    to_address TEXT,
    cc TEXT,
    date TIMESTAMPTZ,
    snippet TEXT,
    is_unread BOOLEAN DEFAULT FALSE,
    is_starred BOOLEAN DEFAULT FALSE,
    labels TEXT[] DEFAULT '{}',
    message_count INTEGER DEFAULT 1,
    extracted_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS classified_emails (
    email_id TEXT PRIMARY KEY REFERENCES raw_emails(id),
    category TEXT NOT NULL,
    company TEXT,
    role TEXT,
    confidence REAL,
    is_prefiltered BOOLEAN DEFAULT FALSE,
    classified_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS applications (
    id SERIAL PRIMARY KEY,
    company TEXT NOT NULL,
    role TEXT,
    current_status TEXT DEFAULT 'applied',
    first_contact_date TIMESTAMPTZ,
    latest_update_date TIMESTAMPTZ,
    email_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(company, role)
);

CREATE TABLE IF NOT EXISTS application_emails (
    id SERIAL PRIMARY KEY,
    application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
    email_id TEXT REFERENCES raw_emails(id) ON DELETE CASCADE,
    category TEXT,
    UNIQUE(application_id, email_id)
);

CREATE INDEX IF NOT EXISTS idx_classified_category ON classified_emails(category);
CREATE INDEX IF NOT EXISTS idx_classified_company ON classified_emails(company);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(current_status);
CREATE INDEX IF NOT EXISTS idx_applications_company ON applications(company);
CREATE INDEX IF NOT EXISTS idx_raw_emails_date ON raw_emails(date);
CREATE INDEX IF NOT EXISTS idx_raw_emails_thread ON raw_emails(thread_id);
