from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.db import ConditionFailedError
from app.db.models import (
    Application,
    ApplicationStatus,
    Question,
    QuestionType,
    Response,
    ResultStatus,
    Round,
    RoundAttempt,
    RoundStatus,
    User,
)
from app.db.repository import (
    ApplicationsRepository,
    AttemptsRepository,
    QuestionsRepository,
    ResponsesRepository,
    ResultsRepository,
    RoundsRepository,
    RoundQuestionConfigRepository,
)
from app.db.models.round_config import RoundQuestionConfig
from app.rounds.schemas import (
    AttemptResponse,
    QuestionOut,
    RespondRequest,
    ResponseOut,
    ResultResponse,
    RoundResultOut,
    SubmittedResponse,
)

R1_QUESTION_COUNT = 10


class RoundResourceNotFound(Exception):
    """Raised when an application, round, question, response, or result is missing."""


class RoundAccessDenied(Exception):
    """Raised when round timing, status, or eligibility rules prohibit the action."""


class RoundConflict(Exception):
    """Raised when a one-time attempt or immutable response already exists."""


class InvalidSubmission(Exception):
    """Raised when a submitted answer fails question-type validation."""


def _validate_application_and_round(
    user: User,
    application_id: str,
    round_id: int,
    cycle: int,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    results: ResultsRepository,
    *,
    require_active: bool = True,
    require_in_progress: bool = True,
    require_prev_qualification: bool = True,
    published_rounds: frozenset[int] | set[int] = frozenset(),
) -> tuple[Application, Round]:
    """Verify application ownership, round existence/state, and prior-round qualification.

    The previous round counts as qualified only once its results are
    published. Until then every applicant gets the same refusal, so the
    response cannot reveal an unpublished decision.
    """
    application = applications.get_application(user.id, cycle, application_id)
    if application is None:
        raise RoundResourceNotFound("application_not_found")

    if require_in_progress and application.status is not ApplicationStatus.IN_PROGRESS:
        raise RoundAccessDenied("application_not_in_progress")

    round_ = rounds.get_round(cycle, round_id)
    if round_ is None:
        raise RoundResourceNotFound("round_not_found")

    if require_active and round_.status is not RoundStatus.ACTIVE:
        raise RoundAccessDenied("round_not_active")

    if require_prev_qualification and round_id > 1:
        if round_id - 1 not in published_rounds:
            raise RoundAccessDenied("previous_round_not_qualified")
        prev_result = results.get_result(cycle, round_id - 1, application_id)
        if prev_result is None or prev_result.status is not ResultStatus.QUALIFIED:
            raise RoundAccessDenied("previous_round_not_qualified")

    return application, round_


def _lock_withdrawal(
    user: User,
    application_id: str,
    cycle: int,
    applications: ApplicationsRepository,
) -> None:
    """Prevent a round write from proceeding after a concurrent withdrawal."""
    try:
        applications.mark_activity_started(user.id, cycle, application_id)
    except ConditionFailedError as exc:
        if applications.get_application(user.id, cycle, application_id) is None:
            raise RoundResourceNotFound("application_not_found") from exc
        raise RoundAccessDenied("application_not_in_progress") from exc


def _compute_expires_at(
    started_at: datetime, questions: list[Question]
) -> datetime | None:
    """Calculate total attempt deadline from all timed questions assigned to the attempt."""
    total_seconds = sum(
        q.time_seconds for q in questions if q.timed and q.time_seconds is not None
    )
    if total_seconds <= 0:
        return None
    return started_at + timedelta(seconds=total_seconds)


def _validate_submission_window_and_question(
    user: User,
    application_id: str,
    round_id: int,
    payload: RespondRequest,
    settings: Settings,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    questions: QuestionsRepository,
    attempts: AttemptsRepository,
    results: ResultsRepository,
) -> Question:
    """Validate eligibility, attempt assignment, timer deadline, and answer format."""
    cycle = settings.current_cycle
    application, _ = _validate_application_and_round(
        user,
        application_id,
        round_id,
        cycle,
        applications,
        rounds,
        results,
        published_rounds=set(settings.published_round_list),
    )

    # Every round hands out its questions through the attempt, which also
    # fixes the timer, so answers need one. Clients always start the attempt
    # first because that is the only way to receive the questions.
    attempt = attempts.get_attempt(cycle, round_id, application_id)
    if attempt is None:
        raise RoundAccessDenied("attempt_not_started")

    question = questions.get_question(
        cycle, round_id, application.subdomain_code, payload.question_id
    )
    if payload.question_id not in attempt.question_ids:
        if round_id == 1 or question is None:
            raise RoundAccessDenied("question_not_in_attempt")
        # Round 2+: if none of the assigned questions still exist, the attempt
        # serves the whole current pool (see start_attempt), so allow it.
        pool_ids = {
            q.id for q in questions.get_questions_for_subdomain(cycle, round_id, application.subdomain_code)
        }
        if pool_ids & set(attempt.question_ids):
            raise RoundAccessDenied("question_not_in_attempt")
    if question is None:
        raise RoundResourceNotFound("question_not_found")

    if (
        attempt is not None
        and attempt.expires_at is not None
        and question.timed
    ):
        deadline = attempt.expires_at + timedelta(seconds=settings.quiz_grace_seconds)
        if datetime.now(timezone.utc) > deadline:
            raise RoundAccessDenied("attempt_expired")

    if question.type is QuestionType.MCQ:
        if question.options is None or payload.response not in question.options:
            raise InvalidSubmission("invalid_mcq_option")
    elif not payload.response.strip():
        raise InvalidSubmission("empty_response")

    return question


