"""Shared pieces for the in-memory Database substitutes used in tests."""

from __future__ import annotations

from boto3.dynamodb.conditions import AttributeBase, ConditionBase

from app.db import ConditionFailedError, TransactDelete, TransactPut, TransactUpdate


def evaluate_condition(item: dict, condition: ConditionBase) -> bool:
    """Evaluate the boto3 condition operators the app uses against a stored item.

    ``item`` is ``{}`` for a missing item, as DynamoDB evaluates conditions.
    """
    expr = condition.get_expression()
    op, values = expr["operator"], expr["values"]
    if op == "AND":
        return all(evaluate_condition(item, child) for child in values)
    if op == "OR":
        return any(evaluate_condition(item, child) for child in values)
    if op == "NOT":
        return not evaluate_condition(item, values[0])
    attribute = values[0]
    if not isinstance(attribute, AttributeBase):
        raise NotImplementedError(f"Unsupported operand: {attribute!r}")
    present = attribute.name in item
    value = item.get(attribute.name)
    if op == "attribute_exists":
        return present
    if op == "attribute_not_exists":
        return not present
    if op == "attribute_type":
        return present and values[1] == "NULL" and value is None
    if op == "=":
        return present and value == values[1]
    if op == "<>":
        return not present or value != values[1]
    if op == "begins_with":
        return isinstance(value, str) and value.startswith(values[1])
    raise NotImplementedError(f"Unsupported condition operator: {op!r}")


class TransactionSupport:
    """Atomic ``transact_write`` and conditional ``delete_item`` for fakes with ``items``."""

    def transact_write(self, actions) -> None:
        keys, reasons = [], []
        for action in actions:
            if isinstance(action, TransactPut):
                key = (action.item[self.PK], action.item[self.SK])
            elif isinstance(action, (TransactUpdate, TransactDelete)):
                key = (action.pk, action.sk)
            else:
                raise TypeError(action)
            current = self.items.get(key, {})
            ok = action.condition is None or evaluate_condition(current, action.condition)
            keys.append(key)
            reasons.append(None if ok else "ConditionalCheckFailed")
        if any(reasons):
            raise ConditionFailedError("Transaction cancelled", reasons)
        for key, action in zip(keys, actions):
            if isinstance(action, TransactPut):
                self.items[key] = self.to_dynamo(action.item)
            elif isinstance(action, TransactUpdate):
                current = dict(self.items.get(key, {self.PK: key[0], self.SK: key[1]}))
                current.update({k: self.to_dynamo(v) for k, v in action.updates.items()})
                self.items[key] = current
            else:
                self.items.pop(key, None)

    def delete_item(self, pk, sk, condition=None) -> None:
        current = self.items.get((pk, sk), {})
        if condition is not None and not evaluate_condition(current, condition):
            raise ConditionFailedError("Condition check failed")
        self.items.pop((pk, sk), None)
