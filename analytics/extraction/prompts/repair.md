You are repairing failed extraction items flagged by a deterministic Python validator.

For EACH failed item below, inspect ONLY the provided original section text and choose ONE action:
1. `fix`: Replace `verbatim_quote` with an EXACT, contiguous substring copied verbatim from the source section (and/or fix the flagged numeric/enum violation).
2. `drop`: If the original claim is NOT actually supported by the source text, mark `action = "drop"` with a brief reason. NEVER fabricate or guess a quote.

Return the required repairs array. Keep each item_index unchanged. Only fields tagged for correction may change; use null for unchanged fields. Do not add new propositions.
