import { useEffect, useState } from 'react'
import { api } from '../api'
import { ErrorCallout, halfCreditText, statusBadge } from '../components'
import type { Course, Exemption, GradeFact, RequirementNode, Substitution, User } from '../types'

export default function ProgramPage() {
  const [courses, setCourses] = useState<Course[]>([])
  const [tree, setTree] = useState<RequirementNode[]>([])
  const [students, setStudents] = useState<User[]>([])
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const [newCourse, setNewCourse] = useState({ code: '', name: '', half_credits: 2 })
  const [newNode, setNewNode] = useState({
    code: '', title: '', node_type: 'leaf', parent_code: '',
    min_groups: '', min_half_credits: '', allowed_course_codes: '', sort_order: 0,
  })
  const [grade, setGrade] = useState({
    student_id: 0, course_code: '', status: 'passed', half_credits: 2, attempt: 1, term: '2026-1', recorded_day: 0,
  })
  const [sub, setSub] = useState({ student_id: 0, target_node_code: '', source_course_code: '', reason: '' })
  const [ex, setEx] = useState({ student_id: 0, node_code: '', reason: '' })
  const [selectedStudent, setSelectedStudent] = useState(0)
  const [grades, setGrades] = useState<GradeFact[]>([])
  const [subs, setSubs] = useState<Substitution[]>([])
  const [exemptions, setExemptions] = useState<Exemption[]>([])

  async function refresh() {
    setCourses(await api.get('/api/courses'))
    setTree(await api.get('/api/programs/1/tree'))
    setStudents(await api.get('/api/users?role=student'))
  }
  useEffect(() => { refresh().catch((e) => setError(e.message)) }, [])
  useEffect(() => {
    if (!selectedStudent) return
    api.get<GradeFact[]>(`/api/students/${selectedStudent}/grades`).then(setGrades)
    api.get<Substitution[]>(`/api/students/${selectedStudent}/substitutions`).then(setSubs)
    api.get<Exemption[]>(`/api/students/${selectedStudent}/exemptions`).then(setExemptions)
  }, [selectedStudent])

  const flash = (m: string) => { setMsg(m); setError(null); setTimeout(() => setMsg(null), 4000) }
  const fail = (e: unknown) => setError((e as Error).message)

  async function addCourse() {
    try {
      await api.post('/api/courses', newCourse)
      setNewCourse({ code: '', name: '', half_credits: 2 })
      flash('课程已创建（稳定课号；同名不同课号是不同课程）')
      refresh()
    } catch (e) { fail(e) }
  }

  async function saveNode() {
    try {
      const payload = {
        ...newNode,
        min_groups: newNode.min_groups === '' ? null : Number(newNode.min_groups),
        min_half_credits: newNode.min_half_credits === '' ? null : Number(newNode.min_half_credits),
        parent_code: newNode.parent_code || null,
      }
      await api.post('/api/programs/1/nodes', payload)
      flash('要求节点已保存；既有预审会保留原结论并生成方案变动更正待办')
      setNewNode({ code: '', title: '', node_type: 'leaf', parent_code: '', min_groups: '', min_half_credits: '', allowed_course_codes: '', sort_order: 0 })
      refresh()
    } catch (e) { fail(e) }
  }

  async function deleteNode(code: string) {
    try {
      await api.del(`/api/programs/1/nodes/${code}`)
      flash(`节点 ${code} 已删除`)
      refresh()
    } catch (e) { fail(e) }
  }

  async function addGrade() {
    try {
      await api.post('/api/grades', { ...grade, student_id: grade.student_id || selectedStudent })
      flash('成绩事实已录入')
      if (selectedStudent) api.get<GradeFact[]>(`/api/students/${selectedStudent}/grades`).then(setGrades)
    } catch (e) { fail(e) }
  }

  async function correctGrade(id: number, newStatus: string) {
    try {
      await api.post('/api/grades/correct', { grade_fact_id: id, new_status: newStatus, note: '学院更正' })
      flash('成绩已更正：旧事实标记失效并保留，未确认预审失效、已发预审开更正待办')
      setGrades(await api.get<GradeFact[]>(`/api/students/${selectedStudent}/grades`))
    } catch (e) { fail(e) }
  }

  async function addSub() {
    try {
      await api.post('/api/substitutions', { ...sub, student_id: sub.student_id || selectedStudent })
      flash('替代已批准（仅对本生、本方案、目标叶子有效）')
      setSubs(await api.get<Substitution[]>(`/api/students/${sub.student_id || selectedStudent}/substitutions`))
    } catch (e) { fail(e) }
  }

  async function revokeSub(id: number) {
    try {
      await api.post(`/api/substitutions/${id}/revoke`, {})
      setSubs(await api.get<Substitution[]>(`/api/students/${selectedStudent}/substitutions`))
      flash('替代已撤回，相关预审依据失效')
    } catch (e) { fail(e) }
  }

  async function addEx() {
    try {
      await api.post('/api/exemptions', { ...ex, student_id: ex.student_id || selectedStudent })
      flash('免修已批准：只免该必修项，不增加学分')
      setExemptions(await api.get<Exemption[]>(`/api/students/${ex.student_id || selectedStudent}/exemptions`))
    } catch (e) { fail(e) }
  }

  async function revokeEx(id: number) {
    try {
      await api.post(`/api/exemptions/${id}/revoke`, {})
      setExemptions(await api.get<Exemption[]>(`/api/students/${selectedStudent}/exemptions`))
    } catch (e) { fail(e) }
  }

  const leaves = tree.filter((n) => n.node_type === 'leaf')

  return (
    <div>
      <h1 className="page-title">培养方案与事实维护（学院）</h1>
      <p className="page-desc">
        维护课程目录（稳定课号、整数半学分）、受控要求树（全部满足 / 至少若干子组 / 最低学分）、
        成绩事实、针对本生的替代与免修。方案变动不会改写旧预审，只会生成更正待办。
      </p>
      <ErrorCallout message={error} />
      {msg && <div className="callout success">✓ {msg}</div>}

      <div className="grid2">
        <div className="card">
          <h2>课程目录</h2>
          <table>
            <thead><tr><th>课号</th><th>名称</th><th>半学分</th></tr></thead>
            <tbody>
              {courses.map((c) => (
                <tr key={c.id}><td className="mono">{c.code}</td><td>{c.name}</td><td>{halfCreditText(c.half_credits)}</td></tr>
              ))}
            </tbody>
          </table>
          <div style={{ marginTop: 10 }}>
            <div className="grid3">
              <div className="field"><label>课号</label><input value={newCourse.code} onChange={(e) => setNewCourse({ ...newCourse, code: e.target.value })} /></div>
              <div className="field"><label>名称</label><input value={newCourse.name} onChange={(e) => setNewCourse({ ...newCourse, name: e.target.value })} /></div>
              <div className="field"><label>半学分（整数）</label><input type="number" value={newCourse.half_credits} onChange={(e) => setNewCourse({ ...newCourse, half_credits: Number(e.target.value) })} /></div>
            </div>
            <button className="btn small" onClick={addCourse}>新增课程</button>
          </div>
        </div>

        <div className="card">
          <h2>要求树节点（新增/覆盖）</h2>
          <div className="field">
            <label>节点类型</label>
            <select value={newNode.node_type} onChange={(e) => setNewNode({ ...newNode, node_type: e.target.value })}>
              <option value="leaf">leaf 叶子（标允许课号）</option>
              <option value="all">all 全部满足</option>
              <option value="at_least">at_least 至少若干子组</option>
              <option value="credits">credits 最低半学分</option>
            </select>
          </div>
          <div className="grid2">
            <div className="field"><label>节点代码</label><input value={newNode.code} onChange={(e) => setNewNode({ ...newNode, code: e.target.value })} /></div>
            <div className="field"><label>标题</label><input value={newNode.title} onChange={(e) => setNewNode({ ...newNode, title: e.target.value })} /></div>
            <div className="field"><label>父节点代码（根留空）</label>
              <select value={newNode.parent_code} onChange={(e) => setNewNode({ ...newNode, parent_code: e.target.value })}>
                <option value="">（根节点）</option>
                {tree.map((n) => <option key={n.id} value={n.code}>{n.code} {n.title}</option>)}
              </select>
            </div>
            <div className="field"><label>允许课号（逗号分隔，仅叶子）</label><input value={newNode.allowed_course_codes} onChange={(e) => setNewNode({ ...newNode, allowed_course_codes: e.target.value })} placeholder="X101,Y102" /></div>
            <div className="field"><label>min_groups（at_least）</label><input type="number" value={newNode.min_groups} onChange={(e) => setNewNode({ ...newNode, min_groups: e.target.value })} /></div>
            <div className="field"><label>min_half_credits（credits）</label><input type="number" value={newNode.min_half_credits} onChange={(e) => setNewNode({ ...newNode, min_half_credits: e.target.value })} /></div>
          </div>
          <button className="btn small" onClick={saveNode}>保存节点</button>
          <table style={{ marginTop: 12 }}>
            <thead><tr><th>代码</th><th>类型</th><th>父</th><th>允许课号/阈值</th><th></th></tr></thead>
            <tbody>
              {tree.map((n) => (
                <tr key={n.id}>
                  <td className="mono">{n.code}</td><td>{n.node_type}</td>
                  <td className="muted">{n.parent_id ?? '—'}</td>
                  <td className="muted">{n.allowed_course_codes ?? (n.min_half_credits ? `≥${n.min_half_credits}半学分` : n.min_groups ? `≥${n.min_groups}子组` : '')}</td>
                  <td>{n.node_type === 'leaf' && <button className="btn small danger" onClick={() => deleteNode(n.code)}>删除</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h2>学生事实维护</h2>
        <div className="flex" style={{ marginBottom: 12 }}>
          <strong>选择学生：</strong>
          <select style={{ width: 320 }} value={selectedStudent} onChange={(e) => setSelectedStudent(Number(e.target.value))}>
            <option value={0}>请选择…</option>
            {students.map((s) => <option key={s.id} value={s.id}>{s.display_name}</option>)}
          </select>
        </div>

        <h2 style={{ fontSize: 14 }}>录入成绩事实</h2>
        <div className="grid3">
          <div className="field"><label>课程</label>
            <select value={grade.course_code} onChange={(e) => setGrade({ ...grade, course_code: e.target.value })}>
              <option value="">请选择…</option>
              {courses.map((c) => <option key={c.code} value={c.code}>{c.code} {c.name}</option>)}
            </select>
          </div>
          <div className="field"><label>状态</label>
            <select value={grade.status} onChange={(e) => setGrade({ ...grade, status: e.target.value })}>
              <option value="passed">通过</option><option value="failed">未通过</option>
              <option value="in_progress">在修</option><option value="unknown">未知</option>
            </select>
          </div>
          <div className="field"><label>半学分</label><input type="number" value={grade.half_credits} onChange={(e) => setGrade({ ...grade, half_credits: Number(e.target.value) })} /></div>
          <div className="field"><label>修读次数（重修+1）</label><input type="number" value={grade.attempt} onChange={(e) => setGrade({ ...grade, attempt: Number(e.target.value) })} /></div>
          <div className="field"><label>学期</label><input value={grade.term} onChange={(e) => setGrade({ ...grade, term: e.target.value })} /></div>
          <div className="field"><label>记录日</label><input type="number" value={grade.recorded_day} onChange={(e) => setGrade({ ...grade, recorded_day: Number(e.target.value) })} /></div>
        </div>
        <button className="btn small" onClick={addGrade}>录入成绩</button>

        {selectedStudent > 0 && (
          <table style={{ marginTop: 12 }}>
            <thead><tr><th>课号</th><th>状态</th><th>次数</th><th>半学分</th><th>失效</th><th>更正为</th></tr></thead>
            <tbody>
              {grades.map((g) => (
                <tr key={g.id}>
                  <td className="mono">{g.course_code}</td><td>{statusBadge(g.status)}</td>
                  <td>{g.attempt}</td><td>{g.half_credits}</td><td>{g.voided ? '是' : '否'}</td>
                  <td>
                    {!g.voided && (
                      <div className="pill-row">
                        {(['passed', 'failed', 'in_progress', 'unknown'] as const).map((s) => (
                          <button key={s} className="btn small secondary" onClick={() => correctGrade(g.id, s)}>{s}</button>
                        ))}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="grid2">
        <div className="card">
          <h2>替代批准（本生·源课→目标叶子）</h2>
          <div className="grid2">
            <div className="field"><label>源课程</label>
              <select value={sub.source_course_code} onChange={(e) => setSub({ ...sub, source_course_code: e.target.value })}>
                <option value="">请选择…</option>
                {courses.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
              </select>
            </div>
            <div className="field"><label>目标叶子</label>
              <select value={sub.target_node_code} onChange={(e) => setSub({ ...sub, target_node_code: e.target.value })}>
                <option value="">请选择…</option>
                {leaves.map((n) => <option key={n.code} value={n.code}>{n.code}</option>)}
              </select>
            </div>
          </div>
          <div className="field"><label>理由</label><input value={sub.reason} onChange={(e) => setSub({ ...sub, reason: e.target.value })} /></div>
          <button className="btn small" onClick={addSub}>批准替代</button>
          <table style={{ marginTop: 10 }}>
            <thead><tr><th>源课</th><th>目标叶子</th><th>状态</th><th></th></tr></thead>
            <tbody>
              {subs.map((s) => (
                <tr key={s.id}><td className="mono">{s.source_course_code}</td><td className="mono">{s.target_node_code}</td><td>{statusBadge(s.status)}</td>
                  <td>{s.status === 'approved' && <button className="btn small danger" onClick={() => revokeSub(s.id)}>撤回</button>}</td></tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="card">
          <h2>免修批准（只免必修项，不增学分）</h2>
          <div className="field"><label>免修叶子</label>
            <select value={ex.node_code} onChange={(e) => setEx({ ...ex, node_code: e.target.value })}>
              <option value="">请选择…</option>
              {leaves.map((n) => <option key={n.code} value={n.code}>{n.code} {n.title}</option>)}
            </select>
          </div>
          <div className="field"><label>理由</label><input value={ex.reason} onChange={(e) => setEx({ ...ex, reason: e.target.value })} /></div>
          <button className="btn small" onClick={addEx}>批准免修</button>
          <table style={{ marginTop: 10 }}>
            <thead><tr><th>叶子</th><th>状态</th><th></th></tr></thead>
            <tbody>
              {exemptions.map((x) => (
                <tr key={x.id}><td className="mono">{x.node_code}</td><td>{statusBadge(x.status)}</td>
                  <td>{x.status === 'approved' && <button className="btn small danger" onClick={() => revokeEx(x.id)}>撤回</button>}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
