CREATE TABLE finance.categories (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (name !~ '^[[:space:] ]*$')
);
