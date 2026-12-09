# Taxonomy validation

Run the same offline preflight used by the report PR checks and Deep Track:

```sh
uv run python analytics/taxonomy/validate_taxonomy.py
uv run python analytics/taxonomy/validate_taxonomy.py --strict --json-report .cache/taxonomy_report.json
```

Exit 1 means a structural or reference error, or any warning in `--strict`
mode. Standard CI does not use `--strict`: the `thudm` GitHub owner is
deliberately shared by Tsinghua and Zhipu and isn't a unique paper-affiliation
signal. The validator treats all other data as it appears on disk. Its OpenAlex
count is for IDs written in the registry, not runtime hydration.

The short-label guard is an error at up to 3 alphanumeric characters and a
warning at 4. An unguarded 4-character label is never used for deterministic
matching. Shared model families are not used to infer a publisher. Neither
publication schedules nor provider settings are changed by this gate.
