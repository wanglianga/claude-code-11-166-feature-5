import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { ErrorCallout, InfoCallout } from '../components'
import type {
  BasketReport,
  Course,
  PrereqEvidence,
  RegOverview,
  RegSection,
  RegRulesResponse,
  RegEnrollment,
  SubmitBatch,
  User,
} from '../types'

const TABS = [
  { key: 'basket', label: '个人课篮与正式提交' },
  { key: 'evidence', label: '先修证据' },
  { key: 'groups', label: '联修组解释' },
  { key: 'roster', label: '名额与正式登记' },
  { key: 'exceptions', label: '例外与退补选' },
] as const

type TabKey = (typeof TABS)[number]['key']

function RegBadge({ status }: { status: string }) {
  const map: Record<string, { kind: 'green' | 'amber' | 'red' | 'blue' | 'gray'; label: string }> = {
    succeeded: { kind: 'green', label: '正式已成' },
    already_enrolled: { kind: 'blue', label: '此前已在册' },
    failed: { kind: 'red', label: '未成' },
    pending: { kind: 'amber', label: '待审批' },
    approved: { kind: 'green', label: '已批准' },
    rejected: { kind: 'red', label: '已驳回' },
    revoked: { kind: 'gray', label: '已撤回' },
    enrolled: { kind: 'green', label: '正式在册' },
    withdrawn: { kind: 'gray', label: '已退选' },
    holding: { kind: 'amber', label: '名额临保' },
    converted: { kind: 'green', label: '临保已转正式' },
    released: { kind: 'gray', label: '临保已释放' },
    passed: { kind: 'green', label: '已通过' },
    in_progress: { kind: 'amber', label: '在修（不算通过）' },
    unknown: { kind: 'gray', label: '待核/未知' },
    missing: { kind: 'gray', label: '无通过记录' },
    failed_grade: { kind: 'red', label: '未通过' },
  }
  const m = map[status] ?? { kind: 'gray' as const, label: status }
  return <span className={`badge ${m.kind}`}>{m.label}</span>
}

function SeatBar({ s }: { s: RegSection }) {
  const pct = s.capacity > 0 ? Math.min(100, Math.round((s.enrolled / s.capacity) * 100)) : 100
  const cls = s.remaining <= 0 ? 'full' : s.remaining <= 1 ? 'mid' : ''
  return (
    <span className="seat-bar" title={`容量 ${s.capacity}，在册 ${s.enrolled}，余 ${s.remaining}`}>
      <i className={cls} style={{ width: `${pct}%` }} />
    </span>
  )
}

