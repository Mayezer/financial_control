-- Lançamentos anteriores à V4 não possuem identidade de solicitação.
ALTER TABLE finance.transactions ADD COLUMN request_id uuid UNIQUE;
