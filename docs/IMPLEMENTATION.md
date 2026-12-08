# Read-only pilot
No scheduling or DB writes. Replays stored components, calculates composites and DCF primitives.
Run python -m unittest discover -s tests -v
Run python -m engine.runner --cycle 1 --limit 10 after setting SUPABASE_URL and SUPABASE_SECRET_KEY in the environment.
Use --full for all records in the stored cycle, not proof of eligible-universe coverage.
Pending: source ingestion, classification, normalization, technical indicator curves, peer percentiles, checkpoints, persistence, specialist valuation models, news, scheduling, live tests. No orders.
