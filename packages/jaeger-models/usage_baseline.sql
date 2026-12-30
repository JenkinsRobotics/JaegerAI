-- Last 7 days; historical calls have unknown attribution. Cached tokens are a subset.
WITH events AS (
 SELECT e.id, e.created_at, a.origin, a.reason, a.assignment_id,
        a.attempted_provider, a.served_provider, a.fallback, a.outcome,
        e.latency_ms, e.prompt_tokens, e.cached_tokens, e.completion_tokens,
        e.reasoning_tokens, e.estimated_cost_usd
 FROM model_usage_events e LEFT JOIN usage_attribution a ON e.id=a.event_id
 UNION ALL
 SELECT NULL, created_at, origin, reason, assignment_id, NULL, NULL, 0, outcome,
        duration_ms, 0, 0, 0, 0, 0 FROM usage_attribution WHERE event_id IS NULL
)
SELECT coalesce(origin,'unknown') AS trigger_source, coalesce(reason,'unknown') AS purpose,
       assignment_id, attempted_provider, served_provider, fallback, outcome,
       count(id) AS calls, count(*)-count(id) AS native_skips, sum(latency_ms) AS duration_ms,
       sum(prompt_tokens) AS input_tokens, sum(cached_tokens) AS cached_tokens,
       sum(completion_tokens) AS output_tokens, sum(reasoning_tokens) AS reasoning_tokens,
       sum(estimated_cost_usd) AS estimated_usd
FROM events WHERE created_at >= strftime('%s','now','-7 days') + 0
GROUP BY 1,2,3,4,5,6,7 ORDER BY estimated_usd DESC;
