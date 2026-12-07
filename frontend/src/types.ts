export type Role =
  | 'student'
  | 'counselor'
  | 'college_admin'
  | 'requirement_reviewer'
  | 'registrar'

export interface User {
  id: number
  username: string
  display_name: string
  role: Role
  department_id: number | null
  reviewer_node_id: number | null
  program_id: number | null
}

export interface Course {
  id: number
  code: string
  name: string
  half_credits: number
}

export interface RequirementNode {
  id: number
  code: string
  title: string
  node_type: 'all' | 'at_least' | 'credits' | 'leaf'
  parent_id: number | null
  min_groups: number | null
  min_half_credits: number | null
  allowed_course_codes: string | null
  sort_order: number
}

export interface GradeFact {
  id: number
  student_id: number
  course_code: string
  status: 'passed' | 'failed' | 'in_progress' | 'unknown'
  half_credits: number
  attempt: number
  term: string
  recorded_day: number
  voided: boolean
  note: string | null
}

export interface Candidate {
  id: number
  student_id: number
  program_id: number
  node_code: string
  course_code: string
  status: string
  submitted_by: number
  submitted_day: number
  decided_day: number | null
  decision_note: string | null
}

export interface CandidateStage {
  candidate_id: number
  node_code: string
  course_code: string
  status: string
  stage: string
  next_step: string
  submitted_day: number
  decided_day: number | null
  note: string | null
}

export interface Approval {
  id: number
  student_id: number
  program_id: number
  node_code: string
  course_codes: string
  status: string
  reviewer_id: number
  created_day: number
  withdrawn_day: number | null
  note: string | null
}

export interface TreeNodeResult {
  code: string
  title: string
  node_type: string
  satisfied: boolean
  half_credits: number
  half_credit_gap: number | null
  reason: string
  exempted: boolean
  courses: string[]
  children: TreeNodeResult[]
  min_half_credits?: number | null
}

export interface FormalReview {
  id: number
  student_id: number
  program_id: number
  status: string
  created_day: number
  confirmed_day: number | null
  allocation_json: string | null
  result_note: string | null
  basis_voided_day: number | null
}

export interface CorrectionTodo {
  id: number
  student_id: number
  review_id: number | null
  kind: string
  detail: string
  status: string
  created_day: number
}

export interface Objection {
  id: number
  student_id: number
  review_id: number | null
  content: string
  status: string
  created_day: number
  answer: string | null
}

export interface AuditLog {
  id: number
  student_id: number | null
  actor_id: number
  day: number
  action: string
  detail: string
}

export interface Substitution {
  id: number
  student_id: number
  program_id: number
  target_node_code: string
  source_course_code: string
  status: string
  created_day: number
  revoked_day: number | null
  reason: string | null
}

export interface Exemption {
  id: number
  student_id: number
  program_id: number
  node_code: string
  status: string
  created_day: number
  revoked_day: number | null
  reason: string | null
}

export interface LeafInfo {
  code: string
  title: string
  allowed_codes: string[]
  substituted_codes: string[]
  approved_codes: string[]
}

export interface AuditState {
  student_id: number
  program_id: number
  passed_courses: { course_code: string; half_credits: number; attempt: number; term: string }[]
  in_progress_courses: string[]
  formal_allocation: Record<string, string[]>
  tree_results: TreeNodeResult[]
  leaves_info?: LeafInfo[]
  problems: string[]
  formal_reviews: FormalReview[]
  correction_todos: CorrectionTodo[]
}

// --------------------------------------------------------------------------- //
// Feature 5: prerequisite / co-requisite / semester registration simulation
// --------------------------------------------------------------------------- //
export interface RegSection {
  id: number
  section_no: string
  course_code: string
  course_name: string
  half_credits: number | null
  credits: number | null
  term: string
  teacher: string | null
  day_of_week: number
  start_period: number
  end_period: number
  slot_text: string
  room: string | null
  capacity: number
  enrolled: number
  holding: number
  remaining: number
  active: boolean
  already_enrolled?: boolean
}

export interface PrereqItem {
  code: string
  satisfied: boolean
  state: 'passed' | 'in_progress' | 'failed' | 'unknown' | 'missing' | string
  fact_id: number | null
  term: string | null
  attempt: number | null
  recorded_day: number | null
  detail: string
}

export interface PrereqEvidence {
  course_code: string
  mode: 'all' | 'any' | null
  rule_cycle: string[] | null
  items: PrereqItem[]
  waived_by_exception_id: number | null
  ok: boolean
  reason: string
}

export interface PrereqRule {
  id: number
  course_code: string
  term: string
  mode: 'all' | 'any'
  prereq_course_codes: string[]
  active: boolean
  note: string | null
  created_day: number
}

