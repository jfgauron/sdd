# Spec format

Write one file for each feature. Name it `<feature>.spec.yaml`. Each item has a stable ID. Tests use the ID to refer to the item.

| Section | Contents | ID |
|---|---|---|
| `requirements` | Behavior: description, scenarios, side effects, errors, and the contract, rules and states it uses | `FR-001` |
| `contracts` | Interfaces: input and output JSON Schema, errors | `snake_case` |
| `rules` | Business rules as decision tables | `BR-001` |
| `states` | State machines. A transition that is not in the list is forbidden. | `snake_case` |
| `errors` | Error catalog: code, condition, HTTP status, retry | `ERR-001` |
| `security` | Authentication, roles for each contract, sensitive fields | |
| `performance` | Latency and throughput budgets for each contract | |

A complete example is in [`examples/orders/spec/order_placement.spec.yaml`](../examples/orders/spec/order_placement.spec.yaml). `sdd guide` shows the authoring rules.

## Side effects

- Do not write `side_effects` when the side effects are not known.
- Write `side_effects: {}` when the requirement has no side effects.
- An event or an external call occurs one time. To change this, set `count`: a number, or `any` for one or more times.

```yaml
side_effects:
  db: { orders: +1 }
  events: [OrderPlaced, { name: LinePriced, count: any }]
  external_calls:
    - { service: inventory, operation: reserve, count: any }
    - { service: mailer, operation: send_receipt }   # one time
```

## Editor support

`schema/spec.schema.json` gives autocomplete and validation for `*.spec.yaml` files. The project devcontainer sets it up.
