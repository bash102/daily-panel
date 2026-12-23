ALTER TABLE child_replies RENAME TO child_messages;
ALTER TABLE grandma_messages RENAME TO caller_messages;
DROP INDEX child_replies_status;
DROP INDEX grandma_recorded;
CREATE INDEX child_status ON child_messages(status, recorded_at);
CREATE INDEX caller_recorded ON caller_messages(recorded_at);
