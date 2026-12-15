## Tests (Python, pytest)

- Mark each test with what it verifies: `@pytest.mark.spec("FR-001")`. Every requirement needs at least one passing test.
- Call contracts through `sdd_contract("name", fn)`; expect errors with `with guard.raises("ERR-001"):`.
- Test doubles report side effects to the `sdd_effects` fixture; end the test with `sdd_effects.verify()`, or `sdd_effects.assert_none()` on a failure path. Call `sdd_effects.clear()` after setup. A test that calls neither is verified automatically when it ends, against each of its requirements that declares `side_effects`.
- Rules, state machines and performance budgets are tested automatically once bound in `conftest.py` with `@rule("BR-001")` (return a dict of outputs or raise the row's error), `@state_machine("name")` (a class with `start`, `apply`, `state_of`) `@performance("contract")` (return a zero-argument callable) and `@authorization("contract")` (call the contract as the given role, with valid inputs; accept an `effects` argument and wire it into your test doubles so refused calls are checked for side effects).
