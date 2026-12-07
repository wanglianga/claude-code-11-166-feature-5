import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { ErrorCallout, InfoCallout, TreeView, halfCreditText, stageBadge, statusBadge } from '../components'
import type { AuditState, CandidateStage, Course, GradeFact, Objection, RequirementNode, User } from '../types'

export default function StudentPage() {
  const { user } = useAuth()
  const isCounselor = user?.role === 'counselor'
  const [students, setStudents] = useState<User[]>([])
  const [studentId, setStudentId] = useState<number>(user?.role === 'student' ? user.id : 0)
  const [grades, setGrades] = useState<GradeFact[]>([])
  const [state, setState] = useState<AuditState | null>(null)
  const [stages, setStages] = useState<CandidateStage[]>([])
  const [objections, setObjections] = useState<Objection[]>([])
  const [tree, setTree] = useState<RequirementNode[]>([])
  const [courses, setCourses] = useState<Course[]>([])
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const [nodeCode, setNodeCode] = useState('')
  const [courseCode, setCourseCode] = useState('')
  const [day, setDay] = useState(0)
  const [objectionText, setObjectionText] = useState('')

  useEffect(() => {
    api.get<User[]>('/api/users?role=student').then(setStudents).catch(() => undefined)
    api.get<RequirementNode[]>('/api/programs/1/tree').then(setTree)
    api.get<Course[]>('/api/courses').then(setCourses)
  }, [])

  const load = useCallback(async (sid: number) => {
    if (!sid) return
    setError(null)
    try {
      const [g, s, st, ob] = await Promise.all([
        api.get<GradeFact[]>(`/api/students/${sid}/grades`),
        api.get<AuditState>(`/api/students/${sid}/audit-state`),
        api.get<CandidateStage[]>(`/api/students/${sid}/candidate-stages`),
        api.get<Objection[]>(`/api/students/${sid}/objections`),
      ])
      setGrades(g)
      setState(s)
      setStages(st)
      setObjections(ob)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    if (studentId) load(studentId)
  }, [studentId, load])

  const leaves = useMemo(() => tree.filter((n) => n.node_type === 'leaf'), [tree])
  const courseName = (code: string) => courses.find((c) => c.code === code)?.name ?? code

  async function submitCandidate() {
    setError(null); setMsg(null)
    if (!nodeCode || !courseCode) { setError('请选择要求叶子与课程'); return }
    try {
      await api.post('/api/candidates', { student_id: studentId, node_code: nodeCode, course_code: courseCode, day })
      setMsg(`已提交归类候选：${courseCode} → ${nodeCode}（状态为“建议”，等待分要求审核员有条件认可）`)
      setNodeCode(''); setCourseCode('')
      load(studentId)
    } catch (e) { setError((e as Error).message) }
  }

  async function raiseObjection() {
    setError(null)
    if (!objectionText.trim()) { setError('请填写异议内容'); return }
    try {
      await api.post('/api/objections', { content: objectionText, day })
      setObjectionText('')
      setMsg('异议已提交，教务将在正式整审页答复')
      load(studentId)
    } catch (e) { setError((e as Error).message) }
  }

  return (
    <div>
      <h1 className="page-title">学生课单与归类候选</h1>
      <p className="page-desc">
        候选路线：学生/辅导员提交的只是“建议”，分要求审核员给“有条件认可”，教务整份确认后才成为“正式用途”。
        在修课程不计已得；同一课程整份分配只能出现一次。
      </p>

      {isCounselor && (
        <div className="card">
          <div className="flex">
            <strong>协助的学生：</strong>
            <select style={{ width: 320 }} value={studentId} onChange={(e) => setStudentId(Number(e.target.value))}>
              {students.map((s) => <option key={s.id} value={s.id}>{s.display_name}（{s.username}）</option>)}
            </select>
          </div>
        </div>
      )}

      <ErrorCallout message={error} />
      {msg && <div className="callout success" onAnimationEnd={() => undefined}>✓ {msg}</div>}

      <div className="grid3">
        <div className="stat"><div className="num">{state?.passed_courses.length ?? 0}</div><div className="lbl">有效通过课程（重修只计一次）</div></div>
        <div className="stat"><div className="num">{state?.in_progress_courses.length ?? 0}</div><div className="lbl">在修课程（不计学分）</div></div>
        <div className="stat"><div className="num">{Object.keys(state?.formal_allocation ?? {}).length}</div><div className="lbl">已有正式用途的要求项</div></div>
      </div>

      <div className="card">
        <h2>成绩事实（通过 / 未通过 / 在修 / 未知）</h2>
        <table>
          <thead><tr><th>课号</th><th>名称</th><th>状态</th><th>学分</th><th>次数</th><th>学期/日</th><th>备注</th></tr></thead>
          <tbody>
            {grades.map((g) => (
              <tr key={g.id} style={g.voided ? { opacity: 0.45, textDecoration: 'line-through' } : undefined}>
                <td className="mono">{g.course_code}</td>
                <td>{courseName(g.course_code)}</td>
                <td>{statusBadge(g.status)}{g.voided && <span className="muted">（已失效）</span>}</td>
                <td>{halfCreditText(g.half_credits)}</td>
                <td>第 {g.attempt} 次</td>
                <td>{g.term} / 第{g.recorded_day}日</td>
                <td className="muted">{g.note}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h2>培养要求树与缺口（当前正式用途口径）</h2>
        {state && <TreeView nodes={state.tree_results} />}
        {state && state.problems.length > 0 && (
          <div className="callout warn" style={{ marginTop: 10 }}>
            当前未满足项（仅说明具体哪项不满足，不代表永远无法毕业）：
            <ul style={{ margin: '6px 0 0' }}>{state.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>
          </div>
        )}
      </div>

      <div className="card">
        <h2>提交课程归类候选（具体课号 → 具体叶子）</h2>
        <InfoCallout>
          系统只检查当前候选自身条件（成绩依据、允许课号/批准替代、是否已有正式用途），不自动枚举组合或寻找最优解。
        </InfoCallout>
        <div className="grid2">
          <div className="field">
            <label>要求叶子</label>
            <select value={nodeCode} onChange={(e) => setNodeCode(e.target.value)}>
              <option value="">请选择…</option>
              {leaves.map((n) => <option key={n.code} value={n.code}>{n.title}（{n.code}）</option>)}
            </select>
          </div>
          <div className="field">
            <label>课程（只列已通过课程；在修不可选）</label>
            <select value={courseCode} onChange={(e) => setCourseCode(e.target.value)}>
              <option value="">请选择…</option>
              {state?.passed_courses.map((p) => (
                <option key={p.course_code} value={p.course_code}>
                  {p.course_code} {courseName(p.course_code)}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="flex">
          <div style={{ width: 120 }}>
            <label>发生日（演示日序号）</label>
            <input type="number" value={day} onChange={(e) => setDay(Number(e.target.value))} />
          </div>
          <button className="btn" style={{ marginTop: 14 }} onClick={submitCandidate}>提交候选</button>
        </div>
      </div>

      <div className="card">
        <h2>每项结论当前阶段与下一步该找谁</h2>
        <table>
          <thead><tr><th>课程</th><th>要求叶子</th><th>阶段</th><th>下一步</th><th>提交/决定日</th></tr></thead>
          <tbody>
            {stages.map((s) => (
              <tr key={s.candidate_id}>
                <td className="mono">{s.course_code}</td>
                <td className="mono">{s.node_code}</td>
                <td>{stageBadge(s.stage)}</td>
                <td>{s.next_step}</td>
                <td>第{s.submitted_day}日 / {s.decided_day !== null ? `第${s.decided_day}日` : '—'}</td>
              </tr>
            ))}
            {stages.length === 0 && <tr><td colSpan={5} className="muted">暂无候选</td></tr>}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h2>正式预审与更正待办</h2>
        <table>
          <thead><tr><th>#</th><th>状态</th><th>创建/确认日</th><th>结论</th></tr></thead>
          <tbody>
            {state?.formal_reviews.map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td><td>{statusBadge(r.status)}</td>
                <td>第{r.created_day}日 / {r.confirmed_day !== null ? `第${r.confirmed_day}日` : '—'}</td>
                <td className="muted">{r.result_note}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {state && state.correction_todos.length > 0 && (
          <div className="callout warn" style={{ marginTop: 10 }}>
            {state.correction_todos.map((t) => (
              <div key={t.id}>【更正待办 {statusBadge(t.status)}】第{t.created_day}日：{t.detail}</div>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <h2>学生异议</h2>
        <div className="field">
          <label>异议内容</label>
          <textarea rows={2} value={objectionText} onChange={(e) => setObjectionText(e.target.value)} />
        </div>
        <button className="btn" onClick={raiseObjection}>提交异议</button>
        <table style={{ marginTop: 12 }}>
          <thead><tr><th>日</th><th>内容</th><th>状态</th><th>教务答复</th></tr></thead>
          <tbody>
            {objections.map((o) => (
              <tr key={o.id}>
                <td>第{o.created_day}日</td><td>{o.content}</td>
                <td>{statusBadge(o.status)}</td><td>{o.answer ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
