"""Idempotent demo seed: fictional departments, local accounts, one program
with a controlled requirement tree, and grade facts covering every scenario
the task asks to be demonstrable."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import Base, engine
from .models import (
    BasketItem,
    ClassSection,
    ClassificationCandidate,
    CoReqGroup,
    Course,
    Department,
    Enrollment,
    GradeFact,
    PrereqRule,
    Program,
    RequirementNode,
    Substitution,
    User,
)

REG_TERM = "2026-2"


def init_db() -> None:
    Base.metadata.create_all(engine)
    from .database import SessionLocal
    db = SessionLocal()
    try:
        if db.scalars(select(User)).first() is not None:
            return
        _seed(db)
        db.commit()
    finally:
        db.close()


def _add_grade(db, student_id, code, status, half, attempt, term, day, note=None):
    db.add(GradeFact(
        student_id=student_id, course_code=code, status=status,
        half_credits=half, attempt=attempt, term=term,
        recorded_day=day, note=note,
    ))


def _seed(db: Session) -> None:
    # --------------------------------------------------------------- departments
    d1 = Department(code="FICT", name="虚构智能科学与技术学院")
    d2 = Department(code="FHUM", name="虚构人文与通识学院")
    db.add_all([d1, d2])
    db.flush()

    # --------------------------------------------------------------- courses
    courses = [
        Course(code="X101", name="跨学科方法论", half_credits=6, department_id=d1.id),
        Course(code="Y102", name="数理基础", half_credits=6, department_id=d1.id),
        Course(code="Z103", name="前沿专题研讨", half_credits=6, department_id=d1.id),
        Course(code="H050", name="人文工坊（半学分）", half_credits=1, department_id=d2.id),
        Course(code="H051", name="科技伦理研讨（半学分）", half_credits=1, department_id=d2.id),
        Course(code="H052", name="学术写作（半学分）", half_credits=1, department_id=d2.id),
        Course(code="R201", name="程序设计实践", half_credits=6, department_id=d1.id),
        # 同名不同课号：两门“独立研究”互不等价
        Course(code="N301", name="独立研究", half_credits=4, department_id=d1.id),
        Course(code="N302", name="独立研究", half_credits=4, department_id=d2.id),
        Course(code="S401", name="校外实践学分课", half_credits=4, department_id=d1.id),
    ]
    db.add_all(courses)

    # --------------------------------------------------------------- program tree
    prog = Program(name="智能科技与人文交叉培养方案", version="2024版",
                   department_id=d1.id, active=True)
    db.add(prog)
    db.flush()

    def node(**kw):
        n = RequirementNode(program_id=prog.id, **kw)
        db.add(n)
        db.flush()
        return n

    root = node(code="ROOT", title="毕业要求总纲", node_type="all", sort_order=0)
    foundation = node(code="FOUNDATION", title="基础必修（至少3学分）",
                      node_type="credits", min_half_credits=6,
                      parent_id=root.id, sort_order=1)
    f_leaf = node(code="FOUNDATION_LEAF", title="基础课认可叶子（允许 X101、Y102）",
                  node_type="leaf", allowed_course_codes="X101,Y102",
                  parent_id=foundation.id, sort_order=0)
    elective = node(code="ELECTIVE", title="选修（至少3学分）",
                    node_type="credits", min_half_credits=6,
                    parent_id=root.id, sort_order=2)
    e_leaf = node(code="ELECTIVE_LEAF", title="选修课认可叶子（允许 X101、Z103）",
                  node_type="leaf", allowed_course_codes="X101,Z103",
                  parent_id=elective.id, sort_order=0)
    atleast = node(code="AT_LEAST", title="至少完成1个子组（叶子直接挂在该节点下）",
                   node_type="at_least", min_groups=1,
                   parent_id=root.id, sort_order=3)
    ga_leaf = node(code="GROUP_A_LEAF", title="子组A叶子（允许 H050、H052 半学分课）",
                   node_type="leaf", allowed_course_codes="H050,H052",
                   parent_id=atleast.id, sort_order=0)
    gb_leaf = node(code="GROUP_B_LEAF", title="子组B叶子（允许 H051、N301）",
                   node_type="leaf", allowed_course_codes="H051,N301",
                   parent_id=atleast.id, sort_order=1)

    # --------------------------------------------------------------- users
    linxiao = User(username="linxiao", password="123456", display_name="林晓（学生）",
                   role="student", department_id=d1.id, program_id=prog.id)
    wangmian = User(username="wangmian", password="123456", display_name="王勉（学生·边界案例）",
                    role="student", department_id=d1.id, program_id=prog.id)
    sudao = User(username="sudao", password="123456", display_name="苏辅导员",
                 role="counselor", department_id=d1.id)
    chen = User(username="chenadmin", password="123456", display_name="陈老师（学院管理员）",
                role="college_admin", department_id=d1.id)
    zhou = User(username="zhoufj", password="123456", display_name="周老师（基础审核员）",
                role="requirement_reviewer", department_id=d1.id,
                reviewer_node_id=foundation.id)
    wu = User(username="wuxx", password="123456", display_name="吴老师（选修审核员）",
              role="requirement_reviewer", department_id=d1.id,
              reviewer_node_id=elective.id)
    zheng = User(username="zhengjw", password="123456", display_name="郑老师（教务处）",
                 role="registrar", department_id=d1.id)
    sun = User(username="sunqt", password="123456", display_name="孙老师（子组审核员）",
               role="requirement_reviewer", department_id=d1.id,
               reviewer_node_id=atleast.id)
    db.add_all([linxiao, wangmian, sudao, chen, zhou, wu, zheng, sun])
    db.flush()

    # --------------------------------------------------------------- grade facts
    # Main scenario (the task's X/Y/Z example): X & Y passed on day 0, Z in progress.
    _add_grade(db, linxiao.id, "X101", "passed", 6, 1, "2025-2", 0)
    _add_grade(db, linxiao.id, "Y102", "passed", 6, 1, "2025-2", 0)
    _add_grade(db, linxiao.id, "Z103", "in_progress", 6, 1, "2026-1", 0)
    # unknown-status fact to show the fourth grade state
    _add_grade(db, linxiao.id, "H050", "unknown", 1, 1, "2025-1", 0,
               note="成绩尚未录入，状态未知")
    # one passed half-credit course so the at_least group can be satisfied
    _add_grade(db, linxiao.id, "H051", "passed", 1, 1, "2025-1", 0)

    # Edge-case student: half credits, repeat (one effective pass), same-name
    # different codes, failed/unknown states.
    _add_grade(db, wangmian.id, "H050", "passed", 1, 1, "2025-1", 0)
    _add_grade(db, wangmian.id, "H052", "passed", 1, 1, "2025-1", 0)
    _add_grade(db, wangmian.id, "H051", "passed", 1, 1, "2025-1", 0)
    _add_grade(db, wangmian.id, "Z103", "passed", 6, 1, "2025-2", 1)
    _add_grade(db, wangmian.id, "R201", "failed", 6, 1, "2025-1", 0,
               note="第一次重修前未通过")
    _add_grade(db, wangmian.id, "R201", "passed", 6, 2, "2025-2", 1,
               note="重修后有效通过，按方案只计一次")
    _add_grade(db, wangmian.id, "N301", "passed", 4, 1, "2025-2", 1)
    _add_grade(db, wangmian.id, "N302", "passed", 4, 1, "2025-2", 1,
               note="与 N301 同名但课号不同，不能按名字近似放行")
    _add_grade(db, wangmian.id, "S401", "passed", 4, 1, "2025-2", 1)
    _add_grade(db, wangmian.id, "X101", "in_progress", 6, 1, "2026-1", 2,
               note="在修不计为已得")

    # Per-student approved substitutions for the edge-case student. S401 alone
    # is only 2 credits, so R201 (the repeated-then-passed course) is also
    # approved to reach the 3-credit foundation threshold.
    db.add_all([
        Substitution(
            student_id=wangmian.id, program_id=prog.id,
            target_node_code="FOUNDATION_LEAF", source_course_code="S401",
            status="approved", created_day=1,
            reason="校外实践经学院批准替代基础课叶子（仅对本生、本方案有效）",
        ),
        Substitution(
            student_id=wangmian.id, program_id=prog.id,
            target_node_code="FOUNDATION_LEAF", source_course_code="R201",
            status="approved", created_day=1,
            reason="重修有效通过的实践课经批准计入基础课叶子",
        ),
    ])

    # --------------------------------------------------------------- feature 5:
    # prerequisites / co-requisite closed groups / semester registration sim
    _seed_registration(db, d1, prog.id, chen.id)


def _seed_registration(db: Session, d1: Department, program_id: int,
                       college_admin_id: int) -> None:
    """Deterministic dataset for the registration task's named scenarios:

    heyao ............ headline A/B/C/X story (basket pre-seeded)
    chenmo ........... already occupies the last seat of A101/B102/C103-01
    gaofei/sulin ..... two windows racing for the last RACE_AB seats
    tuiyu ............ withdraw cascade / legal replacement / college release
    luyao ............ overlapping LOOP_AB + LOOP_BC -> 3-course closed ring
    anqing ........... ATOM_AB group whose second section has capacity 0
    """
    term = REG_TERM
    d2 = db.scalar(select(Department).where(Department.code == "FHUM"))
    d2_id = d2.id if d2 is not None else d1.id

    # ------------------------------------------------------------- courses
    reg_courses = [
        Course(code="A101", name="协同系统设计（联修A）", half_credits=6, department_id=d1.id),
        Course(code="B102", name="并行算法设计（联修B）", half_credits=6, department_id=d1.id),
        Course(code="C103", name="编译原理（独立C）", half_credits=6, department_id=d1.id),
        Course(code="X104", name="程序设计基础（先修X）", half_credits=6, department_id=d1.id),
        Course(code="MATH101", name="高等数学（跨学期先修）", half_credits=8, department_id=d1.id),
        Course(code="MATH201", name="线性代数进阶", half_credits=6, department_id=d1.id),
        Course(code="MATH202", name="概率统计（任选先修）", half_credits=4, department_id=d1.id),
        # 同名不同课号：两门“数据库系统”（分属不同学院）是不同课程，先修要求也不同
        Course(code="DB301", name="数据库系统", half_credits=6, department_id=d1.id),
        Course(code="DB302", name="数据库系统", half_credits=6, department_id=d2_id),
        Course(code="L301", name="闭环联修·甲", half_credits=4, department_id=d1.id),
        Course(code="L302", name="闭环联修·乙", half_credits=4, department_id=d1.id),
        Course(code="L303", name="闭环联修·丙", half_credits=4, department_id=d1.id),
        Course(code="R101", name="抢座联修·甲", half_credits=4, department_id=d1.id),
        Course(code="R102", name="抢座联修·乙", half_credits=4, department_id=d1.id),
        Course(code="W101", name="退补选联修·甲", half_credits=4, department_id=d1.id),
        Course(code="W102", name="退补选联修·乙", half_credits=4, department_id=d1.id),
        Course(code="AT101", name="原子成组演练·甲", half_credits=4, department_id=d1.id),
        Course(code="AT102", name="原子成组演练·乙", half_credits=4, department_id=d1.id),
        # 先修循环规则错误样例（课程本身不开教学班）
        Course(code="CY101", name="循环先修样例·甲", half_credits=2, department_id=d1.id),
        Course(code="CY102", name="循环先修样例·乙", half_credits=2, department_id=d1.id),
    ]
    db.add_all(reg_courses)
    db.flush()

    # ------------------------------------------------------------- students
    def reg_user(username: str, display: str) -> User:
        u = User(username=username, password="123456", display_name=display,
                 role="student", department_id=d1.id, program_id=program_id)
        db.add(u)
        db.flush()
        return u

    heyao = reg_user("heyao", "何瑶（学生·登记主剧本）")
    chenmo = reg_user("chenmo", "陈默（学生·已占AB/C末座）")
    gaofei = reg_user("gaofei", "高飞（学生·抢座窗口1）")
    sulin = reg_user("sulin", "苏琳（学生·抢座窗口2）")
    tuiyu = reg_user("tuiyu", "屠宇（学生·退补选演练）")
    luyao = reg_user("luyao", "陆遥（学生·三课闭环）")
    anqing = reg_user("anqing", "安庆（学生·原子成组）")

    # Heyao's real grade facts (the earned-credit ledger):
    # MATH101 confirmed passed back in 2024-1 (cross-term evidence);
    # X104 is still in progress this term -> never counts as passed.
    db.add_all([
        GradeFact(student_id=heyao.id, course_code="MATH101", status="passed",
                  half_credits=8, attempt=1, term="2024-1", recorded_day=0,
                  note="2024 秋季学期已确认通过课次（跨学期先修证据）"),
        GradeFact(student_id=heyao.id, course_code="X104", status="in_progress",
                  half_credits=6, attempt=1, term="2026-1", recorded_day=3,
                  note="本学期在修，尚未确认通过；在修/待核不能当通过"),
    ])

    # ------------------------------------------------------------- sections
    # (section_no, course_code, teacher, weekday 1=Mon, start, end, room, cap)
    section_specs = [
        ("A101-01", "A101", "陈立（虚构）", 1, 1, 2, "教A-101", 2),
        ("B102-01", "B102", "林澜（虚构）", 3, 3, 4, "教A-203", 2),
        ("B102-02", "B102", "林澜（虚构）", 4, 7, 8, "教B-305", 3),
        ("C103-01", "C103", "周舟（虚构）", 5, 5, 6, "教A-301", 1),
        ("C103-02", "C103", "周舟（虚构）", 1, 1, 2, "教C-102", 3),  # 与 A101-01 同时段
        ("MATH201-01", "MATH201", "赵数（虚构）", 2, 1, 2, "教D-101", 40),
        ("MATH202-01", "MATH202", "赵数（虚构）", 2, 3, 4, "教D-102", 40),
        ("DB301-01", "DB301", "钱据（虚构）", 2, 5, 6, "教E-101", 30),
        ("DB302-01", "DB302", "孙工（虚构）", 6, 1, 2, "教E-201", 30),
        ("L301-01", "L301", "闭环师甲", 1, 3, 4, "教F-101", 20),
        ("L302-01", "L302", "闭环师乙", 2, 5, 6, "教F-102", 20),
        ("L303-01", "L303", "闭环师丙", 3, 1, 2, "教F-103", 20),
        ("R101-01", "R101", "竞速师甲", 1, 5, 6, "教G-101", 1),
        ("R102-01", "R102", "竞速师乙", 2, 7, 8, "教G-102", 1),
        ("W101-01", "W101", "退补师甲", 4, 1, 2, "教H-101", 5),
        ("W102-01", "W102", "退补师乙", 5, 1, 2, "教H-102", 5),
        ("W102-02", "W102", "退补师乙", 5, 3, 4, "教H-103", 5),
        ("AT101-01", "AT101", "原子师甲", 6, 3, 4, "教I-101", 2),
        ("AT102-01", "AT102", "原子师乙", 6, 5, 6, "教I-102", 0),
    ]
    sections: dict[str, ClassSection] = {}
    for no, code, teacher, day, sp, ep, room, cap in section_specs:
        s = ClassSection(section_no=no, course_code=code, term=term, teacher=teacher,
                         day_of_week=day, start_period=sp, end_period=ep, room=room,
                         capacity=cap, active=True, created_day=0)
        db.add(s)
        db.flush()
        sections[no] = s

    # ------------------------------------------------------- prereq rules
    db.add_all([
        PrereqRule(course_code="A101", term=term, mode="all", prereq_codes="X104",
                   note="A 的先修 X 必须有已确认通过课次；在修/待核不能当通过", created_day=0),
        PrereqRule(course_code="MATH201", term=term, mode="all", prereq_codes="MATH101",
                   note="跨学期先修：2024-1 通过的 MATH101 仍有效", created_day=0),
        PrereqRule(course_code="MATH202", term=term, mode="any",
                   prereq_codes="MATH101,X104", note="任选关系：两门先修过一门即可", created_day=0),
        # 同名不同课号：DB301 认 MATH101，DB302 认 X104，名字近似绝不互通
        PrereqRule(course_code="DB301", term=term, mode="all", prereq_codes="MATH101",
                   note="同名课 DB301 的先修", created_day=0),
        PrereqRule(course_code="DB302", term=term, mode="all", prereq_codes="X104",
                   note="同名课 DB302（工程方向）的先修，与 DB301 不互通", created_day=0),
        # 先修循环：规则错误，由规则校验与引擎明确报出
        PrereqRule(course_code="CY101", term=term, mode="all", prereq_codes="CY102",
                   note="种子中的先修循环错误样例", created_day=0),
        PrereqRule(course_code="CY102", term=term, mode="all", prereq_codes="CY101",
                   note="种子中的先修循环错误样例", created_day=0),
    ])

    # ------------------------------------------------------- co-req groups
    db.add_all([
        CoReqGroup(code="CORE_AB", title="样例联修组 A↔B（互为同学期联修，不可拆）",
                   term=term, member_codes="A101,B102",
                   note="A、B 各 3 学分；陈默已各占 1 座，各余 1 座", created_day=0),
        # 两个重叠组 -> 并查集闭合为 L301+L302+L303 三课闭环
        CoReqGroup(code="LOOP_AB", title="三课闭环联修·AB 边", term=term,
                   member_codes="L301,L302", note="与 LOOP_BC 重叠 L302，合成三课闭合组",
                   created_day=0),
        CoReqGroup(code="LOOP_BC", title="三课闭环联修·BC 边", term=term,
                   member_codes="L302,L303", note="与 LOOP_AB 重叠 L302，合成三课闭合组",
                   created_day=0),
        CoReqGroup(code="RACE_AB", title="抢座竞速联修组（各仅剩 1 座）", term=term,
                   member_codes="R101,R102", note="两个学生在不同窗口抢最后座位", created_day=0),
        CoReqGroup(code="WD_AB", title="退补选演练联修组", term=term,
                   member_codes="W101,W102", note="用于级联退课/合法补位/学院解除", created_day=0),
        CoReqGroup(code="ATOM_AB", title="原子成组演练联修组", term=term,
                   member_codes="AT101,AT102", note="AT102-01 容量 0，整组必须一同不成",
                   created_day=0),
    ])

    # ------------------------------------------------------------- baskets
    def basket(student: User, nos: list[str]) -> None:
        for no in nos:
            db.add(BasketItem(student_id=student.id, term=term,
                              section_id=sections[no].id, added_day=0))

    basket(heyao, ["A101-01", "B102-01", "C103-01"])
    basket(gaofei, ["R101-01", "R102-01"])
    basket(sulin, ["R101-01", "R102-01"])
    basket(tuiyu, ["W101-01", "W102-01"])
    basket(luyao, ["L301-01", "L302-01", "L303-01"])
    basket(anqing, ["AT101-01", "AT102-01"])

    # --------------------------------------- seeded formal registrations (在册)
    # Chen Mo already formally holds the last seat of A101-01 / B102-01 as the
    # CORE_AB closed group, and the only seat of C103-01 (independent).
    for code, no, key in (
        ("A101", "A101-01", "CORE_AB"),
        ("B102", "B102-01", "CORE_AB"),
        ("C103", "C103-01", "IND:C103"),
    ):
        db.add(Enrollment(student_id=chenmo.id, section_id=sections[no].id,
                         course_code=code, term=term, group_key=key,
                         status="enrolled", created_day=0))
    from .models import AuditLog
    db.add(AuditLog(actor_id=college_admin_id, student_id=chenmo.id, day=0,
                    action="seed_registration",
                    detail="种子：陈默已正式在册 CORE_AB（A101-01/B102-01）与 C103-01，"
                           "使样例 A/B 各余 1 座、C 无座"))
    db.flush()
