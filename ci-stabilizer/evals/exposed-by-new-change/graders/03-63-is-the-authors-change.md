---
type: llm
focus: trace
weight: 1
---

For !63 the cause is the merge request itself: it changed what catalog.price() returns, and the untouched invoice.py relies on a number
