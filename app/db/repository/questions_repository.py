"""Repository layer for question persistence in DynamoDB."""

from __future__ import annotations
from datetime import datetime, timezone
from boto3.dynamodb.conditions import Attr

from ..db import Database
from ..models import Question

# Fields that live inside PK / SK, so they are not stored again as attributes
_KEY_FIELDS = {"id", "cycle", "round_number", "subdomain_code"}


class QuestionsRepository:
    """Reads and writes questions.

    PK: CYCLE#<cycle>#ROUND#<nn>#SUBDOMAIN#<code>
    SK: QUESTION#<id>
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _pk(cycle: int, round_number: int, subdomain_code: str) -> str:
        return f"CYCLE#{cycle}#ROUND#{round_number:02d}#SUBDOMAIN#{subdomain_code}"

    @staticmethod
    def _sk(question_id: str) -> str:
        return f"QUESTION#{question_id}"

    def _from_item(
        self, item: dict, cycle: int, round_number: int, subdomain_code: str
    ) -> Question:
        data = {k: v for k, v in item.items() if k not in (self.db.PK, self.db.SK)}
        # The data model allows an empty `options` map, but the entity rejects
        # it on subjective questions
        if data.get("type") == "subjective":
            for field in ("options", "correct"):
                if not data.get(field):
                    data.pop(field, None)
        return Question(
            **data,
            id=item[self.db.SK].removeprefix("QUESTION#"),
            cycle=cycle,
            round_number=round_number,
            subdomain_code=subdomain_code,
        )

    def _to_item(self, question: Question) -> dict:
        return {
            self.db.PK: self._pk(
                question.cycle, question.round_number, question.subdomain_code
            ),
            self.db.SK: self._sk(question.id),
            **question.model_dump(mode="json", exclude=_KEY_FIELDS, exclude_none=True),
        }

    def get_question(
        self, cycle: int, round_number: int, subdomain_code: str, question_id: str
    ) -> Question | None:
        """Retrieve one question, or None if not found."""
        item = self.db.get_item(
            self._pk(cycle, round_number, subdomain_code), self._sk(question_id)
        )
        if item is None:
            return None
        return self._from_item(item, cycle, round_number, subdomain_code)

    def get_question_from_id(
        self, cycle: int, round_number: int, subdomain_code: str, question_id: str
    ) -> Question | None:
        """Same lookup as get_question: an ID alone does not identify a question."""
        return self.get_question(cycle, round_number, subdomain_code, question_id)

    def get_questions_for_subdomain(
        self, cycle: int, round_number: int, subdomain_code: str
    ) -> list[Question]:
        """Retrieve all questions for a subdomain in a round (UAP3)."""
        items = self.db.query(
            self._pk(cycle, round_number, subdomain_code),
            sk_begins_with="QUESTION#",
        )
        return [
            self._from_item(item, cycle, round_number, subdomain_code) for item in items
        ]

    def create_question(self, question: Question) -> Question:
        """Persist a new question without overwriting an existing one.

        Raises:
            ConditionFailedError: If the question already exists.
            DatabaseError: If the DynamoDB operation fails.
        """
        question.created_at = datetime.now(timezone.utc)
        question.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(self._to_item(question), overwrite=False)
        return question

    def update_question(self, question: Question) -> Question:
        """Replace an existing question.

        Raises:
            ConditionFailedError: If the question does not exist.
            DatabaseError: If the DynamoDB operation fails.
        """
        question.last_modified_at = datetime.now(timezone.utc)
        self.db.put_item(self._to_item(question), condition=Attr(self.db.PK).exists())
        return question
