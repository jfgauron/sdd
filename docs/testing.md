# Testing

Each language has an sdd runtime. All runtimes have the same features and messages. The examples below are for Python. The `sdd guide` command shows the API for the language of your project.

## Generated tests

sdd makes these tests from the spec:

| Test | Checks | You must give |
|---|---|---|
| `<contract>[schema]` | The input and output schemas are valid. | Nothing |
| `<rule>[<row>]` | One row of a decision table. | A rule binding |
| `<state machine>[<state>]` | Allowed transitions succeed. Other transitions fail and do not change the state. | A state machine binding |
| `<contract>[performance]` | p50, p95 and p99 latency are in the budget. | A performance binding |
| `<contract>[as-<role>]` | One cell of the authorization matrix. | An authorization binding |

A binding connects a generated test to your code. When a binding is missing, the test is skipped and the item is not covered. See [`examples/orders/tests/bindings.py`](../examples/orders/tests/bindings.py).

## Your tests

Link each test to a requirement ID:

```python
@pytest.mark.spec("FR-001")
def test_place_order(world, sdd_contract, sdd_effects):
    place_order = sdd_contract("place_order", world.service.place_order)
    order = place_order(request, customer_id=CUSTOMER)
    assert order.status == "pending"
    sdd_effects.verify()
```

- **Contract guard** (`sdd_contract`): it validates the input, the output and the errors against the contract.
- **Effects recorder** (`sdd_effects`): your test doubles send side effects to it.
  - `verify()` compares the record with the `side_effects` of the requirement. All declared effects must occur the declared number of times. No other effect must occur.
  - `assert_none()` makes sure that no effect occurred. Use it for failure paths.
  - `clear()` removes the effects of the test setup.
  - If a test does not call `verify()` or `assert_none()`, sdd does the check when the test ends.

## Coverage and strict mode

After each run, sdd shows the coverage:

```
order-placement: 12/12 spec items covered
```

In strict mode, the run fails when an item has no passing test. New projects use strict mode. sdd does not apply strict mode when you run only some of the tests.
