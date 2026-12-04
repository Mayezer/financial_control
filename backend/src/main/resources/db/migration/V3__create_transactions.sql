CREATE TABLE finance.transactions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    type text NOT NULL CHECK (type IN ('INCOME', 'EXPENSE')),
    amount numeric NOT NULL CHECK (amount > 0 AND amount <> 'Infinity'::numeric AND scale(amount) <= 2),
    category_id bigint NOT NULL REFERENCES finance.categories(id),
    movement_date date NOT NULL,
    description text NOT NULL DEFAULT ''
);