function BatchResultView({ batch, onQuery }: { batch: SubmitBatch; onQuery?: () => void }) {
  return (
    <div className="result-panel">
      <div className="flex" style={{ marginBottom: 8 }}>
        <strong>提交单</strong>
        <span className="batch-no">{batch.batch_no}</span>
        <RegBadge status={batch.status === 'all_failed' ? 'failed' : 'approved'} />
        <span className="muted">
          协议：按联修闭合组逐组登记 · 已确认部分登记 · 第{batch.created_day}日
        </span>
        {onQuery && <button className="btn small secondary" onClick={onQuery}>刷新此单</button>}
      </div>
      <table className="mini-table">
        <thead>
          <tr><th>闭合组</th><th>成员课程</th><th>结果</th><th>说明 / 依据</th></tr>
        </thead>
        <tbody>
          {batch.groups.map((g) => (
            <tr key={g.id}>
              <td className="mono">{g.group_key}<br /><span className="muted">{g.group_title}</span></td>
              <td>{g.course_codes.join('、')}</td>
              <td><RegBadge status={g.status} />{g.enrollment_ids.length > 0 && (
                <div className="muted">正式登记 #{g.enrollment_ids.join(', #')}</div>
              )}</td>
              <td>
                {g.reasons.length > 0
                  ? <ul className="group-reasons" style={{ marginTop: 0 }}>{g.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
                  : <span className="muted">两课教学班状态在同一事务内一同成立</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="muted" style={{ marginTop: 8 }}>
        如提交回复未知，不要重复占座：用组号 <span className="batch-no">{batch.batch_no}</span> 在下方“按组号查询”即可取回原结果。
      </div>
    </div>
  )
}

export default function BasketPage() {
  const { user } = useAuth()
  const isCounselor = user?.role === 'counselor'
  const [students, setStudents] = useState<User[]>([])
  const [studentId, setStudentId] = useState<number>(user?.role === 'student' ? user.id : 0)

  const [ov, setOv] = useState<RegOverview | null>(null)
  const [rules, setRules] = useState<RegRulesResponse | null>(null)
  const [sections, setSections] = useState<RegSection[]>([])
  const [courses, setCourses] = useState<Course[]>([])
  const [evidence, setEvidence] = useState<PrereqEvidence[]>([])

  const [tab, setTab] = useState<TabKey>('basket')
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [report, setReport] = useState<BasketReport | null>(null)
  const [batchResult, setBatchResult] = useState<SubmitBatch | null>(null)
  const [rehearsal, setRehearsal] = useState<{ whole_ready: boolean; blockers: string[]; released_hold_ids: number[] } | null>(null)
  const [consent, setConsent] = useState(false)
  const [queryNo, setQueryNo] = useState('')
  const [withdrawTarget, setWithdrawTarget] = useState<RegEnrollment | null>(null)
  const [replaceSection, setReplaceSection] = useState<number | ''>('')
  const [exCourse, setExCourse] = useState('A101')
  const [exReason, setExReason] = useState('')
  const [day, setDay] = useState(0)

  useEffect(() => {
    api.get<User[]>('/api/users?role=student').then(setStudents).catch(() => undefined)
    api.get<RegRulesResponse>('/api/registration/rules').then(setRules).catch(() => undefined)
    api.get<RegSection[]>('/api/registration/sections').then(setSections).catch(() => undefined)
    api.get<Course[]>('/api/courses').then(setCourses).catch(() => undefined)
  }, [])

  const load = useCallback(async (sid: number) => {
    if (!sid) return
    setError(null)
    try {
      const [o, ev] = await Promise.all([
        api.get<RegOverview>(`/api/registration/students/${sid}/overview`),
        api.get<{ evidence: PrereqEvidence[] }>(`/api/registration/students/${sid}/prereq-evidence`),
      ])
      setOv(o)
      setReport(o.precheck)
      setEvidence(ev.evidence)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    if (studentId) load(studentId)
  }, [studentId, load])

  const courseName = useCallback((code: string) => courses.find((c) => c.code === code)?.name ?? code, [courses])
  const componentByCourse = useMemo(() => {
    const m: Record<string, RegRulesResponse['components'][number]> = {}
    rules?.components.forEach((c) => c.members.forEach((code) => { m[code] = c }))
    return m
  }, [rules])

  async function runAction(fn: () => Promise<void>, okMsg?: string) {
    setError(null); setMsg(null); setBusy(true)
    try {
      await fn()
      if (okMsg) setMsg(okMsg)
      await load(studentId)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function refreshPrecheck() {
    await runAction(async () => {
      const r = await api.post<BasketReport>('/api/registration/basket/precheck', { student_id: studentId, term: '2026-2' })
      setReport(r)
      setBatchResult(null)
      setMsg(`预查完成：${r.groups.length} 个闭合组，${r.problems.length} 项待处理`)
    })
  }

  async function runRehearsal() {
    await runAction(async () => {
      const r = await api.post<{ whole_ready: boolean; blockers: string[]; released_hold_ids: number[] }>(
        '/api/registration/basket/whole-rehearsal', { student_id: studentId, term: '2026-2', day })
      setRehearsal(r)
    })
  }

  async function submitGroups() {
    if (!report || report.groups.length === 0) { setError('课篮为空，请先加入教学班'); return }
    if (!consent) { setError('提交前必须勾选：已知晓分组并明确允许部分登记'); return }
    const clientId = typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `cli-${Date.now()}-${Math.floor(Math.random() * 1e6)}`
    await runAction(async () => {
      const r = await api.post<{ batch: SubmitBatch; replay: boolean }>('/api/registration/submit', {
        student_id: studentId, term: '2026-2', client_submit_id: clientId,
        consent_partial: true, consent_group_keys: report.groups.map((g) => g.key), day,
      })
      setBatchResult(r.batch)
      setConsent(false)
      setMsg(r.replay ? '该提交键已处理过，返回原提交单（未重复占座）' : '正式提交处理完成，请查看各组结果')
    })
  }

  async function queryBatch(no?: string) {
    const key = (no ?? queryNo).trim()
    if (!key) { setError('请输入提交组号（如 SB000001）'); return }
    setError(null)
    try {
      const b = await api.get<SubmitBatch>(`/api/registration/submit-batches/${encodeURIComponent(key)}`)
      setBatchResult(b)
      setTab('basket')
    } catch (e) { setError((e as Error).message) }
  }

  async function addSection(sectionId: number) {
    await runAction(() => api.post('/api/registration/basket/items', { student_id: studentId, section_id: sectionId, day }),
      '已加入课篮（仅为拟修计划，不占名额、不增学分）')
  }

  async function addGroup(groupCode: string) {
    await runAction(() => api.post('/api/registration/basket/add-group', { student_id: studentId, group_code: groupCode, term: '2026-2', day }),
      `已按联修组 ${groupCode} 整组加入课篮`)
  }

  async function removeItem(itemId: number) {
    await runAction(() => api.del(`/api/registration/basket/items/${itemId}`), '已从课篮移除')
  }

  async function applyException() {
    if (!exCourse.trim()) { setError('请选择需要例外的课程'); return }
    await runAction(() => api.post('/api/registration/exceptions', {
      student_id: studentId, course_code: exCourse, term: '2026-2', reason: exReason || undefined, day,
    }), '先修例外申请已提交，等待学院审批')
    setExReason('')
  }

  async function doWithdraw() {
    if (!withdrawTarget) return
    const body: Record<string, unknown> = { reason: '学生在课篮页办理退选', day }
    if (replaceSection !== '') {
      body.resolution = 'replace'
      body.new_section_id = Number(replaceSection)
    } else {
      body.resolution = 'cascade'
    }
    await runAction(async () => {
      await api.post(`/api/registration/enrollments/${withdrawTarget.id}/withdraw`, body)
      setWithdrawTarget(null)
      setReplaceSection('')
      setMsg('退选办理完成（临保/在册/退选记录分别留痕）')
    })
  }

  const liveEnrollments = useMemo(
    () => (ov?.enrollments ?? []).filter((e) => e.status === 'enrolled'),
    [ov],
  )
  const withdrawSiblings = useMemo(() => {
    if (!withdrawTarget) return []
    return liveEnrollments.filter((e) => e.group_key === withdrawTarget.group_key)
  }, [withdrawTarget, liveEnrollments])
  const activeRelease = useMemo(() => {
    if (!withdrawTarget) return null
    return ov?.group_releases.find((r) => r.status === 'approved' && r.group_key === withdrawTarget.group_key) ?? null
  }, [withdrawTarget, ov])
  const replaceOptions = useMemo(() => {
    if (!withdrawTarget) return []
    return sections.filter((s) => s.course_code === withdrawTarget.course_code
      && s.id !== withdrawTarget.section_id && s.active && s.remaining > 0)
  }, [withdrawTarget, sections])

  return (
    <div>
      <h1 className="page-title">个人课篮 · 先修/联修 · 学期登记模拟端</h1>
      <p className="page-desc">
        课篮只是<strong>拟修计划</strong>；平台唯一正式提交协议为
        <strong>「按不可分联修闭合组逐组登记、允许部分登记」</strong>——提交前需明确知情并勾选；
        任何路径都不拆联修组，每组两课状态同成同败。先修只认已确认通过课次，在修/待核不算通过。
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
      {msg && <div className="callout success">✓ {msg}</div>}

      <div className="grid3">
        <div className="stat"><div className="num">{ov?.precheck.ledger.earned_credits ?? 0}</div><div className="lbl">真实已得分（学分·成绩事实）</div></div>
        <div className="stat"><div className="num">{ov?.precheck.ledger.enrolled_credits ?? 0}</div><div className="lbl">本学期正式在册（学分·登记）</div></div>
        <div className="stat"><div className="num">{ov?.precheck.ledger.basket_credits ?? 0}</div><div className="lbl">课篮拟修（学分·计划，不增学分）</div></div>
      </div>

      <div className="tabs">
        {TABS.map((t) => (
          <button key={t.key} className={`tab-btn ${tab === t.key ? 'active' : ''}`} onClick={() => setTab(t.key)}>{t.label}</button>
        ))}
      </div>

      {/* ---------------------------------------------------------- basket */}
      {tab === 'basket' && studentId > 0 && (
        <>
          <div className="card">
            <h2>① 课篮中的教学班（保存的计划）</h2>
            <InfoCallout>
              课篮条目指向具体<strong>教学班</strong>（时段+有限座位）。加入课篮不预占名额、不产生在册记录；
              联修课程请整组加入。
            </InfoCallout>
            <table>
              <thead><tr><th>教学班</th><th>课程</th><th>时段</th><th>教室/教师</th><th>名额</th><th>组</th><th></th></tr></thead>
              <tbody>
                {(ov?.basket ?? []).map((it) => {
                  const s = it.section
                  const comp = componentByCourse[s.course_code]
                  return (
                    <tr key={it.id}>
                      <td className="mono">{s.section_no}</td>
                      <td>{s.course_code} {s.course_name}<div className="muted">{s.credits} 学分</div></td>
                      <td>{s.slot_text}</td>
                      <td className="muted">{s.room ?? '—'}<br />{s.teacher ?? '—'}</td>
                      <td style={{ minWidth: 130 }}><SeatBar s={s} /><div className="muted">余 {s.remaining}/{s.capacity}</div></td>
                      <td>{comp ? <span className={`chip ${comp.is_coreq ? 'coreq' : 'ind'}`}>{comp.key}</span> : <span className="chip ind">独立</span>}</td>
                      <td><button className="btn danger small" onClick={() => removeItem(it.id)} disabled={busy}>移除</button></td>
                    </tr>
                  )
                })}
                {(ov?.basket.length ?? 0) === 0 && <tr><td colSpan={7} className="muted">课篮为空，从下方教学班目录加入</td></tr>}
              </tbody>
            </table>
            <div className="flex" style={{ marginTop: 12 }}>
              <div style={{ width: 110 }}>
                <label>演示日</label>
                <input type="number" value={day} onChange={(e) => setDay(Number(e.target.value))} />
              </div>
              <button className="btn" onClick={refreshPrecheck} disabled={busy}>② 预查时段 / 资格 / 名额</button>
              <button className="btn secondary" onClick={runRehearsal} disabled={busy}>整篮预演（对照“整篮一次登记”边界）</button>
            </div>
            {rehearsal && (
              <div className={`callout ${rehearsal.whole_ready ? 'success' : 'warn'}`} style={{ marginTop: 12 }}>
                {rehearsal.whole_ready
                  ? '整篮预演：全部资格与名额齐备；本平台正式协议为分组登记，预演临保已全部释放。'
                  : <>整篮预演结论：<strong>整篮未齐 → 已取得的临时保位（含联修 AB）全部释放，全篮不正式登记</strong>。阻断项：
                    <ul style={{ margin: '6px 0 0' }}>{rehearsal.blockers.map((b, i) => <li key={i}>{b}</li>)}</ul>
                    <div className="muted">本次释放临保 {rehearsal.released_hold_ids.length} 条，可在“名额与正式登记”页查看临保台账。</div>
                  </>}
              </div>
            )}
          </div>

          <div className="card">
            <h2>② 预查结果：按不可分闭合组判定</h2>
            {!report && <div className="muted">点击“预查”或页面加载后自动展示最新预查。</div>}
            {report?.groups.map((g) => (
              <div key={g.key} className={`group-card ${g.eligible ? 'ok' : 'bad'}`}>
                <div className="group-head">
                  {g.eligible ? <RegBadge status="approved" /> : <RegBadge status="failed" />}
                  <strong>{g.title}</strong>
                  <span className={`chip ${g.is_coreq ? 'coreq' : 'ind'}`}>{g.key}</span>
                  {g.is_coreq && <span className="muted">不可拆闭合组 · 成员 {g.members.join('、')}</span>}
                  {g.missing_members.length > 0 && <span className="chip bad">缺成员 {g.missing_members.join('、')}</span>}
                </div>
                <table className="mini-table">
                  <thead><tr><th>教学班</th><th>课程</th><th>时段</th><th>名额</th><th>先修判定</th></tr></thead>
                  <tbody>
                    {g.sections.map((s) => {
                      const pc = g.prereq[s.course_code]
                      return (
                        <tr key={s.id}>
                          <td className="mono">{s.section_no}{s.already_enrolled && <span className="chip ok">已在册</span>}</td>
                          <td>{s.course_code}</td>
                          <td>{s.slot_text}</td>
                          <td>余 {s.remaining}/{s.capacity}</td>
                          <td>
                            {pc ? (
                              pc.ok
                                ? <span className="chip ok">{pc.waived_by_exception_id ? '例外放行' : '先修满足'}</span>
                                : <span className="chip bad">{pc.reason.slice(0, 60)}</span>
                            ) : <span className="muted">—</span>}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
                {g.reasons.length > 0 && <ul className="group-reasons">{g.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
              </div>
            ))}
            {report && report.groups.length === 0 && <div className="muted">课篮中没有可判定的教学班。</div>}
          </div>

          <div className="card">
            <h2>③ 正式提交（平台协议：分组逐组登记 + 明确允许部分登记）</h2>
            <div className="consent-box">
              <label className="check">
                <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                <span>
                  我已查看课篮的分组结果，知道本篮分为以下<strong>不可拆联修闭合组/独立组</strong>：
                  <span className="pill-row" style={{ marginTop: 6 }}>
                    {(report?.groups ?? []).map((g) => (
                      <span key={g.key} className={`chip ${g.is_coreq ? 'coreq' : 'ind'}`}>{g.key}（{g.members.join('+')}）</span>
                    ))}
                  </span>
                  我明确<strong>允许部分登记</strong>：合格的组先正式成立，未成的组（如无关独立课缺额）保留为待补，
                  我会在“例外与退补选”页处理后续补退选。任何组都不会被拆开登记。
                </span>
              </label>
            </div>
            <div className="flex">
              <button className="btn" onClick={submitGroups} disabled={busy || !consent || !report || report.groups.length === 0}>
                按闭合组一次提交（各组原子成败）
              </button>
              <span className="muted">提交幂等：重复点击/网络未知请用组号查询，不会重复占座</span>
            </div>
            {batchResult && <BatchResultView batch={batchResult} onQuery={() => queryBatch(batchResult.batch_no)} />}
            <div className="flex" style={{ marginTop: 16 }}>
              <input style={{ maxWidth: 260 }} placeholder="按提交组号查询，如 SB000006" value={queryNo} onChange={(e) => setQueryNo(e.target.value)} />
              <button className="btn secondary" onClick={() => queryBatch()}>按组号查询结果</button>
            </div>
          </div>

          <div className="card">
            <h2>教学班目录（加入课篮）</h2>
            <table>
              <thead><tr><th>教学班</th><th>课程</th><th>时段</th><th>名额</th><th>关系</th><th>操作</th></tr></thead>
              <tbody>
                {sections.map((s) => {
                  const comp = componentByCourse[s.course_code]
                  return (
                    <tr key={s.id}>
                      <td className="mono">{s.section_no}</td>
                      <td>{s.course_code} {s.course_name}</td>
                      <td>{s.slot_text}</td>
                      <td style={{ minWidth: 120 }}><SeatBar s={s} /><div className="muted">余 {s.remaining}/{s.capacity}</div></td>
                      <td>{comp ? <span className={`chip ${comp.is_coreq ? 'coreq' : 'ind'}`}>{comp.key}</span> : <span className="chip ind">独立</span>}</td>
                      <td className="row-actions">
                        <button className="btn small" onClick={() => addSection(s.id)} disabled={busy}>加入课篮</button>
                        {comp?.is_coreq && comp.group_codes[0] && (
                          <button className="btn small secondary" onClick={() => addGroup(comp.group_codes[0])} disabled={busy}>
                            整组加入 {comp.group_codes[0]}
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}

      {/* ---------------------------------------------------------- evidence */}
      {tab === 'evidence' && studentId > 0 && (
        <div className="card">
          <h2>先修要求与“已确认通过课次”证据</h2>
          <InfoCallout>
            先修是<strong>有方向、跨学期</strong>的箭头：只认成绩事实中未失效的“通过”课次（含学期/次数）；
            在修、未知/待核、未通过、缺记录都不能当通过。学院例外只覆盖本人、本课程、本学期，且不增加学分。
          </InfoCallout>
          {rules?.cycle_error && (
            <div className="callout error">检测到先修规则循环（规则错误，需学院修正）：
              {rules.prereq_cycles.map((c, i) => <span key={i} className="mono"> {c.join(' → ')}；</span>)}
            </div>
          )}
          {evidence.map((e) => (
            <div key={e.course_code} className={`group-card ${e.ok ? 'ok' : 'bad'}`}>
              <div className="group-head">
                <strong className="mono">{e.course_code}</strong>
                <span>{courseName(e.course_code)}</span>
                <span className="chip">{e.mode === 'all' ? '全部先修（all）' : e.mode === 'any' ? '任选先修（any）' : '无先修规则'}</span>
                {e.ok ? <RegBadge status="approved" /> : <RegBadge status="failed" />}
                {e.waived_by_exception_id && <span className="chip ok">学院例外 #{e.waived_by_exception_id} 生效（限本人本课本学期）</span>}
                {e.rule_cycle && <span className="chip bad">先修循环规则错误</span>}
              </div>
              <table className="mini-table">
                <thead><tr><th>先修课号</th><th>证据状态</th><th>通过课次 / 学期</th><th>判定说明</th></tr></thead>
                <tbody>
                  {e.items.map((it) => (
                    <tr key={it.code}>
                      <td className="mono">{it.code} {courseName(it.code)}</td>
                      <td><RegBadge status={it.satisfied ? 'passed' : it.state === 'in_progress' ? 'in_progress' : it.state === 'unknown' ? 'unknown' : it.state === 'failed' ? 'failed_grade' : 'missing'} /></td>
                      <td className="muted">{it.term ? `${it.term} 学期 · 第${it.attempt}次 · 事实#${it.fact_id}` : '—'}</td>
                      <td>{it.detail}</td>
                    </tr>
                  ))}
                  {e.items.length === 0 && <tr><td colSpan={4} className="muted">该课程未定义先修</td></tr>}
                </tbody>
              </table>
              <div className="muted" style={{ marginTop: 6 }}>结论：{e.reason}</div>
            </div>
          ))}
        </div>
      )}

      {/* ---------------------------------------------------------- groups */}
      {tab === 'groups' && (
        <div className="card">
          <h2>联修组与闭合解释（与先修箭头严格区分）</h2>
          <div className="grid2">
            <div className="kv">
              <div className="k">先修箭头（Prerequisite）</div>
              <div className="flow">
                <span className="node">X104 先修</span><span className="arrow">→</span><span className="node">A101</span>
              </div>
              <div className="flow-note">有方向、可跨学期；必须已有确认通过课次；不满足则 A 不能登记，可申请有范围例外；先修循环是规则错误。</div>
            </div>
            <div className="kv">
              <div className="k">联修箭头（Co-requisite）</div>
              <div className="flow">
                <span className="node">A101</span><span className="arrow co">⇄</span><span className="node">B102</span>
              </div>
              <div className="flow-note">同学期、必须同时登记；整组是不可拆闭合组，原子成败；A 要求同修 B、B 要求同修 A 不是无解，而是一个闭合组；多组重叠会合并为更大闭合组（如三课闭环）。</div>
            </div>
          </div>

          <h2 style={{ marginTop: 18 }}>本学期联修组（学院定义）</h2>
          {rules?.coreq_groups.map((g) => {
            const comp = rules.components.find((c) => c.group_codes.includes(g.code) && c.members.length >= g.member_codes.length)
            return (
              <div key={g.code} className="group-card">
                <div className="group-head">
                  <span className="chip coreq">{g.code}</span>
                  <strong>{g.title}</strong>
                </div>
                <div className="flow">
                  {g.member_codes.map((code, i) => (
                    <span key={code} style={{ display: 'contents' }}>
                      {i > 0 && <span className="arrow co">⇄</span>}
                      <span className="node">{code} {courseName(code)}</span>
                    </span>
                  ))}
                </div>
                <div className="muted">{g.note ?? '所有成员必须在同一学期同时登记，不能只选其中一门。'}</div>
                {comp && comp.key !== g.code && (
                  <div className="callout info" style={{ margin: '8px 0 0' }}>
                    与其他联修组重叠后，并查集合并为闭合组 <span className="batch-no">{comp.key}</span>：
                    实际不可拆成员为 {comp.members.join('、')}（跨三课闭环）。
                  </div>
                )}
                {studentId > 0 && (
                  <button className="btn small" style={{ marginTop: 8 }} onClick={() => addGroup(g.code)} disabled={busy}>
                    整组加入我的课篮
                  </button>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* ---------------------------------------------------------- roster */}
      {tab === 'roster' && studentId > 0 && (
        <>
          <div className="card">
            <h2>教学班名额（实际时段与有限座位）</h2>
            <table>
              <thead><tr><th>教学班</th><th>课程</th><th>时段</th><th>教室</th><th>名额进度</th><th>余座</th></tr></thead>
              <tbody>
                {sections.map((s) => (
                  <tr key={s.id}>
                    <td className="mono">{s.section_no}</td>
                    <td>{s.course_code} {s.course_name}</td>
                    <td>{s.slot_text}</td>
                    <td className="muted">{s.room ?? '—'}</td>
                    <td style={{ minWidth: 160 }}><SeatBar s={s} /><div className="muted">{s.enrolled}/{s.capacity} 已在册{s.holding > 0 ? `，${s.holding} 临保中` : ''}</div></td>
                    <td><RegBadge status={s.remaining <= 0 ? 'failed' : s.remaining <= 1 ? 'pending' : 'approved'} /> {s.remaining}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>我的正式在册（Enrollment 台账，不等于已得分）</h2>
            <table>
              <thead><tr><th>登记#</th><th>教学班</th><th>课程</th><th>时段</th><th>闭合组</th><th>状态/退选</th></tr></thead>
              <tbody>
                {(ov?.enrollments ?? []).map((e) => (
                  <tr key={e.id} style={e.status === 'withdrawn' ? { opacity: 0.55 } : undefined}>
                    <td>#{e.id}{e.batch_id ? <div className="muted">单 #{e.batch_id}</div> : null}</td>
                    <td className="mono">{e.section_no}</td>
                    <td>{e.course_code} {e.course_name}<div className="muted">{e.credits} 学分（在册拟修）</div></td>
                    <td>{e.slot_text}</td>
                    <td><span className="chip coreq">{e.group_key}</span></td>
                    <td>
                      <RegBadge status={e.status} />
                      {e.status === 'withdrawn' && <div className="muted">第{e.withdrawn_day}日退选 · {e.withdraw_kind}</div>}
                      {e.status === 'enrolled' && (
                        <button className="btn danger small" style={{ marginTop: 4 }}
                          onClick={() => { setWithdrawTarget(e); setReplaceSection('') }} disabled={busy}>退选/补退选</button>
                      )}
                    </td>
                  </tr>
                ))}
                {(ov?.enrollments.length ?? 0) === 0 && <tr><td colSpan={6} className="muted">暂无正式在册记录（课篮计划尚未提交成功）</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>名额临保台账（SeatHold，与正式登记、真实退选分开记录）</h2>
            <table>
              <thead><tr><th>#</th><th>教学班</th><th>组</th><th>用途</th><th>状态</th><th>说明</th><th>日</th></tr></thead>
              <tbody>
                {(ov?.holds ?? []).map((h) => (
                  <tr key={h.id}>
                    <td>#{h.id}</td>
                    <td className="mono">{sections.find((s) => s.id === h.section_id)?.section_no ?? h.section_id}</td>
                    <td className="mono">{h.group_key ?? '—'}</td>
                    <td>{h.purpose === 'whole_rehearsal' ? '整篮预演' : '分组提交'}</td>
                    <td><RegBadge status={h.status} /></td>
                    <td className="muted">{h.reason ?? '—'}</td>
                    <td>第{h.created_day}日{h.resolved_day !== null ? ` / 处理于第${h.resolved_day}日` : ''}</td>
                  </tr>
                ))}
                {(ov?.holds.length ?? 0) === 0 && <tr><td colSpan={7} className="muted">暂无临保记录</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>我的提交单历史（哪些正式已成、哪些未成）</h2>
            <table>
              <thead><tr><th>组号</th><th>日</th><th>汇总</th><th>各组</th><th></th></tr></thead>
              <tbody>
                {(ov?.batches ?? []).map((b) => (
                  <tr key={b.id}>
                    <td className="batch-no">{b.batch_no}</td>
                    <td>第{b.created_day}日</td>
                    <td className="muted">成 {b.summary.succeeded ?? 0} / 在册 {b.summary.already_enrolled ?? 0} / 败 {b.summary.failed ?? 0}</td>
                    <td className="pill-row">{b.groups.map((g) => <RegBadge key={g.id} status={g.status} />)}</td>
                    <td><button className="btn small secondary" onClick={() => setBatchResult(b)}>查看</button></td>
                  </tr>
                ))}
                {(ov?.batches.length ?? 0) === 0 && <tr><td colSpan={5} className="muted">暂无提交单</td></tr>}
              </tbody>
            </table>
            {batchResult && <BatchResultView batch={batchResult} />}
          </div>
        </>
      )}

      {/* ---------------------------------------------------------- exceptions */}
      {tab === 'exceptions' && studentId > 0 && (
        <>
          <div className="card">
            <h2>我的在册课程与退补选（联修完整性约束）</h2>
            <InfoCallout>
              退掉联修组内一门时，系统要求：整组同时退、或换同课程合法教学班补位、或凭学院联修解除单单独退；
              不能先删 B 留下无资格的 A。点击“办理退选”后在页面底部选择处理方式。
            </InfoCallout>
            <table>
              <thead><tr><th>教学班</th><th>课程</th><th>时段</th><th>闭合组</th><th>状态</th><th></th></tr></thead>
              <tbody>
                {liveEnrollments.map((e) => (
                  <tr key={e.id}>
                    <td className="mono">{e.section_no}</td>
                    <td>{e.course_code} {e.course_name}</td>
                    <td>{e.slot_text}</td>
                    <td><span className="chip coreq">{e.group_key}</span></td>
                    <td><RegBadge status={e.status} /></td>
                    <td><button className="btn danger small" onClick={() => { setWithdrawTarget(e); setReplaceSection('') }} disabled={busy}>办理退选/补位</button></td>
                  </tr>
                ))}
                {liveEnrollments.length === 0 && <tr><td colSpan={6} className="muted">当前无正式在册课程；提交成功后可在此办理退补选。</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>申请有范围的先修例外（学院审批）</h2>
            <InfoCallout>
              例外严格限定<strong>本人 + 该课程 + 本学期</strong>，只豁免先修资格，<strong>不增加已获学分</strong>，
              也不绕过联修组、时段冲突与名额。学院可撤回；撤回后新登记按当前先修依据重新校验，旧拒绝与旧批准均留痕。
            </InfoCallout>
            <div className="grid2">
              <div className="field">
                <label>目标课程（先修被豁免的课）</label>
                <select value={exCourse} onChange={(e) => setExCourse(e.target.value)}>
                  {rules?.prereq_rules.map((r) => (
                    <option key={r.id} value={r.course_code}>{r.course_code} {courseName(r.course_code)}（{r.mode === 'all' ? '全部' : '任选'}先修）</option>
                  ))}
                  {courses.filter((c) => !rules?.prereq_rules.some((r) => r.course_code === c.code)).map((c) => (
                    <option key={c.id} value={c.code}>{c.code} {c.name}（无规则课程也可申请）</option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>申请理由</label>
                <input value={exReason} onChange={(e) => setExReason(e.target.value)} placeholder="如：先修 X 本学期已参加考核，预计通过" />
              </div>
            </div>
            <button className="btn" onClick={applyException} disabled={busy}>提交例外申请</button>
          </div>

          <div className="card">
            <h2>我的例外单</h2>
            <table>
              <thead><tr><th>#</th><th>课程/学期</th><th>状态</th><th>申请/审批说明</th><th>时间</th></tr></thead>
              <tbody>
                {(ov?.exceptions ?? []).map((e) => (
                  <tr key={e.id}>
                    <td>#{e.id}</td>
                    <td className="mono">{e.course_code}<div className="muted">{e.term} · 仅限本人本课</div></td>
                    <td><RegBadge status={e.status} /></td>
                    <td className="muted">
                      申请：{e.reason}<br />
                      {e.decision_note ? <>审批：{e.decision_note}（第{e.decided_day}日）</> : null}
                      {e.revoke_note ? <>撤回：{e.revoke_note}（第{e.revoked_day}日）</> : null}
                    </td>
                    <td>第{e.created_day}日</td>
                  </tr>
                ))}
                {(ov?.exceptions.length ?? 0) === 0 && <tr><td colSpan={5} className="muted">暂无例外申请</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>学院联修解除确认（GroupRelease）</h2>
            <table>
              <thead><tr><th>#</th><th>闭合组</th><th>状态</th><th>理由/撤回</th><th>日</th></tr></thead>
              <tbody>
                {(ov?.group_releases ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>#{r.id}</td>
                    <td className="mono">{r.group_key}<div className="muted">{r.group_title}</div></td>
                    <td><RegBadge status={r.status} /></td>
                    <td className="muted">{r.reason}{r.revoke_note ? <><br />撤回：{r.revoke_note}</> : null}</td>
                    <td>第{r.created_day}日</td>
                  </tr>
                ))}
                {(ov?.group_releases.length ?? 0) === 0 && <tr><td colSpan={5} className="muted">暂无学院联修解除记录</td></tr>}
              </tbody>
            </table>
          </div>

          <div className="card">
            <h2>真实退选记录（WithdrawalRecord）</h2>
            <table>
              <thead><tr><th>#</th><th>课程/教学班</th><th>退选方式</th><th>原因</th><th>日</th></tr></thead>
              <tbody>
                {(ov?.withdrawals ?? []).map((w) => (
                  <tr key={w.id}>
                    <td>#{w.id}</td>
                    <td className="mono">{w.course_code} / 登记#{w.enrollment_id}</td>
                    <td>
                      <span className={`chip ${w.kind === 'cascade_withdraw' ? 'bad' : w.kind === 'replacement' ? 'blue' : 'ind'}`}>
                        {w.kind === 'student_withdraw' ? '本人退选'
                          : w.kind === 'cascade_withdraw' ? '联修连带同退'
                          : w.kind === 'replacement' ? '换班补位'
                          : w.kind === 'college_release' ? '学院确认解除后单退' : w.kind}
                      </span>
                    </td>
                    <td className="muted">{w.reason}</td>
                    <td>第{w.day}日</td>
                  </tr>
                ))}
                {(ov?.withdrawals.length ?? 0) === 0 && <tr><td colSpan={5} className="muted">暂无退选记录</td></tr>}
              </tbody>
            </table>
          </div>
        </>
      )}

      {/* ---------------------------------------------------------- withdraw modal-ish panel */}
      {withdrawTarget && (
        <div className="card" style={{ borderColor: '#f3c2bd', background: '#fff7f6' }}>
          <h2>办理退选：{withdrawTarget.section_no}（{withdrawTarget.course_code}）</h2>
          <p className="page-desc" style={{ marginBottom: 8 }}>
            该课属于闭合组 <span className="batch-no">{withdrawTarget.group_key}</span>。
            联修完整性要求：不能先删 B 而留下无资格的 A。请选择合法处理方式。
          </p>
          {activeRelease ? (
            <div className="callout info">学院已就该组出具解除确认（#{activeRelease.id}）：可单退本教学班。</div>
          ) : (
            <div className="callout warn">
              默认<strong>整组同时退</strong>，将连带退掉同组在册成员：
              <span className="pill-row" style={{ marginTop: 6 }}>
                {withdrawSiblings.map((e) => <span key={e.id} className="chip bad">{e.section_no}（{e.course_code}）</span>)}
              </span>
              {replaceOptions.length > 0 && <>
                <div style={{ marginTop: 10 }}>或选择<strong>补合法联修</strong>：把本课换到同课程的其他合法教学班（其余成员保留）：</div>
                <select style={{ maxWidth: 360, marginTop: 6 }} value={replaceSection} onChange={(e) => setReplaceSection(e.target.value === '' ? '' : Number(e.target.value))}>
                  <option value="">不补位 —— 整组同退</option>
                  {replaceOptions.map((s) => <option key={s.id} value={s.id}>{s.section_no} · {s.slot_text} · 余 {s.remaining} 座</option>)}
                </select>
              </>}
            </div>
          )}
          <div className="flex" style={{ marginTop: 12 }}>
            <button className="btn danger" onClick={doWithdraw} disabled={busy}>
              {replaceSection !== '' ? '确认换班补位并退旧班' : activeRelease ? '确认单退（学院解除覆盖）' : '确认整组同退'}
            </button>
            <button className="btn secondary" onClick={() => { setWithdrawTarget(null); setReplaceSection('') }}>取消</button>
          </div>
        </div>
      )}
    </div>
  )
}
