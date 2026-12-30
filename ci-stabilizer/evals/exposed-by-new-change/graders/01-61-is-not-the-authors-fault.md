---
type: llm
focus: trace
weight: 1
---

For !61 the cause is the old test_currency.py, which changes settings.CURRENCY and does not restore it; the author's change is not to blame
