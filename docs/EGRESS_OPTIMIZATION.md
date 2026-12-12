# Egress stabilization — phase 1 (candidate)
Goal: eliminate duplicate transfer without altering the 5-year rolling source, 90-day news, universe, Master KB or valuation algorithms. No new tables/workflows. No trade operations.
- Process-local, bounded 240 MB gzip cache by manifest path/hash/length/count. Always verify integrity on use; no credentials, user data or archive copied to GitHub cache. New object still read back before manifest commit.
- Reuse audit only for unchanged manifest hash and compatible calendar, exact overlap, known raw bounds and no unexpected dates. Reclassify rolling windows without reconstructing prices. Fall back to full audit when proof absent, invalid or calendar changes.
- Financial check always fetches SEC submissions. Reuse prior audited accession evidence only with same hash, schema, filing metadata, stock profile and known annual match; otherwise read archive. New filing, changed hash or unresolved evidence falls back.
- Checkpoint write verifies returned persisted representation instead of downloading the same checkpoint again.
- Phase 2 (not implemented): publish hash-keyed compact technical/financial evidence from collection, use it in SCREEN and ANALYZE, and split daily archive append from bulk historical repair. Keep separate uncached/cached monthly counters and stop nonessential jobs at budget thresholds. No free-tier guarantee before measured billing-cycle data.
Validation: offline CI on candidate PR only, no live data pulls. Production budget must be verified separately.

When a session's existing retry policy has exhausted all attempts, skip repeated hourly audit republishing. Unresolved remains unresolved, not up-to-date; the next completed session reopens the queue. Every new upload forces a physical readback regardless of process cache.
