"""Business rules of the CAP order desk: approval limit and Idempotency-Key."""

import pytest

from lghd import erp

ORDER = {"customer_ID": "C100", "reference": "PO-T-1", "sourceMessage": "<t1@mail.example>",
         "items": [{"product_ID": "P-400", "quantity": 20}]}  # 3,780 EUR


def test_order_above_limit_needs_approver(clean):
    with pytest.raises(erp.ODataError) as e:
        erp.create("Orders", ORDER)
    assert e.value.status == 403
    row, replayed = erp.create("Orders", {**ORDER, "approvedBy": "reviewer-1"})
    assert float(row["netAmount"]) == 3780 and row["approvedBy"] == "reviewer-1" and not replayed


def test_idempotency_key_replays_and_rejects_other_body(clean):
    body = {**ORDER, "approvedBy": "reviewer-1"}
    first, r1 = erp.create("Orders", body, key="M900:book")
    again, r2 = erp.create("Orders", body, key="M900:book")
    assert (r1, r2) == (False, True) and first["ID"] == again["ID"]
    assert len(erp.all_orders()) == 1
    with pytest.raises(erp.ODataError) as e:
        erp.create("Orders", {**body, "reference": "PO-OTHER"}, key="M900:book")
    assert e.value.status == 422


def test_message_key(clean):
    msg = {"kind": "customer_reply", "recipient": "a@b.example", "subject": "s", "body": "b", "sourceMessage": "<x>"}
    erp.create("Messages", msg, key="k")
    erp.create("Messages", msg, key="k")
    assert len(erp.all_messages()) == 1
    with pytest.raises(erp.ODataError):
        erp.create("Messages", {**msg, "kind": "spam"})
