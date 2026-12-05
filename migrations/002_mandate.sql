create table if not exists mandate (
    id integer primary key check (id = 1),
    opened_at text not null,
    cash_toman double precision not null,
    initial_pure_grams double precision,
    initial_price double precision
);

create table if not exists marks (
    day text primary key,
    ts text not null,
    gram_wealth double precision not null,
    pure_grams double precision not null,
    cash double precision not null,
    price double precision,
    signal_action text
);