def _select_questions(
    pool: list[Question],
    mcq_count: int,
    subjective_count: int,
) -> list[Question]:
    """Select N MCQ and M subjective questions from the subdomain pool.

    Draws without replacement from each question type independently, so the
    result always contains at most ``mcq_count`` MCQ questions and at most
    ``subjective_count`` subjective questions.
    """
    mcq_pool = [q for q in pool if q.type is QuestionType.MCQ]
    subjective_pool = [q for q in pool if q.type is QuestionType.SUBJECTIVE]

    chosen_mcq = random.sample(mcq_pool, min(mcq_count, len(mcq_pool)))
    chosen_subjective = random.sample(
        subjective_pool, min(subjective_count, len(subjective_pool))
    )

    return chosen_mcq + chosen_subjective


def start_attempt(
    user: User,
    application_id: str,
    round_id: int,
    settings: Settings,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    questions: QuestionsRepository,
    attempts: AttemptsRepository,
    results: ResultsRepository,
    round_configs: RoundQuestionConfigRepository,
) -> AttemptResponse:
    """Start an applicant's round attempt and return the assigned questions.

    Question composition is driven by the per (cycle, round, subdomain)
    ``RoundQuestionConfig``: ``mcq_count`` MCQ and ``subjective_count``
    subjective questions are drawn from the subdomain pool. When no config
    exists, defaults to 10 MCQ and 0 subjective questions, preserving the
    legacy round-1 behavior.

    For round 1, enforces a single attempt using an atomic conditional write.
    For round 2+, allows repeat calls to fetch the round questions.
    """
    cycle = settings.current_cycle
    application, _ = _validate_application_and_round(
        user,
        application_id,
        round_id,
        cycle,
        applications,
        rounds,
        results,
        published_rounds=set(settings.published_round_list),
    )

    pool = questions.get_questions_for_subdomain(
        cycle, round_id, application.subdomain_code
    )
    if not pool:
        raise RoundResourceNotFound("no_questions_available")

    config = round_configs.get_config(cycle, round_id, application.subdomain_code)
    mcq_count = config.mcq_count if config else R1_QUESTION_COUNT
    subjective_count = config.subjective_count if config else 0

    _lock_withdrawal(user, application_id, cycle, applications)

    if round_id == 1:
        if attempts.get_attempt(cycle, round_id, application_id) is not None:
            raise RoundConflict("attempt_already_started")

        chosen = _select_questions(pool, mcq_count, subjective_count)
        now = datetime.now(timezone.utc)
        attempt = RoundAttempt(
            cycle=cycle,
            round_number=round_id,
            application_id=application_id,
            question_ids=[q.id for q in chosen],
            started_at=now,
            expires_at=_compute_expires_at(now, chosen),
            created_at=now,
            last_modified_at=now,
        )
        try:
            attempts.create_attempt(attempt)
        except ConditionFailedError as exc:
            raise RoundConflict("attempt_already_started") from exc
    else:
        attempt = attempts.get_attempt(cycle, round_id, application_id)
        if attempt is None:
            now = datetime.now(timezone.utc)
            chosen_for_creation = _select_questions(pool, mcq_count, subjective_count)
            candidate = RoundAttempt(
                cycle=cycle,
                round_number=round_id,
                application_id=application_id,
                question_ids=[q.id for q in chosen_for_creation],
                started_at=now,
                expires_at=_compute_expires_at(now, chosen_for_creation),
                created_at=now,
                last_modified_at=now,
            )
            try:
                attempt = attempts.create_attempt(candidate)
            except ConditionFailedError:
                attempt = attempts.get_attempt(cycle, round_id, application_id)
                if attempt is None:
                    raise

        pool_by_id = {q.id: q for q in pool}
        chosen = [pool_by_id[qid] for qid in attempt.question_ids if qid in pool_by_id]
        if not chosen:
            chosen = pool

    return AttemptResponse(
        questions={q.id: QuestionOut.model_validate(q) for q in chosen},
        started_at=attempt.started_at,
        expires_at=attempt.expires_at,
    )


