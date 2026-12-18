-- 003_reader_no_jit.sql
-- JIT compilation cost ~25 ms of ~90 ms per headline_facts() call on this data
-- size and never paid back (measured 2026-11-26). Turn it off for this function only.
ALTER FUNCTION headline_facts(DATE, TEXT) SET jit = off;
