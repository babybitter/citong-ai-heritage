export const roleNames = {
  inspector: '巡检员',
  expert: '文保专家',
  manager: '项目经理',
  system: '自动检查',
}
export const stepNames = {
  work: '人工操作',
  check: '自动条件',
  expert_review: '专家签认',
  end: '结束',
}
export const outcomes = {
  finished: '本轮完成',
  returned: '退回补充',
  blocked: '受阻',
  escalated: '升级处理',
}
export const facts = {
  access: '点位可达性',
  evidence: '证据',
  decision: '专家决定',
  trend: '趋势',
  feedback: '复查反馈',
}
export const values: Record<string, string> = {
  available: '可达',
  unreachable: '不可达',
  complete: '完整',
  missing: '缺少',
  confirmed: '确认',
  supplement: '补证',
  escalate: '升级',
  persistent: '持续',
  uncertain: '不确定',
  stable: '稳定',
  received: '已收到',
}
export const evidenceNames: Record<string, string> = {
  task: '巡检任务',
  observation: '观察记录',
  image_snapshot: '影像快照',
  limitation: '观察限制',
  supplement_request: '补证要求',
  review_decision: '专家决定',
  followup_feedback: '复查反馈',
  escalation: '升级记录',
}
