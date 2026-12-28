-- What a caller chose for a recording they just made. Its audio is held back
-- until they keep it, delete it or run out of time (src/ivr.ts, REVIEW_MS).
CREATE TABLE recording_reviews (
  recording_sid TEXT PRIMARY KEY,
  call_sid TEXT NOT NULL,
  choice TEXT NOT NULL CHECK (choice IN ('open', 'keep', 'delete')),
  updated_at TEXT NOT NULL
);
