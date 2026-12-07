import { useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import type { AuditLog, User } from '../types'

const ACTION_LABEL: Record<string, string> = {
  submit_candidate: '提交归类候选',
  conditional_approve: '有条件认可',
  reject_candidate: '驳回候选',
  withdraw_approval: '撤回有条件认可',
  formal_review_confirmed: '整份预审正式确认',
  formal_review_blocked: '整份预审被拦截',
  grade_correction: '成绩更正',
  substitution_revoked: '替代撤回',
  exemption_revoked: '免修撤回',
  program_change: '培养方案变动',
  raise_objection: '学生提出异议',
  answer_objection: '教务答复异议',
  resolve_correction_todo: '更正待办处理',
}

export default function AuditPage() {
  const { user } = useAuth()
  const [logs, setLogs] = useState<AuditLog[]>([])
  const [students, setStudents] = useState<User[]>([])
  const [studentId, setStudentId] = useState(user?.role === 'student' ? user.id : 0)

  useEffect(() => {
    if (user?.role !== 'student') api.get<User[]>('/api/users?role=student').then(setStudents)
  }, [user])

  useEffect(() => {
    const qs = studentId ? `?student_id=${studentId}` : ''
    api.get<AuditLog[]>(`/api/audit-logs${qs}`).then(setLogs)
  }, [studentId])

  return (
    <div>
      <h1 className="page-title">办理记录（真实时间线）</h1>
      <p className="page-desc">
        所有请求、认可、撤回、教务确认与更正均按真实演示日记录，不回填日期；
        可据此比较正式用途可用时点、归类迁移与整份等待。
      </p>
      {user?.role !== 'student' && (
        <div className="card">
          <div className="flex">
            <strong>学生筛选：</strong>
            <select style={{ width: 320 }} value={studentId} onChange={(e) => setStudentId(Number(e.target.value))}>
              <option value={0}>全部学生</option>
              {students.map((s) => <option key={s.id} value={s.id}>{s.display_name}</option>)}
            </select>
          </div>
        </div>
      )}
      <div className="card">
        <table>
          <thead><tr><th style={{ width: 70 }}>日</th><th style={{ width: 170 }}>动作</th><th>学生</th><th>详情</th></tr></thead>
          <tbody>
            {logs.map((l) => (
              <tr key={l.id}>
                <td>第{l.day}日</td>
                <td>{ACTION_LABEL[l.action] ?? l.action}</td>
                <td>{l.student_id ? `#${l.student_id}` : '—'}</td>
                <td className="muted">{l.detail}</td>
              </tr>
            ))}
            {logs.length === 0 && <tr><td colSpan={4} className="muted">暂无记录</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  )
}
