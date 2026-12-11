CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    login TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('organizer','volunteer')),
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    task TEXT NOT NULL CHECK(task IN ('guests','setup','logistics')),
    place TEXT NOT NULL CHECK(place IN ('indoor','outdoor')),
    starts TEXT NOT NULL,
    ends TEXT NOT NULL CHECK(ends > starts),
    capacity INTEGER NOT NULL CHECK(capacity BETWEEN 1 AND 100)
);
CREATE TABLE IF NOT EXISTS registrations (
    user_id INTEGER REFERENCES users(id) NOT NULL,
    shift_id INTEGER REFERENCES shifts(id) NOT NULL,
    PRIMARY KEY (user_id, shift_id)
);
CREATE INDEX IF NOT EXISTS registration_shift ON registrations(shift_id);
