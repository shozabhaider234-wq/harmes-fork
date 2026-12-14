# Early first-run analysis (historical)

These tables and charts aggregate `rep1-static`, `rep1-a2` and `rep1-arena`. **Do not use them to compare the two
architectures.** Team A's `rep1-static` results are invalid: each question ran on a profile copy at a new path, and the
memory namespace was then derived from the path, so recall returned nothing. See `../rep1-static/validity.json` and
`docs/research/memory-retrieval-fixes.md`. The final comparison is in `../final-analysis/`.
