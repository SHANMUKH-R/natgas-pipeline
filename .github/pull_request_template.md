## What

<!-- one or two lines: which source / layer / job this touches -->

## Evidence

<!-- row counts before/after, a sample query, or a screenshot of the table -->

## Checklist

- [ ] `make check` passes locally
- [ ] `make test` passes locally
- [ ] Job ran end to end against the shared database (or explain why not)
- [ ] Bronze keeps every source record; any scoping of the extract is documented
- [ ] Quality issues found were added to the quality log (critical vs recoverable)
- [ ] No secrets, `.env` or source data files in the diff
