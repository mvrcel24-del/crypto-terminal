CREATE TABLE simulation_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    quote_revision INTEGER NOT NULL CHECK (quote_revision >= 0),
    preview_sequence INTEGER NOT NULL CHECK (preview_sequence >= 0)
) STRICT;
INSERT INTO simulation_state VALUES (1, 0, 0);

CREATE TABLE portfolios (
    id INTEGER PRIMARY KEY CHECK (id > 0),
    name TEXT NOT NULL UNIQUE CHECK (name <> ''),
    created INTEGER NOT NULL,
    initial TEXT NOT NULL,
    cash TEXT NOT NULL,
    realized TEXT NOT NULL,
    fee TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 0)
) STRICT;

CREATE TABLE positions (
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
    pair TEXT NOT NULL,
    symbol TEXT NOT NULL,
    units TEXT NOT NULL,
    cost TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, pair)
) STRICT;

CREATE TABLE trades (
    id INTEGER PRIMARY KEY CHECK (id > 0),
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
    confirmation_id INTEGER NOT NULL UNIQUE CHECK (confirmation_id > 0),
    account_revision INTEGER NOT NULL CHECK (account_revision > 0),
    stamp INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    pair TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    units TEXT NOT NULL,
    price TEXT NOT NULL,
    fee TEXT NOT NULL,
    gross TEXT NOT NULL,
    commission TEXT NOT NULL,
    released TEXT NOT NULL,
    realized TEXT NOT NULL,
    cash_after TEXT NOT NULL,
    UNIQUE (portfolio_id, id)
) STRICT;

CREATE TABLE valuations (
    id INTEGER PRIMARY KEY CHECK (id > 0),
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
    stamp INTEGER NOT NULL,
    total TEXT,
    trade_id INTEGER UNIQUE,
    FOREIGN KEY (portfolio_id, trade_id) REFERENCES trades(portfolio_id, id)
) STRICT;
CREATE INDEX valuations_portfolio_id ON valuations(portfolio_id, id);
CREATE INDEX valuations_portfolio_time ON valuations(portfolio_id, stamp, id);

CREATE TABLE valuation_issues (
    valuation_id INTEGER NOT NULL REFERENCES valuations(id),
    pair TEXT NOT NULL,
    issue TEXT NOT NULL CHECK (issue IN ('MISSING', 'STALE')),
    PRIMARY KEY (valuation_id, pair)
) STRICT;
