CREATE TABLE personal_notices (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 project_id uuid NOT NULL REFERENCES projects(id),
 recipient uuid NOT NULL REFERENCES accounts(id),
 resource_kind text NOT NULL CHECK(resource_kind IN ('inspection','expert_review','followup')),
 resource_id uuid NOT NULL, event_kind text NOT NULL, event_key text NOT NULL,
 occurred_at timestamptz NOT NULL, read_at timestamptz,
 UNIQUE(project_id,recipient,resource_kind,resource_id,event_kind,event_key)
);
CREATE INDEX personal_notice_recipient ON personal_notices(project_id,recipient,occurred_at DESC,id DESC);

CREATE VIEW personal_notice_sources AS
 SELECT v.project_id, v.assignee_account_id AS recipient, 'inspection'::text AS resource_kind,
 v.execution_id AS resource_id, CASE WHEN v.state='needs_supplement' THEN 'supplement' ELSE 'assigned' END AS event_kind,
 v.version::text AS event_key,v.changed_at AS occurred_at
 FROM inspection_execution_versions v WHERE v.state IN ('draft','needs_supplement')
 UNION ALL
 SELECT v.project_id,v.expert_account_id,'expert_review',v.review_id,
 CASE WHEN v.state='assigned' THEN 'assigned' ELSE 'decision' END,v.version::text,v.created_at
 FROM expert_review_versions v WHERE v.state IN ('assigned','confirmed','corrected','false_positive','needs_evidence')
 UNION ALL
 SELECT r.project_id,iv.assignee_account_id,'inspection',r.execution_id,'decision',
 r.id::text || '/' || v.version::text,v.created_at
 FROM expert_review_versions v JOIN expert_reviews r ON (r.project_id,r.id)=(v.project_id,v.review_id)
 JOIN inspection_execution_versions iv ON (iv.project_id,iv.execution_id,iv.version)=(r.project_id,r.execution_id,v.submitted_version)
 WHERE v.state IN ('confirmed','corrected','false_positive')
 UNION ALL
 SELECT v.project_id,v.assignee_account_id,'followup',v.followup_id,
 CASE WHEN v.operation='return' THEN 'supplement' WHEN v.operation='accept' THEN 'decision' ELSE 'assigned' END,
 v.version::text,v.created_at FROM followup_task_versions v
 WHERE v.operation IN ('create','reopen','reassign','return','accept')
 UNION ALL
 SELECT v.project_id,v.expert_account_id,'followup',v.followup_id,'assigned',v.version::text,v.created_at
 FROM followup_task_versions v WHERE v.operation='route' AND v.expert_account_id IS NOT NULL
 UNION ALL
 SELECT v.project_id,v.assignee_account_id,'followup',t.id,'overdue',
 extract(epoch FROM v.due_at)::text,v.due_at FROM followup_tasks t JOIN followup_task_versions v
 ON (v.project_id,v.followup_id,v.version)=(t.project_id,t.id,t.current_version)
 WHERE v.due_at<statement_timestamp() AND v.state NOT IN ('closed','cancelled')
 UNION ALL
 SELECT e.project_id,v.assignee_account_id,'inspection',e.id,'overdue',
 extract(epoch FROM p.due_at)::text,p.due_at FROM inspection_executions e JOIN inspection_execution_versions v
 ON (v.project_id,v.execution_id,v.version)=(e.project_id,e.id,e.current_version)
 JOIN inspection_plan_versions p ON (p.project_id,p.plan_id,p.version)=(e.project_id,e.plan_id,e.plan_version)
 WHERE p.due_at<statement_timestamp() AND v.state IN ('draft','needs_supplement');

CREATE VIEW personal_work_items AS
 SELECT e.project_id,v.assignee_account_id AS recipient,'inspection'::text AS resource_kind,e.id AS resource_id,
 v.state,p.name AS title,p.due_at FROM inspection_executions e JOIN inspection_execution_versions v
 ON (v.project_id,v.execution_id,v.version)=(e.project_id,e.id,e.current_version)
 JOIN inspection_plan_versions p ON (p.project_id,p.plan_id,p.version)=(e.project_id,e.plan_id,e.plan_version)
 WHERE v.state IN ('draft','needs_supplement')
 UNION ALL
 SELECT r.project_id,v.expert_account_id,'expert_review',r.id,v.state,
 CASE WHEN r.kind='inspection' THEN '巡检专家复核' ELSE '病害关联复核' END,NULL::timestamptz
 FROM expert_reviews r JOIN expert_review_versions v ON (v.project_id,v.review_id,v.version)=(r.project_id,r.id,r.current_version)
 WHERE v.state IN ('assigned','in_review')
 UNION ALL
 SELECT t.project_id,CASE WHEN v.state='awaiting_acceptance' THEN v.expert_account_id ELSE v.assignee_account_id END,
 'followup',t.id,v.state,t.instructions,v.due_at FROM followup_tasks t JOIN followup_task_versions v
 ON (v.project_id,v.followup_id,v.version)=(t.project_id,t.id,t.current_version)
 WHERE v.state NOT IN ('closed','cancelled');
