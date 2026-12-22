-- Who is calling, as listed when the call was let in (calls.caller has the number).
ALTER TABLE calls ADD COLUMN caller_id TEXT;
ALTER TABLE calls ADD COLUMN caller_name TEXT;
