import { Fragment, useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { ErrorCallout, InfoCallout } from '../components'
import type {
  PrereqException,
  RegRulesResponse,
  SectionRoster,
  SimOverview,
  SubmitBatch,
  User,
} from '../types'

const TABS = [
  { key: 'console', label: '模拟端总览与教学班' },
  { key: 'rules', label: '先修/联修规则维护' },
  { key: 'approval', label: '例外审批 · 解除 · 成绩确认' },
  { key: 'records', label: '登记/临保/退选台账' },
] as const

type TabKey = (typeof TABS)[number]['key']

function MiniBadge({ status }: { status: string }) {
  const map: Record<string, string> = {
    succeeded: 'green', already_enrolled: 'blue', failed: 'red',
    pending: 'amber', approved: 'green', rejected: 'red', revoked: 'gray',
    enrolled: 'green', withdrawn: 'gray', holding: 'amber',
    converted: 'green', released: 'gray',
  }
  const label: Record<string, string> = {
    succeeded: '已成', already_enrolled: '已在册', failed: '未成',
    pending: '待审', approved: '已批准', rejected: '已驳回', revoked: '已撤回',
    enrolled: '在册', withdrawn: '已退', holding: '临保中', converted: '已转正式',
    released: '已释放',
  }
  return <span className={`badge ${map[status] ?? 'gray'}`}>{label[status] ?? status}</span>
}

function SeatBar({ enrolled, capacity, remaining }: { enrolled: number; capacity: number; remaining: number }) {
  const pct = capacity > 0 ? Math.min(100, Math.round((enrolled / capacity) * 100)) : 100
  const cls = remaining <= 0 ? 'full' : remaining <= 1 ? 'mid' : ''
  return (
    <span className="seat-bar" title={`容量 ${capacity} / 在册 ${enrolled} / 余 ${remaining}`}>
      <i className={cls} style={{ width: `${pct}%` }} />
    </span>
  )
}

export default function RegistryConsolePage() {
  const { user } = useAuth()
  const isCollege = user?.role === 'college_admin'
  const [tab, setTab] = useState<TabKey>('console')
  const [sim, setSim] = useState<SimOverview | null>(null)
  const [regRules, setRegRules] = useState<RegRulesResponse | null>(null)
  const [students, setStudents] = useState<User[]>([])
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [roster, setRoster] = useState<SectionRoster | null>(null)
  const [rosterSection, setRosterSection] = useState<number | null>(null)

  // forms
  const [decisionNote, setDecisionNote] = useState('')
  const [relStudent, setRelStudent] = useState(0)
  const [relKey, setRelKey] = useState('')
  const [relReason, setRelReason] = useState('')
  const [gradeStudent, setGradeStudent] = useState(0)
  const [gradeFacts, setGradeFacts] = useState<{ id: number; course_code: string; status: string; term: string; note: string | null; voided: boolean }[]>([])

  const [ruleCourse, setRuleCourse] = useState('A101')
  const [ruleMode, setRuleMode] = useState<'all' | 'any'>('all')
  const [ruleCodes, setRuleCodes] = useState('X104')
  const [groupCode, setGroupCode] = useState('NEW_G')
  const [groupTitle, setGroupTitle] = useState('')
  const [groupMembers, setGroupMembers] = useState('MATH201,MATH202')
  const [secNo, setSecNo] = useState('TMP-2')
  const [secCourse, setSecCourse] = useState('MATH201')
  const [secDay, setSecDay] = useState(7)
  const [secStart, setSecStart] = useState(1)
  const [secEnd, setSecEnd] = useState(2)
  const [secCap, setSecCap] = useState(30)

  const load = useCallback(async () => {
    try {
      const [s, sts, rules] = await Promise.all([
        api.get<SimOverview>('/api/registration/sim/overview?term=2026-2'),
        api.get<User[]>('/api/users?role=student'),
        api.get<RegRulesResponse>('/api/registration/rules'),
      ])
      setSim(s)
      setStudents(sts)
      setRegRules(rules)
    } catch (e) { setError((e as Error).message) }
  }, [])

  useEffect(() => { load() }, [load])

  async function action(fn: () => Promise<unknown>, ok: string, reloadAfter = true) {
    setError(null); setMsg(null); setBusy(true)
    try {
      await fn()
      setMsg(ok)
      if (reloadAfter) await load()
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }

  async function toggleRoster(sectionId: number) {
    if (rosterSection === sectionId && roster) { setRoster(null); setRosterSection(null); return }
    try {
      const r = await api.get<SectionRoster>(`/api/registration/sections/${sectionId}/roster`)
      setRoster(r); setRosterSection(sectionId)
    } catch (e) { setError((e as Error).message) }
  }

  async function decide(ex: PrereqException, approve: boolean) {
    await action(() => api.post(`/api/registration/exceptions/${ex.id}/decide`, {
      approve, note: decisionNote || (approve ? '学院批准（范围：本人本课本学期，不增学分）' : '学院不予批准'), day: 0,
    }), `例外单 #${ex.id} 已${approve ? '批准' : '驳回'}`)
    setDecisionNote('')
  }

  async function revokeException(ex: PrereqException) {
    await action(() => api.post(`/api/registration/exceptions/${ex.id}/revoke`, { note: '学院撤回', day: 0 }),
      `例外单 #${ex.id} 已撤回；新登记按当前依据校验`)
  }

  async function createRelease() {
    if (!relStudent || !relKey.trim() || !relReason.trim()) { setError('请选择学生、填写闭合组号与解除理由'); return }
    await action(() => api.post('/api/registration/group-releases', {
      student_id: relStudent, term: '2026-2', group_key: relKey.trim(), reason: relReason, day: 0,
    }), '联修解除确认已登记')
    setRelKey(''); setRelReason('')
  }

  async function revokeRelease(id: number) {
    await action(() => api.post(`/api/registration/group-releases/${id}/revoke`, { note: '学院撤回', day: 0 }), '联修解除已撤回')
  }

  async function loadGradeFacts(sid: number) {
    setGradeStudent(sid)
    if (!sid) return
    try {
      const facts = await api.get<typeof gradeFacts>(`/api/students/${sid}/grades`)
      setGradeFacts(facts.filter((f) => !f.voided))
    } catch (e) { setError((e as Error).message) }
  }

  async function confirmPass(factId: number) {
    await action(() => api.post('/api/grades/correct', {
      grade_fact_id: factId, new_status: 'passed', note: '模拟端确认该在修课次实际通过',
    }), '已登记确认通过课次（成绩台账更新；不会自动为任何教学班抢座）')
    if (gradeStudent) loadGradeFacts(gradeStudent)
  }

  const totalRemaining = sim?.sections.reduce((a, s) => a + s.remaining, 0) ?? 0
  const pendingCount = sim?.exceptions_pending.length ?? 0

  return (
    <div>
      <h1 className="page-title">教务登记模拟端（本地，不接真实选课系统）</h1>
      <p className="page-desc">
        学院维护先修（all/any）与联修闭合组、开设带时段与座位的教学班、审批有范围例外、确认联修解除；
        模拟端可查名额、花名册、提交单与三类台账。所有数据为虚构本地数据。
      </p>
      <ErrorCallout message={error} />
      {msg && <div className="callout success">✓ {msg}</div>}

      <div className="grid3" style={{ marginBottom: 16 }}>
        <div className="stat"><div className="num">{sim?.sections.length ?? 0}</div><div className="lbl">本学期教学班</div></div>
        <div className="stat"><div className="num">{totalRemaining}</div><div className="lbl">剩余座位总数</div></div>
        <div className="stat"><div className="num">{pendingCount}</div><div className="lbl">待批先修例外</div></div>
      </div>

      <div className="tabs">
        {TABS.map((t) => <button key={t.key} className={`tab-btn ${tab === t.key ? 'active' : ''}`} onClick={() => setTab(t.key)}>{t.label}</button>)}
      </div>

      {/* ------------------------------------------------ console */}
      {tab === 'console' && sim && (
        <>
          {sim.cycles.length > 0 && (
            <div className="callout error">先修规则循环（规则错误，禁止据此登记）：
              {sim.cycles.map((c, i) => <span key={i} className="mono"> {c.join(' → ')}；</span>)}
            </div>
          )}
          <div className="card">
            <h2>教学班时段与有限座位（点击“花名册”查模拟端在册状态）</h2>
            <table>
              <thead><tr><th>教学班</th><th>课程</th><th>时段</th><th>教室/教师</th><th>座位</th><th>余</th><th></th></tr></thead>
              <tbody>
                {sim.sections.map((s) => (
                  <Fragment key={s.id}>
                    <tr>
                      <td className="mono">{s.section_no}</td>
                      <td>{s.course_code} {s.course_name}</td>
                      <td>{s.slot_text}</td>
                      <td className="muted">{s.room ?? '—'} / {s.teacher ?? '—'}</td>
                      <td style={{ minWidth: 150 }}><SeatBar enrolled={s.enrolled} capacity={s.capacity} remaining={s.remaining} /><div className="muted">{s.enrolled}/{s.capacity}{s.holding ? ` · 临保 ${s.holding}` : ''}</div></td>
                      <td><MiniBadge status={s.remaining <= 0 ? 'failed' : s.remaining <= 1 ? 'pending' : 'approved'} /> {s.remaining}</td>
                      <td><button className="btn small secondary" onClick={() => toggleRoster(s.id)}>{rosterSection === s.id ? '收起' : '花名册'}</button></td>
                    </tr>
                    {rosterSection === s.id && roster && (
                      <tr>
                        <td colSpan={7} style={{ background: '#f8fafd' }}>
                          <strong>{roster.section.section_no} 在册 {roster.roster.length} 人：</strong>
                          <span className="pill-row" style={{ marginTop: 6 }}>
                            {roster.roster.map((r) => (
                              <span key={r.enrollment_id} className="chip ind">
                                {r.display_name}（{r.username}）· <span className="mono">{r.group_key}</span>
                              </span>
                            ))}
                            {roster.roster.length === 0 && <span className="muted">无人在册</span>}
                          </span>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card">
            <h2>最近提交单（模拟端查得的正式登记结果）</h2>
            <BatchTable batches={sim.batches.slice(0, 10)} />
          </div>
        </>
      )}

      {/* ------------------------------------------------ rules */}
      {tab === 'rules' && (
        <>
          <div className="card">
            <h2>维护先修规则（all 全部通过 / any 任选一门通过）</h2>
            {!isCollege && <InfoCallout>当前岗位为只读查看；规则维护需学院管理员 chenadmin。</InfoCallout>}
            <div className="grid2">
              <div className="field"><label>目标课程课号</label><input list="course-codes" value={ruleCourse} onChange={(e) => setRuleCourse(e.target.value)} /></div>
              <div className="field"><label>关系模式</label>
                <select value={ruleMode} onChange={(e) => setRuleMode(e.target.value as 'all' | 'any')}>
                  <option value="all">all —— 所列先修全部已通过</option>
                  <option value="any">any —— 所列先修任选一门已通过</option>
                </select>
              </div>
            </div>
            <div className="field"><label>先修课程课号（逗号分隔，必须是稳定课号；同名不同课号不互通）</label>
              <input value={ruleCodes} onChange={(e) => setRuleCodes(e.target.value)} placeholder="X104 或 MATH101,X104" />
            </div>
            <datalist id="course-codes">
              <option value="A101" /><option value="B102" /><option value="C103" /><option value="X104" />
              <option value="MATH101" /><option value="MATH201" /><option value="MATH202" />
              <option value="DB301" /><option value="DB302" /><option value="CY101" /><option value="CY102" />
            </datalist>
            <button className="btn" disabled={!isCollege || busy}
              onClick={() => action(() => api.post('/api/registration/prereq-rules', {
                course_code: ruleCourse, mode: ruleMode,
                prereq_course_codes: ruleCodes.split(',').map((s) => s.trim()).filter(Boolean),
                term: '2026-2', day: 0,
              }), `先修规则 ${ruleCourse} 已保存（若形成先修循环会被拒绝）`)}>
              保存先修规则
            </button>
            <table style={{ marginTop: 14 }}>
              <thead><tr><th>目标课</th><th>模式</th><th>先修课</th><th>备注</th></tr></thead>
              <tbody>
                {regRules?.prereq_rules.map((r) => (
                  <tr key={r.id}><td className="mono">{r.course_code}</td><td><span className="chip">{r.mode}</span></td><td className="mono">{r.prereq_course_codes.join('、')}</td><td className="muted">{r.note}</td></tr>
                ))}
              </tbody>
            </table>
            <h2 style={{ marginTop: 18 }}>现有联修组</h2>
            <table>
              <thead><tr><th>组号</th><th>名称</th><th>成员</th></tr></thead>
              <tbody>
                {regRules?.coreq_groups.map((g) => (
                  <tr key={g.id}><td className="mono">{g.code}</td><td>{g.title}</td><td className="mono">{g.member_codes.join('、')}</td></tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>维护联修组（同学期必须同时登记；重叠自动合并为闭合组，循环合法）</h2>
            <div className="grid2">
              <div className="field"><label>组号</label><input value={groupCode} onChange={(e) => setGroupCode(e.target.value)} /></div>
              <div className="field"><label>组名称</label><input value={groupTitle} onChange={(e) => setGroupTitle(e.target.value)} placeholder="如：新增联修组" /></div>
            </div>
            <div className="field"><label>成员课程课号（逗号分隔，至少 2 门；A⇄B、三课闭环均可）</label>
              <input value={groupMembers} onChange={(e) => setGroupMembers(e.target.value)} />
            </div>
            <button className="btn" disabled={!isCollege || busy}
              onClick={() => action(() => api.post('/api/registration/coreq-groups', {
                code: groupCode, title: groupTitle || groupCode,
                member_codes: groupMembers.split(',').map((s) => s.trim()).filter(Boolean), term: '2026-2', day: 0,
              }), `联修组 ${groupCode} 已保存`)}>
              保存联修组
            </button>
          </div>

          <div className="card">
            <h2>开设教学班（时段 + 容量）</h2>
            <div className="grid3">
              <div className="field"><label>教学班号</label><input value={secNo} onChange={(e) => setSecNo(e.target.value)} /></div>
              <div className="field"><label>课程课号</label><input value={secCourse} onChange={(e) => setSecCourse(e.target.value)} /></div>
              <div className="field"><label>星期（1=周一）</label><input type="number" min={1} max={7} value={secDay} onChange={(e) => setSecDay(Number(e.target.value))} /></div>
              <div className="field"><label>起始节</label><input type="number" min={1} value={secStart} onChange={(e) => setSecStart(Number(e.target.value))} /></div>
              <div className="field"><label>结束节</label><input type="number" min={1} value={secEnd} onChange={(e) => setSecEnd(Number(e.target.value))} /></div>
              <div className="field"><label>容量</label><input type="number" min={0} value={secCap} onChange={(e) => setSecCap(Number(e.target.value))} /></div>
            </div>
            <button className="btn" disabled={!isCollege || busy}
              onClick={() => action(() => api.post('/api/registration/sections', {
                section_no: secNo, course_code: secCourse, term: '2026-2',
                day_of_week: secDay, start_period: secStart, end_period: secEnd,
                capacity: secCap, day: 0,
              }), `教学班 ${secNo} 已开设`)}>
              开设教学班
            </button>
          </div>
        </>
      )}

      {/* ------------------------------------------------ approval */}
      {tab === 'approval' && (
        <>
          <div className="card">
            <h2>待批先修例外（范围：本人 + 本课程 + 本学期；不增学分）</h2>
            <div className="field" style={{ maxWidth: 420 }}>
              <label>审批备注（可选）</label>
              <input value={decisionNote} onChange={(e) => setDecisionNote(e.target.value)} placeholder="批准/驳回依据" />
            </div>
            <table>
              <thead><tr><th>#</th><th>学生</th><th>课程</th><th>理由</th><th>申请日</th><th>操作</th></tr></thead>
              <tbody>
                {sim?.exceptions_pending.map((e) => (
                  <tr key={e.id}>
                    <td>#{e.id}</td>
                    <td>{students.find((s) => s.id === e.student_id)?.display_name ?? e.student_id}</td>
                    <td className="mono">{e.course_code}</td>
                    <td className="muted">{e.reason}</td>
                    <td>第{e.created_day}日</td>
                    <td className="row-actions">
                      <button className="btn small" disabled={!isCollege || busy} onClick={() => decide(e, true)}>批准</button>
                      <button className="btn small danger" disabled={!isCollege || busy} onClick={() => decide(e, false)}>驳回</button>
                    </td>
                  </tr>
                ))}
                {(sim?.exceptions_pending.length ?? 0) === 0 && <tr><td colSpan={6} className="muted">没有待批例外</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>全部例外单（含历史决定与撤回）</h2>
            <ExceptionTable college={isCollege} onRevoke={revokeException} />
          </div>

          <div className="card">
            <h2>学院确认解除联修绑定（学生退组内一门时可用）</h2>
            <div className="grid2">
              <div className="field"><label>学生</label>
                <select value={relStudent} onChange={(e) => setRelStudent(Number(e.target.value))}>
                  <option value={0}>请选择…</option>
                  {students.map((s) => <option key={s.id} value={s.id}>{s.display_name}（{s.username}）</option>)}
                </select>
              </div>
              <div className="field"><label>闭合组号（如 WD_AB / CMP:L301+L302+L303）</label>
                <input list="group-keys" value={relKey} onChange={(e) => setRelKey(e.target.value)} placeholder="WD_AB" />
                <datalist id="group-keys">
                  <option value="CORE_AB" /><option value="RACE_AB" /><option value="WD_AB" /><option value="ATOM_AB" />
                  <option value="CMP:L301+L302+L303" />
                </datalist>
              </div>
            </div>
            <div className="field"><label>解除理由（学院确认）</label><input value={relReason} onChange={(e) => setRelReason(e.target.value)} /></div>
            <button className="btn" disabled={!isCollege || busy} onClick={createRelease}>登记联修解除</button>
            <table style={{ marginTop: 14 }}>
              <thead><tr><th>#</th><th>学生</th><th>组</th><th>状态</th><th>理由</th><th></th></tr></thead>
              <tbody>
                {sim?.group_releases.map((r) => (
                  <tr key={r.id}>
                    <td>#{r.id}</td>
                    <td>{students.find((s) => s.id === r.student_id)?.display_name ?? r.student_id}</td>
                    <td className="mono">{r.group_key}</td>
                    <td><MiniBadge status={r.status} /></td>
                    <td className="muted">{r.reason}</td>
                    <td>{r.status === 'approved' && <button className="btn small secondary" disabled={!isCollege} onClick={() => revokeRelease(r.id)}>撤回解除</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>成绩确认：把“在修”课次登记为实际通过（X 后来通过的演示入口）</h2>
            <InfoCallout>成绩确认只更新真实已得分台账并解除先修证据待核；<strong>不会自动为任何教学班抢座或登记</strong>，学生仍需主动提交。</InfoCallout>
            <div className="field" style={{ maxWidth: 360 }}>
              <label>选择学生</label>
              <select value={gradeStudent} onChange={(e) => loadGradeFacts(Number(e.target.value))}>
                <option value={0}>请选择…</option>
                {students.map((s) => <option key={s.id} value={s.id}>{s.display_name}（{s.username}）</option>)}
              </select>
            </div>
            <table>
              <thead><tr><th>成绩事实#</th><th>课程</th><th>状态</th><th>学期</th><th>备注</th><th></th></tr></thead>
              <tbody>
                {gradeFacts.filter((f) => f.status === 'in_progress' || f.status === 'unknown').map((f) => (
                  <tr key={f.id}>
                    <td>#{f.id}</td><td className="mono">{f.course_code}</td><td><MiniBadge status={f.status === 'in_progress' ? 'holding' : 'revoked'} /> {f.status}</td>
                    <td>{f.term}</td><td className="muted">{f.note}</td>
                    <td><button className="btn small" disabled={!isCollege || busy} onClick={() => confirmPass(f.id)}>确认通过</button></td>
                  </tr>
                ))}
                {gradeStudent > 0 && gradeFacts.filter((f) => f.status === 'in_progress' || f.status === 'unknown').length === 0 && (
                  <tr><td colSpan={6} className="muted">该生没有在修/未知课次</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}

      {/* ------------------------------------------------ records */}
      {tab === 'records' && sim && (
        <>
          <div className="card">
            <h2>正式提交单与各组结果</h2>
            <BatchTable batches={sim.batches} />
          </div>
          <div className="card">
            <h2>名额临保台账（含整篮预演释放）</h2>
            <table>
              <thead><tr><th>#</th><th>学生</th><th>教学班</th><th>组</th><th>用途</th><th>状态</th><th>说明</th></tr></thead>
              <tbody>
                {sim.holds.map((h) => (
                  <tr key={h.id}>
                    <td>#{h.id}</td>
                    <td>{h.student_name ?? h.student_id}</td>
                    <td className="mono">{h.section_no ?? h.section_id}</td>
                    <td className="mono">{h.group_key ?? '—'}</td>
                    <td>{h.purpose === 'whole_rehearsal' ? '整篮预演' : '分组提交'}</td>
                    <td><MiniBadge status={h.status} /></td>
                    <td className="muted">{h.reason ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card">
            <h2>真实退选台账</h2>
            <table>
              <thead><tr><th>#</th><th>学生</th><th>课程</th><th>方式</th><th>原因</th><th>日</th></tr></thead>
              <tbody>
                {sim.withdrawals.map((w) => (
                  <tr key={w.id}>
                    <td>#{w.id}</td><td>{w.student_name ?? w.student_id}</td><td className="mono">{w.course_code}</td>
                    <td>{w.kind}</td><td className="muted">{w.reason}</td><td>第{w.day}日</td>
                  </tr>
                ))}
                {sim.withdrawals.length === 0 && <tr><td colSpan={6} className="muted">暂无退选</td></tr>}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}

// The sim overview payload does not include rule rows; the rules tab loads
// /api/registration/rules into regRules (see load()).

function BatchTable({ batches }: { batches: SubmitBatch[] }) {
  return (
    <table>
      <thead><tr><th>组号</th><th>学生</th><th>协议/状态</th><th>各组结果</th><th>汇总</th></tr></thead>
      <tbody>
        {batches.map((b) => (
          <tr key={b.id}>
            <td className="batch-no">{b.batch_no}</td>
            <td>#{b.student_id}</td>
            <td className="muted">{b.protocol}<br /><MiniBadge status={b.status === 'all_failed' ? 'failed' : 'approved'} /></td>
            <td className="pill-row">{b.groups.map((g) => (
              <span key={g.id} title={g.reasons.join('；')}><MiniBadge status={g.status} /> <span className="mono muted" style={{ fontSize: 11 }}>{g.group_key}</span></span>
            ))}</td>
            <td className="muted">成 {b.summary.succeeded ?? 0} / 败 {b.summary.failed ?? 0}</td>
          </tr>
        ))}
        {batches.length === 0 && <tr><td colSpan={5} className="muted">暂无提交单</td></tr>}
      </tbody>
    </table>
  )
}

function ExceptionTable({ college, onRevoke }: { college: boolean; onRevoke: (e: PrereqException) => void }) {
  const [rows, setRows] = useState<PrereqException[]>([])
  useEffect(() => {
    api.get<PrereqException[]>('/api/registration/exceptions').then(setRows).catch(() => undefined)
  }, [])
  return (
    <table>
      <thead><tr><th>#</th><th>学生</th><th>课程/学期</th><th>状态</th><th>决定/撤回</th><th></th></tr></thead>
      <tbody>
        {rows.map((e) => (
          <tr key={e.id}>
            <td>#{e.id}</td>
            <td>#{e.student_id}</td>
            <td className="mono">{e.course_code} / {e.term}</td>
            <td><MiniBadge status={e.status} /></td>
            <td className="muted">{e.decision_note ?? e.reason}{e.revoke_note ? <><br />撤回：{e.revoke_note}</> : null}</td>
            <td>{e.status === 'approved' && college && <button className="btn small secondary" onClick={() => onRevoke(e)}>撤回</button>}</td>
          </tr>
        ))}
        {rows.length === 0 && <tr><td colSpan={6} className="muted">暂无例外单</td></tr>}
      </tbody>
    </table>
  )
}
