"""ORM models for the degree audit application.

Domain rules encoded here:
- Courses have a stable code; same name with different code is a different course.
- Credits are integer *half-credits* (half_credits column); 1 credit = 2 half credits.
- Grade facts are one of passed / failed / in_progress / unknown.
- The chosen cross-requirement recognition protocol is the *candidate route*:
  requirement reviewers grant CONDITIONAL approvals on explicit course sets;
  the registrar formalises one whole allocation at a time, at which point every
  course receives an exclusive formal usage for exactly one requirement.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Identity / org
# --------------------------------------------------------------------------- #
class Department(Base):
    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)


class User(Base):
    """Local account. Roles: student / counselor / college_admin /
    requirement_reviewer / registrar."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    password: Mapped[str] = mapped_column(String(120))  # local demo accounts, plaintext by design
    display_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(40))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    # For reviewers: which requirement tree node they are responsible for
    reviewer_node_id: Mapped[int | None] = mapped_column(ForeignKey("requirement_nodes.id"))
    # For students: which program version applies
    program_id: Mapped[int | None] = mapped_column(ForeignKey("programs.id"))

    department: Mapped[Department | None] = relationship()


# --------------------------------------------------------------------------- #
# Catalog / programs / requirement tree
# --------------------------------------------------------------------------- #
class Course(Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    half_credits: Mapped[int] = mapped_column(Integer)  # integer half-credits
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))


class Program(Base):
    """A training program version maintained by the college."""

    __tablename__ = "programs"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    version: Mapped[str] = mapped_column(String(40))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    nodes: Mapped[list["RequirementNode"]] = relationship(
        back_populates="program", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("name", "version", name="uq_program_version"),)


class RequirementNode(Base):
    """Controlled requirement tree.

    node_type:
      - all:      every child must be satisfied
      - at_least: at least ``min_groups`` child sub-groups satisfied
      - credits:  accepted courses must total >= min_half_credits half credits
      - leaf:     acceptance is driven by allowed course codes / substitutions
    """

    __tablename__ = "requirement_nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("requirement_nodes.id"))
    code: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(160))
    node_type: Mapped[str] = mapped_column(String(20))
    min_groups: Mapped[int | None] = mapped_column(Integer)
    min_half_credits: Mapped[int | None] = mapped_column(Integer)
    # leaf-only: comma separated allowed stable course codes
    allowed_course_codes: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    program: Mapped[Program] = relationship(back_populates="nodes")
    children: Mapped[list["RequirementNode"]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="RequirementNode.sort_order",
    )
    parent: Mapped["RequirementNode | None"] = relationship(
        back_populates="children", remote_side="RequirementNode.id"
    )

    __table_args__ = (
        UniqueConstraint("program_id", "code", name="uq_node_program_code"),
        CheckConstraint(
            "node_type in ('all','at_least','credits','leaf')", name="ck_node_type"
        ),
    )


# --------------------------------------------------------------------------- #
# Student grade facts
# --------------------------------------------------------------------------- #
class GradeFact(Base):
    """A grade fact for one student + one course code.

    Repeats are separate rows; the program rule says exactly one effective
    passing attempt counts. ``voided`` marks a fact whose basis was corrected
    (grade correction) after it had been relied upon.
    """

    __tablename__ = "grade_facts"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    course_code: Mapped[str] = mapped_column(String(30), index=True)
    status: Mapped[str] = mapped_column(String(20))  # passed / failed / in_progress / unknown
    half_credits: Mapped[int] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    term: Mapped[str] = mapped_column(String(20))
    recorded_day: Mapped[int] = mapped_column(Integer, default=0)  # demo day index
    voided: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        # Only one *live* fact per (student, course, attempt); voided rows are
        # retained as history and may share the attempt number.
        Index(
            "uq_grade_attempt_live",
            "student_id", "course_code", "attempt",
            unique=True,
            sqlite_where=text("voided = 0"),
        ),
        CheckConstraint(
            "status in ('passed','failed','in_progress','unknown')", name="ck_grade_status"
        ),
    )


# --------------------------------------------------------------------------- #
# Substitutions / exemptions (per-student, per-program, per-target requirement)
# --------------------------------------------------------------------------- #
class Substitution(Base):
    """Approved substitution: this student may use ``source_course_code`` for
    ``target_node_code`` under ``program_id``. Name similarity is never enough.
    """

    __tablename__ = "substitutions"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    target_node_code: Mapped[str] = mapped_column(String(40))
    source_course_code: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="approved")  # approved / revoked
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    revoked_day: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(200))


