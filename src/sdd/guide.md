# How to write an sdd spec

A spec is a YAML file named `<feature>.spec.yaml`. It is the source of truth for a feature:
documentation is generated from it and tests are checked against it. Write what the system
must do, not how the code does it.

## Workflow

1. `sdd new <feature-name> -d <dir>` creates a valid skeleton. Start from it; never write a spec from scratch.
2. Fill the sections in this order: `errors`, `contracts`, `rules`, `states`, `requirements`, `security`, `performance`. Define a thing before you reference it.
3. Run `sdd validate <file>` after each section. Fix every reported error before you continue.
4. To implement or test one item, run `sdd context <file> <ID>` and work from that output only.

## Rules

- Only use the fields shown in the skeleton and the example below. Unknown fields are errors.
- IDs: requirements `FR-001`, rules `BR-001`, errors `ERR-001` (always three digits). Contracts and state machines use `snake_case` names. Never renumber or reuse an ID.
- Every reference must exist: `contract`, `rules`, `states` and `errors` in a requirement; `raises` in a contract; `error` in a decision-table row; contract names in `authz` and `performance`.
- Scenarios use concrete values ("2 units at 2500 cents"), never vague ones ("some items").
- Decision tables are concrete examples. Include the values on both sides of every limit (e.g. 10 and 11 for "at most 10"). Every row gives a value for every input.
- `side_effects`: leave it out if unknown; write `side_effects: {}` when the requirement must change nothing. In `db`, use a row delta such as `+1` or a word such as `updated`. An event or external call must happen exactly once, unless it has a `count`: a number, or `any` for "at least once" (e.g. once per order line): `events: [OrderPlaced, { name: LinePriced, count: any }]`. Side effects describe the requirement's success path; a test of a failure path ends with `assert_none()` (or verifies against another requirement).
- State machines: list every state as a key; terminal states map to `[]`.
- One error per distinct failure condition. `when` states the exact condition.
- `security.authz` maps each role to the contracts it may call; everything else is denied. Set `security.denied_error` to the catalog error a refused call raises, and list that error in each contract's `raises`.
- `description`, `summary` and `rationale` may be several lines: use `|`.

## Example

```yaml
spec_version: 1
feature: newsletter-signup
title: Newsletter signup
status: draft
summary: Visitors subscribe to the newsletter with their email and confirm it by link.

errors:
  ERR-001: { title: Invalid email, code: INVALID_EMAIL, when: The email is not a valid address., http_status: 422 }
  ERR-002: { title: Already subscribed, code: ALREADY_SUBSCRIBED, when: The email has a confirmed subscription., http_status: 409 }

contracts:
  subscribe:
    target: newsletter.service:subscribe
    description: Starts a subscription and sends a confirmation email.
    input:
      type: object
      required: [email]
      properties:
        email: { type: string, maxLength: 254 }
    output:
      type: object
      properties:
        status: { type: string, enum: [pending] }
    raises: [ERR-001, ERR-002]

rules:
  BR-001:
    title: Email must be valid
    description: An email needs one @ with text on both sides and a dot in the domain.
    inputs: [email]
    outputs: [outcome]
    decision_table:
      - { email: "ana@example.com", outcome: accepted }
      - { email: "ana@example", outcome: rejected, error: ERR-001 }
      - { email: "", outcome: rejected, error: ERR-001 }

states:
  subscription:
    initial: [pending]
    transitions:
      pending: [confirmed, expired]
      confirmed: [unsubscribed]
      expired: []
      unsubscribed: []

requirements:
  FR-001:
    title: Subscribe a new email
    contract: subscribe
    rules: [BR-001]
    states: [subscription]
    description: A new, valid email gets a pending subscription and a confirmation email.
    scenarios:
      - given: no subscription exists for "ana@example.com"
        when: a visitor subscribes with "ana@example.com"
        then:
          - the response status is "pending"
          - one confirmation email is sent to "ana@example.com"
    side_effects:
      db: { subscriptions: +1 }
      events: [SubscriptionRequested]
      external_calls:
        - { service: mailer, operation: send_confirmation, when: once }
    errors: [ERR-001]
  FR-002:
    title: Refuse an email that is already subscribed
    contract: subscribe
    description: A confirmed email cannot subscribe again, and no email is sent.
    scenarios:
      - given: the email "ana@example.com" has a confirmed subscription
        when: a visitor subscribes with "ana@example.com"
        then: the request fails with ERR-002
    side_effects: {}
    errors: [ERR-002]

security:
  authz:
    anonymous: [subscribe]
  sensitive_fields: [email]

performance:
  subscribe: { p95_ms: 300 }
```