def submit_response(
    user: User,
    application_id: str,
    round_id: int,
    payload: RespondRequest,
    settings: Settings,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    questions: QuestionsRepository,
    attempts: AttemptsRepository,
    responses: ResponsesRepository,
    results: ResultsRepository,
) -> ResponseOut:
    """Persist a single new response for a question within an active round."""
    _validate_submission_window_and_question(
        user,
        application_id,
        round_id,
        payload,
        settings,
        applications,
        rounds,
        questions,
        attempts,
        results,
    )

    now = datetime.now(timezone.utc)
    record = Response(
        id=payload.question_id,
        cycle=settings.current_cycle,
        round_number=round_id,
        application_id=application_id,
        response=payload.response,
        created_at=now,
        last_modified_at=now,
    )
    _lock_withdrawal(user, application_id, settings.current_cycle, applications)
    try:
        created = responses.create_response(record)
    except ConditionFailedError as exc:
        raise RoundConflict("already_answered") from exc

    return ResponseOut.model_validate(created)


def update_response(
    user: User,
    application_id: str,
    round_id: int,
    payload: RespondRequest,
    settings: Settings,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    questions: QuestionsRepository,
    attempts: AttemptsRepository,
    responses: ResponsesRepository,
    results: ResultsRepository,
) -> ResponseOut:
    """Modify an existing round 2 submission while the round remains active."""
    if round_id != 2:
        raise RoundAccessDenied("edit_only_allowed_in_round_2")

    _validate_submission_window_and_question(
        user,
        application_id,
        round_id,
        payload,
        settings,
        applications,
        rounds,
        questions,
        attempts,
        results,
    )

    try:
        updated = responses.update_response(
            settings.current_cycle,
            round_id,
            application_id,
            payload.question_id,
            payload.response,
        )
    except ConditionFailedError as exc:
        raise RoundResourceNotFound("response_not_found") from exc

    return ResponseOut.model_validate(updated)


def get_round_responses(
    user: User,
    application_id: str,
    round_id: int,
    settings: Settings,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    responses: ResponsesRepository,
    results: ResultsRepository,
) -> list[SubmittedResponse]:
    """Allow owners to review Round 2 submissions even after editing closes."""
    cycle = settings.current_cycle
    _validate_application_and_round(
        user,
        application_id,
        round_id,
        cycle,
        applications,
        rounds,
        results,
        require_active=False,
        require_in_progress=False,
        require_prev_qualification=False,
    )
    if round_id != 2:
        raise RoundAccessDenied("responses_only_available_in_round_2")

    return [
        SubmittedResponse(
            question_id=answer.id,
            response=answer.response,
            created_at=answer.created_at,
            last_modified_at=answer.last_modified_at,
        )
        for answer in responses.get_responses_from_application(cycle, round_id, application_id)
    ]


def get_round_result(
    user: User,
    application_id: str,
    round_id: int,
    settings: Settings,
    applications: ApplicationsRepository,
    rounds: RoundsRepository,
    results: ResultsRepository,
) -> ResultResponse:
    """Retrieve an applicant's round result only if that round's results are published."""
    cycle = settings.current_cycle
    _validate_application_and_round(
        user,
        application_id,
        round_id,
        cycle,
        applications,
        rounds,
        results,
        require_active=False,
        require_in_progress=False,
        require_prev_qualification=False,
    )

    if round_id not in settings.published_round_list:
        return ResultResponse(published=False, result=None)

    result = results.get_result(cycle, round_id, application_id)
    if result is not None and result.status is ResultStatus.PENDING:
        # Grading changed after publication. Show nothing until a decision exists.
        return ResultResponse(published=False, result=None)
    if result is None:
        raise RoundResourceNotFound("result_not_found")

    return ResultResponse(
        published=True,
        result=RoundResultOut.model_validate(result),
    )


def get_round_status(cycle: int, round_id: int, rounds: RoundsRepository) -> str:
    """Return the lifecycle status of a round.

    Args:
        cycle: Enrollment cycle year.
        round_id: Recruitment round number (starting at 1).
        rounds: Round repository.

    Returns:
        str: The round's status (``draft``, ``active``, or ``closed``).

    Raises:
        RoundResourceNotFound: If the round does not exist.
    """
    round_ = rounds.get_round(cycle, round_id)
    if round_ is None:
        raise RoundResourceNotFound("round_not_found")
    return round_.status.value