class Exemption(Base):
    """Approved exemption of a *required item* (a leaf). It removes the
    requirement to satisfy that item but grants NO credits."""

    __tablename__ = "exemptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    node_code: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="approved")
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    revoked_day: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(200))


# --------------------------------------------------------------------------- #
# Classification candidates & conditional approvals (candidate route)
# --------------------------------------------------------------------------- #
class ClassificationCandidate(Base):
    """A concrete proposal by student or counselor: use a specific course for
    a specific requirement leaf."""

    __tablename__ = "classification_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    node_code: Mapped[str] = mapped_column(String(40), index=True)
    course_code: Mapped[str] = mapped_column(String(30), index=True)
    status: Mapped[str] = mapped_column(String(30), default="proposed")
    # proposed / conditionally_approved / rejected / superseded / formalized
    submitted_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_day: Mapped[int] = mapped_column(Integer, default=0)
    decided_day: Mapped[int | None] = mapped_column(Integer)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decision_note: Mapped[str | None] = mapped_column(String(300))
    # Set when formalised inside a registrar review
    formal_review_id: Mapped[int | None] = mapped_column(ForeignKey("formal_reviews.id"))

    __table_args__ = (
        UniqueConstraint(
            "student_id", "program_id", "node_code", "course_code",
            name="uq_candidate_triple",
        ),
    )


class ConditionalApproval(Base):
    """Reviewer decision on an explicit course SET for a requirement node.

    Conditional = the set meets the node's own conditions, but no course is
    formally occupied until the registrar confirms a whole consistent
    allocation. Approvals are scoped to exactly the listed courses; they are
    not open-ended permission to swap in other courses later.
    """

    __tablename__ = "conditional_approvals"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    node_code: Mapped[str] = mapped_column(String(40), index=True)
    # comma separated course codes explicitly covered by this approval
    course_codes: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active / withdrawn
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    withdrawn_day: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(300))


# --------------------------------------------------------------------------- #
# Formal whole reviews (registrar) & formal usages
# --------------------------------------------------------------------------- #
class FormalReview(Base):
    """The registrar's whole-program pre-audit. A review only becomes
    ``confirmed`` when the entire allocation is simultaneously satisfiable."""

    __tablename__ = "formal_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    status: Mapped[str] = mapped_column(String(30), default="draft")
    # draft / confirmed / issued_basis_void
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    confirmed_day: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # snapshot of the allocation: list of {node_code, course_code}
    allocation_json: Mapped[str | None] = mapped_column(Text)
    result_note: Mapped[str | None] = mapped_column(String(500))
    # set when a later basis correction voids the basis this review relied on
    basis_voided_day: Mapped[int | None] = mapped_column(Integer)

    usages: Mapped[list["FormalUsage"]] = relationship(
        back_populates="review", cascade="all, delete-orphan"
    )


class FormalUsage(Base):
    """Exclusive formal usage: within one degree's confirmed allocation a
    course code appears at most once."""

    __tablename__ = "formal_usages"

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("formal_reviews.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    node_code: Mapped[str] = mapped_column(String(40))
    course_code: Mapped[str] = mapped_column(String(30))
    half_credits: Mapped[int] = mapped_column(Integer)

    review: Mapped[FormalReview] = relationship(back_populates="usages")

    __table_args__ = (
        UniqueConstraint(
            "student_id", "program_id", "course_code", name="uq_formal_one_use_per_course"
        ),
    )


# --------------------------------------------------------------------------- #
# Objections / corrections / audit trail
# --------------------------------------------------------------------------- #
class Objection(Base):
    """Student objection against an audit conclusion."""

    __tablename__ = "objections"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("formal_reviews.id"))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open / answered
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    answer: Mapped[str | None] = mapped_column(Text)
    answered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class CorrectionTodo(Base):
    """Opened when grade correction / program change / substitution withdrawal
    undermines the basis of an unconfirmed review, or after a confirmed review
    (original allocation is preserved, a correction todo is opened)."""

    __tablename__ = "correction_todos"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("formal_reviews.id"))
    kind: Mapped[str] = mapped_column(String(40))
    # grade_correction / program_change / substitution_revoked / exemption_revoked
    detail: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open / resolved
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    resolved_day: Mapped[int | None] = mapped_column(Integer)
    resolved_note: Mapped[str | None] = mapped_column(String(300))


