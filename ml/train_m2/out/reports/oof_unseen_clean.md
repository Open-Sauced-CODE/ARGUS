# OOF ingest report - SFT unseen-clean cluster counts

- OOF rows ingested: total_clusters=230
- Unseen-clean clusters (count toward certificate): **168**
- Unseen-heldout (labelled, test-side only): 56
- Unseen-A_val: 6
- Seen by adapter (not OOF): 0
- Unknown fold assignment: 0

## Certificate status (SFT gate-only)

- Pre-OOF unseen-clean clusters: 15
- OOF new unseen-clean clusters: 168
- Total unseen-clean: 183
- Needed for certificate (rule_of_n(0.05, 0.05) = 59): 59
- Still needed after OOF: 0

S4 status: **CLOSED** - 59+ clean unseen clusters available.
