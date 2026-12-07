import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { ErrorCallout, InfoCallout, TreeView, statusBadge } from '../components'
import type { AuditState, CorrectionTodo, FormalReview, Objection, User } from '../types'

interface LeafInfo {
  code: string
  title: string
  allowed_codes: string[]
  substituted_codes: string[]
  approved_codes: string[]
}

interface FormalResponse {
  review: FormalReview
  problems: string[]
  check: { ok: boolean; problems: string[]; tree: AuditState['tree_results']; used_courses: string[]; total_half_credits: number }
}

export default function RegistrarPage() {
  const [students, setStudents] = useState<User[]>([])
  const [studentId, setStudentId] = useState(0)
  const [state, setState] = useState<AuditState | null>(null)
  const [reviews, setReviews] = useState<FormalReview[]>([])
  const [todos, setTodos] = useState<CorrectionTodo[]>([])
  const [objections, setObjections] = useState<Objection[]>([])
  const [allocation, setAllocation] = useState<Record<string, string[]>>({})
  const [day, setDay] = useState(0)
  const [lastResult, setLastResult] = useState<FormalResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => { api.get<User[]>('/api/users?role=student').then(setStudents) }, [])

  async function load(sid: number) {
    const [s, rv, td, ob] = await Promise.all([
      api.get<AuditState>(`/api/students/${sid}/audit-state`),
      api.get<FormalReview[]>(`/api/registrar/formal-reviews?student_id=${sid}`),
      api.get<CorrectionTodo[]>(`/api/registrar/correction-todos?student_id=${sid}`),
      api.get<Objection[]>('/api/registrar/objections'),
    ])
    setState(s); setReviews(rv); setTodos(td)
    setObjections(ob.filter((o) => o.student_id === sid))
    const initial: Record<string, string[]> = {}
    for (const leaf of s.leaves_info ?? []) initial[leaf.code] = s.formal_allocation[leaf.code] ?? []
    setAllocation(initial)
    setLastResult(null)
  }
  useEffect(() => { if (studentId) load(studentId).catch((e) => setError(e.message)) }, [studentId])

  const leaves: LeafInfo[] = useMemo(() => (state?.leaves_info ?? []) as LeafInfo[], [state])
  const passedCodes = useMemo(() => (state?.passed_courses ?? []).map((p) => p.course_code), [state])
  const inProgress = state?.in_progress_courses ?? []
  const usedElsewhere = (code: string, selfLeaf: string) =>
    Object.entries(allocation).some(([leaf, codes]) => leaf !== selfLeaf && codes.includes(code))

  function toggle(leaf: string, code: string) {
    setAllocation((prev) => {
      const cur = new Set(prev[leaf] ?? [])
      if (cur.has(code)) cur.delete(code); else cur.add(code)
      return { ...prev, [leaf]: Array.from(cur) }
    })
  }

  async function submit() {
    setError(null); setMsg(null); setLastResult(null)
    try {
      const body = {
        student_id: studentId,
        day,
        allocation: Object.entries(allocation)
          .filter(([, codes]) => codes.length > 0)
          .map(([node_code, course_codes]) => ({ node_code, course_codes })),
      }
      const r = await api.post<FormalResponse>('/api/registrar/formal-reviews', body)
      setLastResult(r)
      if (r.problems.length === 0) setMsg('整份分配同时满足全部条件，已形成正式用途；每门课仅出现一次')
      else setError('整份组合不成立，以下具体条件未满足（不代表学生永远无法毕业）')
      load(studentId)
    } catch (e) { setError((e as Error).message) }
  }

  async function resolveTodo(id: number) {
    await api.postQuery(`/api/registrar/correction-todos/${id}/resolve`, { note: '已按新依据重新整份确认' })
    setTodos(await api.get(`/api/registrar/correction-todos?student_id=${studentId}`))
  }
  async function answerObjection(id: number, answer: string) {
    await api.postQuery(`/api/registrar/objections/${id}/answer`, { answer })
    const ob = await api.get<Objection[]>('/api/registrar/objections')
    setObjections(ob.filter((o) => o.student_id === studentId))
  }

  return (
    <div>
      <h1 className="page-title">正式整审与异议更正（教务处）</h1>
      <p className="page-desc">
        教务不收齐绿勾即通过：每次都对整份分配重新检查全部条件组合——独占性、成绩依据、叶子认可、条件认可覆盖、整棵要求树。
        整份未齐不能发“已通过”；分项结论不等于毕业授位。
      </p>
      <ErrorCallout message={error} />
      {msg && <div className="callout success">✓ {msg}</div>}

      <div className="card">
        <div className="flex">
          <strong>学生：</strong>
          <select style={{ width: 320 }} value={studentId} onChange={(e) => setStudentId(Number(e.target.value))}>
            <option value={0}>请选择…</option>
            {students.map((s) => <option key={s.id} value={s.id}>{s.display_name}</option>)}
          </select>
          <div style={{ width: 140 }}>
            <label>办理日</label>
            <input type="number" value={day} onChange={(e) => setDay(Number(e.target.value))} />
          </div>
        </div>
      </div>

      {state && (
        <>
          <div className="card">
            <h2>整份分配编排（按叶子勾选具体课程）</h2>
            <InfoCallout>
              蓝色 = 该要求岗已有有条件认可；灰色 = 无认可（提交时会被拦截）；
              “在修”课程不可选；同一课程被另一叶子占用时此处禁止再选。
            </InfoCallout>
            <table>
              <thead><tr><th style={{ width: 220 }}>要求叶子</th><th>候选课程（允许课号 / 批准替代 / 已通过）</th></tr></thead>
              <tbody>
                {leaves.map((leaf) => (
                  <tr key={leaf.code}>
                    <td>
                      <strong>{leaf.title}</strong>
                      <div className="muted mono">{leaf.code}</div>
                      <div className="muted">允许：{leaf.allowed_codes.join('、') || '—'}</div>
                      <div className="muted">替代：{leaf.substituted_codes.join('、') || '—'}</div>
                    </td>
                    <td>
                      <div className="pill-row">
                        {passedCodes.map((code) => {
                          const selected = allocation[leaf.code]?.includes(code)
                          const approved = leaf.approved_codes.includes(code)
                          const conflict = usedElsewhere(code, leaf.code)
                          return (
                            <button
                              key={code}
                              type="button"
                              disabled={conflict}
                              className={`btn small ${selected ? '' : 'secondary'}`}
                              style={approved ? { border: '2px solid #2f5bd8' } : undefined}
                              title={conflict ? '该课程已在其他叶子的正式分配中' : approved ? '已有有条件认可' : '缺少该岗有条件认可'}
                              onClick={() => toggle(leaf.code, code)}
                            >
                              {code}{approved ? ' ✓认可' : ' ·无认可'}{selected ? ' ✓已选' : ''}
                            </button>
                          )
                        })}
                        {inProgress.map((code) => (
                          <span key={code} className="badge amber" title="在修不计已得">{code} 在修</span>
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div style={{ marginTop: 12 }} className="flex">
              <button className="btn" onClick={submit}>提交整份预审（全组合校验）</button>
              <span className="muted">草案不产生正式用途；只有全部条件同时成立才正式确认</span>
            </div>
          </div>

          {lastResult && (
            <div className="card">
              <h2>本次整审结果</h2>
              {lastResult.problems.length > 0 ? (
                <div className="callout error">
                  <strong>未通过，具体不满足项：</strong>
                  <ul style={{ margin: '6px 0 0' }}>{lastResult.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>
                </div>
              ) : (
                <div className="callout success">
                  正式确认：共 {lastResult.check.total_half_credits / 2} 学分，占用课程 {lastResult.check.used_courses.join('、')}
                </div>
              )}
              <TreeView nodes={lastResult.check.tree} />
            </div>
          )}

          <div className="card">
            <h2>当前要求树与缺口</h2>
            <TreeView nodes={state.tree_results} />
          </div>

          <div className="card">
            <h2>预审记录</h2>
            <table>
              <thead><tr><th>#</th><th>状态</th><th>创建日</th><th>确认日</th><th>依据失效日</th><th>结论</th></tr></thead>
              <tbody>
                {reviews.map((r) => (
                  <tr key={r.id}>
                    <td>{r.id}</td><td>{statusBadge(r.status)}</td>
                    <td>第{r.created_day}日</td><td>{r.confirmed_day !== null ? `第${r.confirmed_day}日` : '—'}</td>
                    <td>{r.basis_voided_day !== null ? `第${r.basis_voided_day}日` : '—'}</td>
                    <td className="muted">{r.result_note}</td>
                  </tr>
                ))}
                {reviews.length === 0 && <tr><td colSpan={6} className="muted">暂无预审</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>更正待办（成绩更正 / 方案变动 / 替代免修撤回）</h2>
            <table>
              <thead><tr><th>#</th><th>类型</th><th>详情</th><th>状态</th><th></th></tr></thead>
              <tbody>
                {todos.map((t) => (
                  <tr key={t.id}>
                    <td>{t.id}</td><td>{t.kind}</td><td>{t.detail}</td><td>{statusBadge(t.status)}</td>
                    <td>{t.status === 'open' && <button className="btn small" onClick={() => resolveTodo(t.id)}>标记处理</button>}</td>
                  </tr>
                ))}
                {todos.length === 0 && <tr><td colSpan={5} className="muted">暂无待办</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>学生异议</h2>
            <table>
              <thead><tr><th>#</th><th>内容</th><th>状态</th><th>答复</th></tr></thead>
              <tbody>
                {objections.map((o) => (
                  <tr key={o.id}>
                    <td>{o.id}</td><td>{o.content}</td><td>{statusBadge(o.status)}</td>
                    <td>
                      {o.answer ?? (
                        <ObjectionAnswer onAnswer={(text) => answerObjection(o.id, text)} />
                      )}
                    </td>
                  </tr>
                ))}
                {objections.length === 0 && <tr><td colSpan={4} className="muted">暂无异议</td></tr>}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}

function ObjectionAnswer({ onAnswer }: { onAnswer: (text: string) => void }) {
  const [text, setText] = useState('')
  return (
    <div className="flex">
      <input style={{ width: 320 }} value={text} onChange={(e) => setText(e.target.value)} placeholder="复核意见" />
      <button className="btn small" disabled={!text.trim()} onClick={() => onAnswer(text)}>答复</button>
    </div>
  )
}
