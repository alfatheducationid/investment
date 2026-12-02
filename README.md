# Fundamental Investing Automation

Automation workspace for the Fundamental Investing System.

## Architecture
GitHub Actions (scheduler) -> Python runners -> Supabase (existing database).

## Source of truth
- Fundamental Investing System v1.2 Master Knowledge Base (Google Drive).
- Existing Supabase project: `thmeewgzybmjwtsoimbp`.
- Approved business-model-aware fundamental scoring v4.1, technical scoring, Core/Tactical ranking, and business-specific valuation rules remain authoritative.

## Safety and deployment
- No automated trading or order submission.
- Existing database records must be preserved; no destructive migrations.
- Never commit API keys, database passwords, tokens, or portfolio exports.
- Use GitHub Actions Secrets for `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY`.
- Screening/valuation results are provisional until validated; do not manufacture intrinsic values.
- Begin with a small dry-run and verify checkpoint/idempotency before scheduling full-universe runs.

## Status
Repository initialized. **No scheduled automation has been deployed or enabled yet.**
