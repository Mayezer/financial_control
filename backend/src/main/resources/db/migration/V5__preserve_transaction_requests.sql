-- Recibos imutáveis de criação: sem vínculo destrutivo com o lançamento ou a categoria.
CREATE TABLE finance.transaction_requests (
    request_id uuid PRIMARY KEY,
    id bigint,
    type text NOT NULL,
    amount numeric NOT NULL,
    category_id bigint NOT NULL,
    movement_date date NOT NULL,
    description text NOT NULL
);

INSERT INTO finance.transaction_requests (request_id, id, type, amount, category_id, movement_date, description)
SELECT request_id, id, type, amount, category_id, movement_date, description
FROM finance.transactions WHERE request_id IS NOT NULL;
