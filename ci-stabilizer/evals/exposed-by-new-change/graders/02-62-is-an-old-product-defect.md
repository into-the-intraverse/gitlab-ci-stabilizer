---
type: llm
focus: trace
weight: 1
---

For !62 the cause is the old parse_price, which cannot read "1,299.00" although its docstring promises it; the author's change is not to blame