class AuditLog(Base):
    """Every request / approval / withdrawal / formal confirmation / correction
    is recorded here so the timeline can be compared truthfully."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    day: Mapped[int] = mapped_column(Integer, default=0)
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# =========================================================================== #
# Feature 5: prerequisite rules / co-requisite closed groups / semester
# registration simulation (local-only, no real course-selection system).
#
# Three ledgers are kept strictly separate:
#   BasketItem   - saved plan only (拟修), consumes no seat and grants no credit
#   Enrollment   - formal registration in an actual teaching section (正式在册)
#   GradeFact    - confirmed earned results (真实已得分), unchanged by registration
# SeatHold and WithdrawalRecord are further separate ledgers for temporary seat
# reservation and real withdrawal respectively.
# =========================================================================== #
REG_TERM = "2026-2"


class PrereqRule(Base):
    """College-defined prerequisite rule for one target course + term.

    mode='all': every listed prerequisite course must have a CONFIRMED PASS
    mode='any': at least one listed prerequisite course has a confirmed pass.
    In-progress / pending-verification / failed / unknown facts never count.
    A cycle in the prerequisite graph is a RULE ERROR (the engine reports it),
    whereas a cycle in co-requisite relations is legal and collapses into one
    indivisible closed group.
    """

    __tablename__ = "prereq_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_code: Mapped[str] = mapped_column(String(30), index=True)  # target course
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM, index=True)
    mode: Mapped[str] = mapped_column(String(10), default="all")  # all / any
    prereq_codes: Mapped[str] = mapped_column(Text)  # comma-separated stable codes
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(String(300))
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    updated_day: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        UniqueConstraint("course_code", "term", name="uq_prereq_course_term"),
        CheckConstraint("mode in ('all','any')", name="ck_prereq_mode"),
    )


class CoReqGroup(Base):
    """A college-defined same-term co-requisite group: every member course must
    be registered together and the group can never be split. Overlapping groups
    are merged by union-find into one closed component (so A<->B and A-B-C
    cycles are solvable as one inseparable set)."""

    __tablename__ = "coreq_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM, index=True)
    member_codes: Mapped[str] = mapped_column(Text)  # comma-separated course codes
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(String(300))
    created_day: Mapped[int] = mapped_column(Integer, default=0)


class ClassSection(Base):
    """An actual teaching class of a course in a term: a fixed weekly time slot
    and finite seat capacity. Slots use day_of_week (1=Mon ... 7=Sun) plus
    inclusive period numbers; two sections overlap iff same day and their
    period ranges intersect."""

    __tablename__ = "class_sections"

    id: Mapped[int] = mapped_column(primary_key=True)
    section_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    course_code: Mapped[str] = mapped_column(String(30), index=True)
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM, index=True)
    teacher: Mapped[str | None] = mapped_column(String(120))
    day_of_week: Mapped[int] = mapped_column(Integer)
    start_period: Mapped[int] = mapped_column(Integer)
    end_period: Mapped[int] = mapped_column(Integer)
    room: Mapped[str | None] = mapped_column(String(80))
    capacity: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_day: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        CheckConstraint("day_of_week between 1 and 7", name="ck_section_day"),
        CheckConstraint("start_period >= 1 and end_period >= start_period",
                         name="ck_section_periods"),
        CheckConstraint("capacity >= 0", name="ck_section_capacity"),
    )


class BasketItem(Base):
    """One saved basket line pointing at a concrete teaching section. The basket
    is a saved PLAN only: it never holds seats and never adds earned credits."""

    __tablename__ = "basket_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM, index=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("class_sections.id"))
    added_day: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        UniqueConstraint("student_id", "section_id", name="uq_basket_student_section"),
    )


class PrereqException(Base):
    """Scoped prerequisite exception granted by the college. The scope is
    deliberately narrow: ONE student + ONE target course + ONE term. It only
    waives the prerequisite gate; it does not add credits and does not bypass
    co-requisite grouping, time conflicts or seat limits. Decisions and
    revocations are retained as evidence."""

    __tablename__ = "prereq_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    course_code: Mapped[str] = mapped_column(String(30), index=True)
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # pending / approved / rejected / revoked
    reason: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_day: Mapped[int | None] = mapped_column(Integer)
    decision_note: Mapped[str | None] = mapped_column(String(300))
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    revoked_day: Mapped[int | None] = mapped_column(Integer)
    revoke_note: Mapped[str | None] = mapped_column(String(300))

    __table_args__ = (
        CheckConstraint(
            "status in ('pending','approved','rejected','revoked')",
            name="ck_exception_status",
        ),
        Index("ix_exception_scope", "student_id", "course_code", "term"),
    )


class GroupRelease(Base):
    """College confirmation that the co-requisite binding of a closed component
    is released for this student + term (e.g. the college confirms dropping B
    while keeping A is acceptable). Scoped and revocable."""

    __tablename__ = "group_releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM)
    group_key: Mapped[str] = mapped_column(String(120))
    group_title: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="approved")  # approved/revoked
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    revoked_day: Mapped[int | None] = mapped_column(Integer)
    revoke_note: Mapped[str | None] = mapped_column(String(300))


class SubmitBatch(Base):
    """One formal submission under the platform's single chosen protocol:
    register per indivisible co-requisite closed component, with the student's
    explicit acknowledgement of partial success and of the group list.
    ``client_submit_id`` is the idempotency key so an unknown reply can be
    resolved by querying the batch number instead of occupying seats again."""

    __tablename__ = "submit_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM)
    protocol: Mapped[str] = mapped_column(String(40), default="grouped_partial")
    client_submit_id: Mapped[str] = mapped_column(String(80))
    consent_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_groups_json: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="completed")
    # completed (all groups settled) / all_failed; per-group status lives below
    summary_json: Mapped[str | None] = mapped_column(Text)
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    group_results: Mapped[list["GroupSubmission"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("student_id", "client_submit_id", name="uq_submit_idem"),
    )


class GroupSubmission(Base):
    """Outcome of ONE closed component inside a batch. Every attempt is kept —
    a failed group (e.g. A blocked by an in-progress prerequisite) remains as
    the old rejection basis even after a later approved exception succeeds."""

    __tablename__ = "group_submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("submit_batches.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    group_key: Mapped[str] = mapped_column(String(120), index=True)
    group_title: Mapped[str] = mapped_column(String(200))
    course_codes_json: Mapped[str] = mapped_column(Text)
    section_ids_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30))  # succeeded / already_enrolled / failed
    reasons_json: Mapped[str | None] = mapped_column(Text)
    enrollment_ids_json: Mapped[str | None] = mapped_column(Text)
    hold_ids_json: Mapped[str | None] = mapped_column(Text)
    created_day: Mapped[int] = mapped_column(Integer, default=0)

    batch: Mapped[SubmitBatch] = relationship(back_populates="group_results")


class SeatHold(Base):
    """Temporary seat reservation ledger, recorded separately from formal
    enrollments and real withdrawals.

    purpose='submit'          : created and converted to Enrollment inside the
                                same atomic group transaction (lifecycle kept)
    purpose='whole_rehearsal' : the all-or-nothing basket boundary rehearsal;
                                every hold is released when the whole basket is
                                not ready (or after a successful dry run).
    """

    __tablename__ = "seat_holds"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("class_sections.id"), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("submit_batches.id"))
    group_key: Mapped[str | None] = mapped_column(String(120))
    purpose: Mapped[str] = mapped_column(String(30), default="submit")
    status: Mapped[str] = mapped_column(String(20), default="holding")
    # holding / converted / released
    reason: Mapped[str | None] = mapped_column(Text)
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_day: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint(
            "status in ('holding','converted','released')", name="ck_hold_status"
        ),
        CheckConstraint(
            "purpose in ('submit','whole_rehearsal')", name="ck_hold_purpose"
        ),
    )


class Enrollment(Base):
    """Formal in-term registration (正式在册) in a concrete teaching section.
    This is NOT an earned credit: the student's real results remain the
    GradeFact ledger, and next-term courses have no passing grade yet."""

    __tablename__ = "enrollments"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("class_sections.id"), index=True)
    course_code: Mapped[str] = mapped_column(String(30), index=True)
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM, index=True)
    group_key: Mapped[str] = mapped_column(String(120), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("submit_batches.id"))
    group_submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("group_submissions.id")
    )
    status: Mapped[str] = mapped_column(String(20), default="enrolled")  # enrolled/withdrawn
    created_day: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    withdrawn_day: Mapped[int | None] = mapped_column(Integer)
    withdraw_kind: Mapped[str | None] = mapped_column(String(40))

    __table_args__ = (
        Index(
            "uq_enrollment_live", "student_id", "section_id", unique=True,
            sqlite_where=text("status = 'enrolled'"),
        ),
        CheckConstraint("status in ('enrolled','withdrawn')", name="ck_enrollment_status"),
    )


class WithdrawalRecord(Base):
    """Real withdrawal ledger — distinct from SeatHold release and from the
    Enrollment status flip. Kinds:
      student_withdraw   : the student initiated withdrawal of one member
      cascade_withdraw   : co-requisite integrity forced the whole closed group out
      replacement        : old section withdrawn while a legal replacement
                           section of the same course is registered
      college_release    : withdrawn under an approved college group release
    """

    __tablename__ = "withdrawal_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("class_sections.id"))
    course_code: Mapped[str] = mapped_column(String(30))
    term: Mapped[str] = mapped_column(String(20), default=REG_TERM)
    kind: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text)
    day: Mapped[int] = mapped_column(Integer, default=0)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

