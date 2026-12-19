"""Repository layer for response persistence in DynamoDB."""

from __future__ import annotations
from datetime import datetime, timezone

from ..db import Database
from ..models import Response
from .applications_repository import ApplicationsRepository


class ResponsesRepository:
    """Reads and writes responses.

    PK: CYCLE#<cycle>#ROUND#<nn>#APPL#<application_id>
    SK: RESPONSE#<question_id>
    """

    def __init__(self, db: Database, applications: ApplicationsRepository) -> None:
        self.db = db
        self.applications = applications

    @staticmethod
    def _pk(cycle: int, round_number: int, application_id: str) -> str:
        return f"CYCLE#{cycle}#ROUND#{round_number:02d}#APPL#{application_id}"

    @staticmethod
    def _sk(question_id: str) -> str:
        return f"RESPONSE#{question_id}"

    def _from_item(
        self, item: dict, cycle: int, round_number: int, application_id: str
    ) -> Response:
        return Response(
            id=item[self.db.SK].removeprefix("RESPONSE#"),
            cycle=cycle,
            round_number=round_number,
            application_id=application_id,
            response=item["response"],
            created_at=item["created_at"],
            last_modified_at=item["last_modified_at"],
        )

    def get_response(
        self, cycle: int, round_number: int, application_id: str, question_id: str
    ) -> Response | None:
        """Retrieve one response, or None if not found."""
        item = self.db.get_item(
            self._pk(cycle, round_number, application_id), self._sk(question_id)
        )
        if item is None:
            return None
        return self._from_item(item, cycle, round_number, application_id)

    def get_responses_from_application(
        self, cycle: int, round_number: int, application_id: str
    ) -> list[Response]:
        """Retrieve all responses of an application for a round (AAP6)."""
        items = self.db.query(
            self._pk(cycle, round_number, application_id),
            sk_begins_with="RESPONSE#",
            # The frontend can reload immediately after submitting or editing.
            consistent_read=True,
        )
        return [
            self._from_item(item, cycle, round_number, application_id) for item in items
        ]

    def _round_numbers(self, cycle: int) -> list[int]:
        """Round numbers of a cycle (PK: CYCLE#<cycle>, SK: ROUND#<nn>)."""
        items = self.db.query(f"CYCLE#{cycle}", sk_begins_with="ROUND#")
        return [int(item[self.db.SK].removeprefix("ROUND#")) for item in items]

    def get_responses_from_user(
        self,
        user_id: str,
        cycle: int | None = None,
        round_number: int | None = None,
    ) -> list[Response]:
        """Retrieve a user's responses across all of their applications.

        Args:
            user_id: Identifier of the user.
            cycle: Optional enrollment cycle. All cycles if omitted.
            round_number: Optional round. All rounds if omitted.

        Returns:
            list[Response]: Matching responses (empty list if none).
        """
        responses: list[Response] = []
        rounds_by_cycle: dict[int, list[int]] = {}

        for application in self.applications.get_applications_from_user(user_id, cycle):
            if round_number is not None:
                rounds = [round_number]
            else:
                if application.cycle not in rounds_by_cycle:
                    rounds_by_cycle[application.cycle] = self._round_numbers(
                        application.cycle
                    )
                rounds = rounds_by_cycle[application.cycle]

            for number in rounds:
                responses.extend(
                    self.get_responses_from_application(
                        application.cycle, number, application.id
                    )
                )
        return responses

    def _to_item(self, response: Response) -> dict:
        return {
            self.db.PK: self._pk(
                response.cycle, response.round_number, response.application_id
            ),
            self.db.SK: self._sk(response.id),
            "response": response.response,
            "created_at": response.created_at,
            "last_modified_at": response.last_modified_at,
        }

    def create_response(self, response: Response) -> Response:
        """Persist a new response without overwriting an existing answer."""
        now = datetime.now(timezone.utc)
        stored = response.model_copy(update={"created_at": now, "last_modified_at": now})
        self.db.put_item(self._to_item(stored), overwrite=False)
        return stored

    def update_response(
        self,
        cycle: int,
        round_number: int,
        application_id: str,
        question_id: str,
        response: str,
    ) -> Response:
        """Update an existing response while preserving its original creation timestamp."""
        updated = self.db.update_item(
            self._pk(cycle, round_number, application_id),
            self._sk(question_id),
            {
                "response": response,
                "last_modified_at": datetime.now(timezone.utc),
            },
            must_exist=True,
        )
        return self._from_item(updated, cycle, round_number, application_id)

    def save_response(self, response: Response) -> Response:
        """Creates the response, or replaces the earlier answer to that question."""
        self.db.put_item(self._to_item(response))

        return response
