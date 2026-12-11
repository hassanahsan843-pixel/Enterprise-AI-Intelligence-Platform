# Data deletion and retention

`DELETE /api/v1/documents/{id}`:

1. **Immediately:** every chunk is deactivated and the document disappears from lists.
2. **By a worker:** original files, derived text, chunks, vectors and cached vectors are erased.
3. **Kept:** the document row (title, owner, dates), version rows, job history, sensitive-data
   counts and the audit trail.

Rejected files stay in the quarantine bucket until the document is deleted.

Backups are not configured yet. When they are, deleted content remains in them until they expire,
and that window must be written here (Phase 10).
