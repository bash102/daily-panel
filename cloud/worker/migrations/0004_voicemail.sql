ALTER TABLE config ADD COLUMN phone_line TEXT;
ALTER TABLE caller_messages ADD COLUMN caller_id TEXT;
ALTER TABLE caller_messages ADD COLUMN caller TEXT;
ALTER TABLE caller_messages ADD COLUMN caller_name TEXT;
ALTER TABLE twilio_ingest ADD COLUMN caller_id TEXT;
ALTER TABLE twilio_ingest ADD COLUMN caller TEXT;
ALTER TABLE twilio_ingest ADD COLUMN caller_name TEXT;
CREATE TABLE rejected_calls (
  call_sid TEXT PRIMARY KEY,
  caller TEXT,
  called_at TEXT NOT NULL
);
CREATE INDEX rejected_called ON rejected_calls(called_at);
