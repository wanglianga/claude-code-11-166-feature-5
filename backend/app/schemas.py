"""Pydantic request/response schemas."""
from __future__ import annotations

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
class LoginIn(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str
    department_id: int | None = None
    reviewer_node_id: int | None = None
    program_id: int | None = None

    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Catalog / programs
# --------------------------------------------------------------------------- #
class CourseIn(BaseModel):
    code: str
    name: str
    half_credits: int = Field(ge=1)


class CourseOut(CourseIn):
    id: int
    model_config = {"from_attributes": True}


class NodeIn(BaseModel):
    code: str
    title: str
    node_type: str
    parent_code: str | None = None
    min_groups: int | None = None
    min_half_credits: int | None = None
    allowed_course_codes: str | None = None
    sort_order: int = 0


class NodeOut(BaseModel):
    id: int
    code: str
    title: str
    node_type: str
    parent_id: int | None
    min_groups: int | None
    min_half_credits: int | None
    allowed_course_codes: str | None
    sort_order: int
    model_config = {"from_attributes": True}


class ProgramIn(BaseModel):
    name: str
    version: str
    department_id: int


class ProgramOut(BaseModel):
    id: int
    name: str
    version: str
    department_id: int
    active: bool
    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Grade facts
# --------------------------------------------------------------------------- #
class GradeIn(BaseModel):
    student_id: int
    course_code: str
    status: str  # passed / failed / in_progress / unknown
    half_credits: int = Field(ge=1)
    attempt: int = Field(ge=1, default=1)
    term: str = "2026-1"
    recorded_day: int = 0
    note: str | None = None


class GradeOut(GradeIn):
    id: int
    voided: bool
    model_config = {"from_attributes": True}


class GradeCorrectionIn(BaseModel):
    grade_fact_id: int
    new_status: str
    note: str | None = None


# --------------------------------------------------------------------------- #
# Substitutions / exemptions
# --------------------------------------------------------------------------- #
class SubstitutionIn(BaseModel):
    student_id: int
    target_node_code: str
    source_course_code: str
    reason: str | None = None


class SubstitutionOut(SubstitutionIn):
    id: int
    program_id: int
    status: str
    created_day: int
    revoked_day: int | None
    model_config = {"from_attributes": True}


class ExemptionIn(BaseModel):
    student_id: int
    node_code: str
    reason: str | None = None


class ExemptionOut(ExemptionIn):
    id: int
    program_id: int
    status: str
    created_day: int
    revoked_day: int | None
    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Candidates / approvals
# --------------------------------------------------------------------------- #
class CandidateIn(BaseModel):
    student_id: int
    node_code: str
    course_code: str
    day: int = 0


class CandidateOut(BaseModel):
    id: int
    student_id: int
    program_id: int
    node_code: str
    course_code: str
    status: str
    submitted_by: int
    submitted_day: int
    decided_day: int | None
    decision_note: str | None
    model_config = {"from_attributes": True}


class ReviewDecisionIn(BaseModel):
    candidate_id: int
    approve: bool
    note: str | None = None
    day: int = 0


class ApprovalWithdrawIn(BaseModel):
    approval_id: int
    day: int = 0
    note: str | None = None


class ApprovalOut(BaseModel):
    id: int
    student_id: int
    program_id: int
    node_code: str
    course_codes: str
    status: str
    reviewer_id: int
    created_day: int
    withdrawn_day: int | None
    note: str | None
    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Formal review
# --------------------------------------------------------------------------- #
class AllocationEntry(BaseModel):
    node_code: str
    course_codes: list[str]


class FormalReviewIn(BaseModel):
    student_id: int
    allocation: list[AllocationEntry]
    day: int = 0


class FormalReviewOut(BaseModel):
    id: int
    student_id: int
    program_id: int
    status: str
    created_day: int
    confirmed_day: int | None
    allocation_json: str | None
    result_note: str | None
    basis_voided_day: int | None
    model_config = {"from_attributes": True}


class ObjectionIn(BaseModel):
    content: str
    review_id: int | None = None
    day: int = 0


class ObjectionOut(ObjectionIn):
    id: int
    student_id: int
    status: str
    created_day: int
    answer: str | None
    model_config = {"from_attributes": True}


class CorrectionOut(BaseModel):
    id: int
    student_id: int
    review_id: int | None
    kind: str
    detail: str
    status: str
    created_day: int
    resolved_day: int | None
    resolved_note: str | None
    model_config = {"from_attributes": True}


class AuditLogOut(BaseModel):
    id: int
    student_id: int | None
    actor_id: int
    day: int
    action: str
    detail: str
    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Feature 5: prerequisite / co-requisite / semester registration simulation
# --------------------------------------------------------------------------- #
REG_TERM_DEFAULT = "2026-2"


class BasketAddIn(BaseModel):
    student_id: int
    section_id: int
    day: int = 0


class BasketGroupAddIn(BaseModel):
    student_id: int
    group_code: str
    term: str = REG_TERM_DEFAULT
    day: int = 0


class BasketPrecheckIn(BaseModel):
    student_id: int
    term: str = REG_TERM_DEFAULT


class WholeRehearsalIn(BaseModel):
    student_id: int
    term: str = REG_TERM_DEFAULT
    day: int = 0


class RegistrationSubmitIn(BaseModel):
    student_id: int
    term: str = REG_TERM_DEFAULT
    client_submit_id: str | None = None
    consent_partial: bool = False
    consent_group_keys: list[str] = Field(default_factory=list)
    day: int = 0


class WithdrawIn(BaseModel):
    reason: str | None = None
    resolution: str = "cascade"  # cascade / replace
    new_section_id: int | None = None
    day: int = 0


class ExceptionApplyIn(BaseModel):
    student_id: int
    course_code: str
    term: str = REG_TERM_DEFAULT
    reason: str | None = None
    day: int = 0


class ExceptionDecisionIn(BaseModel):
    approve: bool
    note: str | None = None
    day: int = 0


class ExceptionRevokeIn(BaseModel):
    note: str | None = None
    day: int = 0


class GroupReleaseIn(BaseModel):
    student_id: int
    term: str = REG_TERM_DEFAULT
    group_key: str
    group_title: str | None = None
    reason: str
    day: int = 0


class GroupReleaseRevokeIn(BaseModel):
    note: str | None = None
    day: int = 0


class PrereqRuleIn(BaseModel):
    course_code: str
    mode: str = "all"  # all / any
    prereq_course_codes: list[str] = Field(min_length=1)
    term: str = REG_TERM_DEFAULT
    note: str | None = None
    day: int = 0


class CoReqGroupIn(BaseModel):
    code: str
    title: str
    member_codes: list[str] = Field(min_length=2)
    term: str = REG_TERM_DEFAULT
    note: str | None = None
    day: int = 0


class SectionIn(BaseModel):
    section_no: str
    course_code: str
    term: str = REG_TERM_DEFAULT
    teacher: str | None = None
    day_of_week: int = Field(ge=1, le=7)
    start_period: int = Field(ge=1)
    end_period: int = Field(ge=1)
    room: str | None = None
    capacity: int = Field(ge=0)
    day: int = 0
