import type { ReactNode } from 'react'
import type { TreeNodeResult } from './types'

export function Badge({ kind, children }: { kind: 'green' | 'amber' | 'red' | 'blue' | 'gray'; children: ReactNode }) {
  return <span className={`badge ${kind}`}>{children}</span>
}

export function statusBadge(status: string) {
  const map: Record<string, 'green' | 'amber' | 'red' | 'blue' | 'gray'> = {
    passed: 'green',
    failed: 'red',
    in_progress: 'amber',
    unknown: 'gray',
    proposed: 'gray',
    conditionally_approved: 'blue',
    rejected: 'red',
    superseded: 'gray',
    formalized: 'green',
    active: 'blue',
    withdrawn: 'gray',
    approved: 'green',
    revoked: 'red',
    draft: 'amber',
    confirmed: 'green',
    issued_basis_void: 'red',
    open: 'red',
    resolved: 'green',
    answered: 'green',
  }
  const label: Record<string, string> = {
    passed: '通过',
    failed: '未通过',
    in_progress: '在修',
    unknown: '未知',
    proposed: '建议·待审',
    conditionally_approved: '有条件认可',
    rejected: '已驳回',
    superseded: '已替代',
    formalized: '正式用途',
    active: '有效',
    withdrawn: '已撤回',
    approved: '已批准',
    revoked: '已撤回',
    draft: '草案（未确认）',
    confirmed: '已正式确认',
    issued_basis_void: '依据失效·待更正',
    open: '待处理',
    resolved: '已处理',
    answered: '已答复',
  }
  return <Badge kind={map[status] ?? 'gray'}>{label[status] ?? status}</Badge>
}

export function stageBadge(stage: string) {
  if (stage.includes('正式')) return <Badge kind="green">{stage}</Badge>
  if (stage.includes('有条件')) return <Badge kind="blue">{stage}</Badge>
  if (stage.includes('驳回')) return <Badge kind="red">{stage}</Badge>
  return <Badge kind="gray">{stage}</Badge>
}

export function halfCreditText(half: number) {
  return `${half} 半学分（${half / 2} 学分）`
}

interface TreeViewProps {
  nodes: TreeNodeResult[]
}

export function TreeView({ nodes }: TreeViewProps) {
  return (
    <div className="tree">
      {nodes.map((n) => (
        <TreeNode key={n.code} node={n} />
      ))}
    </div>
  )
}

function TreeNode({ node }: { node: TreeNodeResult }) {
  return (
    <ul>
      <li>
        <div className="node-line">
          {node.satisfied ? <Badge kind="green">满足</Badge> : <Badge kind="red">未满足</Badge>}
          <strong>{node.title}</strong>
          <span className="muted mono">{node.code}</span>
          <span className="muted">
            {node.node_type === 'credits' &&
              ` ${node.half_credits / 2} / ${(node.min_half_credits ?? 0) / 2} 学分`}
            {node.node_type === 'leaf' && node.courses.length > 0 && ` 分配：${node.courses.join('、')}`}
            {node.exempted && '（免修不增学分）'}
          </span>
        </div>
        <div className="muted" style={{ paddingLeft: 4 }}>{node.reason}</div>
        {node.children.length > 0 && <TreeView nodes={node.children} />}
      </li>
    </ul>
  )
}

export function ErrorCallout({ message }: { message: string | null }) {
  if (!message) return null
  return <div className="callout error">⚠ {message}</div>
}

export function InfoCallout({ children }: { children: ReactNode }) {
  return <div className="callout info">ℹ {children}</div>
}