export interface CoreqGroup {
  id: number
  code: string
  title: string
  term: string
  member_codes: string[]
  active: boolean
  note: string | null
  created_day: number
}

export interface RegComponent {
  key: string
  title: string
  members: string[]
  group_codes: string[]
  is_coreq: boolean
}

export interface RegRulesResponse {
  term: string
  prereq_rules: PrereqRule[]
  coreq_groups: CoreqGroup[]
  components: RegComponent[]
  prereq_cycles: string[][]
  cycle_error: boolean
}

export interface ConflictPair {
  a: { section_no: string; course_code: string; slot_text: string; source: string }
  b: { section_no: string; course_code: string; slot_text: string; source: string }
  reason: string
}

export interface RegGroupCheck {
  key: string
  title: string
  is_coreq: boolean
  group_codes: string[]
  members: string[]
  selected_codes: string[]
  missing_members: string[]
  sections: RegSection[]
  prereq: Record<string, PrereqEvidence>
  conflicts: ConflictPair[]
  reasons: string[]
  eligible: boolean
  already_enrolled_all: boolean
}

export interface BasketReport {
  student_id: number
  term: string
  groups: RegGroupCheck[]
  conflicts: ConflictPair[]
  problems: string[]
  eligible_all: boolean
  ledger: {
    earned_half_credits: number
    earned_credits: number
    enrolled_half_credits: number
    enrolled_credits: number
    basket_half_credits: number
    basket_credits: number
  }
  basket_count: number
}

export interface BasketItem {
  id: number
  student_id: number
  term: string
  section_id: number
  added_day: number
  note: string | null
  section: RegSection
}

export interface RegEnrollment {
  id: number
  student_id: number
  section_id: number
  section_no: string | null
  course_code: string
  course_name: string
  credits: number | null
  half_credits: number | null
  term: string
  slot_text: string | null
  room: string | null
  teacher: string | null
  group_key: string
  batch_id: number | null
  status: 'enrolled' | 'withdrawn' | string
  created_day: number
  withdrawn_day: number | null
  withdraw_kind: string | null
}

export interface WithdrawalRecord {
  id: number
  enrollment_id: number
  student_id: number
  section_id: number
  course_code: string
  term: string
  kind: string
  reason: string | null
  day: number
  actor_id: number
  created_at: string | null
  student_name?: string
}

export interface PrereqException {
  id: number
  student_id: number
  course_code: string
  term: string
  status: 'pending' | 'approved' | 'rejected' | 'revoked' | string
  reason: string | null
  requested_by: number
  created_day: number
  decided_by: number | null
  decided_day: number | null
  decision_note: string | null
  revoked_by: number | null
  revoked_day: number | null
  revoke_note: string | null
}

export interface GroupRelease {
  id: number
  student_id: number
  term: string
  group_key: string
  group_title: string | null
  status: 'approved' | 'revoked' | string
  reason: string
  created_by: number
  created_day: number
  revoked_by: number | null
  revoked_day: number | null
  revoke_note: string | null
}

export interface GroupSubmission {
  id: number
  group_key: string
  group_title: string
  course_codes: string[]
  section_ids: number[]
  status: 'succeeded' | 'already_enrolled' | 'failed' | string
  reasons: string[]
  enrollment_ids: number[]
  hold_ids: number[]
  created_day: number
}

export interface SubmitBatch {
  id: number
  batch_no: string
  student_id: number
  term: string
  protocol: string
  client_submit_id: string
  consent_partial: boolean
  consent_group_keys: string[]
  status: string
  summary: Record<string, number>
  created_day: number
  created_at: string | null
  groups: GroupSubmission[]
}

export interface SeatHold {
  id: number
  student_id: number
  section_id: number
  group_key: string | null
  purpose: 'submit' | 'whole_rehearsal' | string
  status: 'holding' | 'converted' | 'released' | string
  reason: string | null
  batch_id: number | null
  created_day: number
  resolved_day: number | null
  student_name?: string
  section_no?: string
}

export interface RegOverview {
  term: string
  basket: BasketItem[]
  precheck: BasketReport
  enrollments: RegEnrollment[]
  withdrawals: WithdrawalRecord[]
  exceptions: PrereqException[]
  group_releases: GroupRelease[]
  batches: SubmitBatch[]
  holds: SeatHold[]
}

export interface SimOverview {
  term: string
  sections: RegSection[]
  cycles: string[][]
  batches: SubmitBatch[]
  holds: SeatHold[]
  withdrawals: WithdrawalRecord[]
  exceptions_pending: PrereqException[]
  group_releases: GroupRelease[]
}

export interface SectionRoster {
  section: RegSection
  roster: {
    enrollment_id: number
    student_id: number
    username: string | null
    display_name: string
    group_key: string
    batch_id: number | null
    created_day: number
  }[]
}
