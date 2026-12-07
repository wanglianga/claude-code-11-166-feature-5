import { useEffect, useState } from 'react'
import { api } from '../api'
import { ErrorCallout, InfoCallout, statusBadge } from '../components'
import type { Approval } from '../types'

interface PendingCandidate {
  id: number
  student_id: number
  program_id: number
  node_code: string
  course_code: string
  status: string
  submitted_day: number
  decision_note: string | null
}

export default function ReviewPage() {
  const [pending, setPending] = useState<PendingCandidate[]>([])
  const [approvals, setApprovals] = useState<Approval[]>([])
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [day, setDay] = useState(0)
  const [note, setNote] = useState('')

  async function refresh() {
    setPending(await api.get('/api/review/pending-candidates'))
    setApprovals(await api.get('/api/review/approvals'))
  }
  useEffect(() => { refresh().catch((e) => setError(e.message)) }, [])

  const flash = (m: string) => { setMsg(m); setError(null); setTimeout(() => setMsg(null), 4000) }

  async function decide(candidateId: number, approve: boolean) {
    try {
      const r = await api.post<{ status: string; decision_note: string | null }>('/api/review/decide', {
        candidate_id: candidateId, approve, note: note || undefined, day,
      })
      flash(approve ? `已给有条件认可（${r.status}）：不构成正式占用，待教务整份确认` : '已驳回该候选')
      setNote('')
      refresh()
    } catch (e) { setError((e as Error).message) }
  }

  async function withdraw(approvalId: number) {
    try {
      await api.post('/api/review/approvals/withdraw', { approval_id: approvalId, day, note: note || undefined })
      flash('有条件认可已撤回；新的整份确认将不再覆盖其中课程')
      setNote('')
      refresh()
    } catch (e) { setError((e as Error).message) }
  }

  return (
    <div>
      <h1 className="page-title">分要求审查与课程承诺</h1>
      <p className="page-desc">
        本平台采用候选路线：您对明确课程集合给“有条件认可”，认可单严格限定所列课号，不是通用许可；
        在教务整份确认前，任何课程都没有正式用途，其他岗位也不能抢走。
      </p>
      <ErrorCallout message={error} />
      {msg && <div className="callout success">✓ {msg}</div>}
      <InfoCallout>
        若学生改投未在原认可范围内的新课，必须重新走本岗审核；不能把条件认可当作无限通用许可。
      </InfoCallout>

      <div className="card">
        <div className="flex">
          <div style={{ width: 140 }}>
            <label>办理日（演示日序号）</label>
            <input type="number" value={day} onChange={(e) => setDay(Number(e.target.value))} />
          </div>
          <div style={{ flex: 1 }}>
            <label>意见备注（可选，随本次决定写入）</label>
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：合基础条件（有条件认可，非正式占用）" />
          </div>
        </div>
      </div>

      <div className="card">
        <h2>待办候选（仅显示您负责要求项子树内的候选）</h2>
        <table>
          <thead><tr><th>#</th><th>学生</th><th>要求叶子</th><th>课程</th><th>提交日</th><th>当前状态</th><th>系统条件提示</th><th>操作</th></tr></thead>
          <tbody>
            {pending.map((c) => (
              <tr key={c.id}>
                <td>{c.id}</td>
                <td>学生 #{c.student_id}</td>
                <td className="mono">{c.node_code}</td>
                <td className="mono">{c.course_code}</td>
                <td>第{c.submitted_day}日</td>
                <td>{statusBadge(c.status)}</td>
                <td className="muted">{c.decision_note ?? '—'}</td>
                <td>
                  <div className="pill-row">
                    <button className="btn small" onClick={() => decide(c.id, true)}>有条件认可</button>
                    <button className="btn small danger" onClick={() => decide(c.id, false)}>驳回</button>
                  </div>
                </td>
              </tr>
            ))}
            {pending.length === 0 && <tr><td colSpan={8} className="muted">暂无待办候选</td></tr>}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h2>我发出的有条件认可单</h2>
        <table>
          <thead><tr><th>#</th><th>学生</th><th>要求叶子</th><th>明确覆盖课号集合</th><th>状态</th><th>创建日</th><th>操作</th></tr></thead>
          <tbody>
            {approvals.map((a) => (
              <tr key={a.id}>
                <td>{a.id}</td><td>学生 #{a.student_id}</td><td className="mono">{a.node_code}</td>
                <td className="mono">{a.course_codes}</td><td>{statusBadge(a.status)}</td>
                <td>第{a.created_day}日</td>
                <td>{a.status === 'active' && <button className="btn small danger" onClick={() => withdraw(a.id)}>撤回认可</button>}</td>
              </tr>
            ))}
            {approvals.length === 0 && <tr><td colSpan={7} className="muted">暂无认可单</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  )
}
