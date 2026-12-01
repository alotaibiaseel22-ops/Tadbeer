import { latestArtifact } from './runStatus.js'

export const DIAGRAM_ORDER = ['USE_CASE', 'ARCHITECTURE', 'ERD', 'SEQUENCE']

export const DIAGRAM_LABEL = {
  USE_CASE: 'Use Case',
  ARCHITECTURE: 'Architecture',
  ERD: 'Entity Relationship',
  SEQUENCE: 'Sequence',
}

// The newest version of each diagram kind; a re-run of DESIGN adds versions.
export function latestDiagrams(run) {
  const byKind = {}
  for (const artifact of run.artifacts) {
    if (artifact.kind !== 'DIAGRAM' || !artifact.text) continue
    const kind = artifact.data?.kind || artifact.name
    if (!byKind[kind] || artifact.created_at > byKind[kind].created_at) byKind[kind] = artifact
  }
  return Object.values(byKind).sort(
    (a, b) => DIAGRAM_ORDER.indexOf(a.data?.kind) - DIAGRAM_ORDER.indexOf(b.data?.kind),
  )
}

export function requirementsOf(run) {
  return latestArtifact(run, 'REQUIREMENTS')?.data || null
}

export function planOf(run) {
  return latestArtifact(run, 'PLAN')?.data || null
}

// Every output waits for approval, and a gated stage only becomes COMPLETE
// when someone approves it. Reading the stage rather than the approval history
// means a revised output is pending again until it is re-approved.

// The project plan is approved in Slack; the work breakdown, diagrams and
// prototype on the dashboard. The requirements are not gated.
export const SLACK_APPROVED = new Set(['PLAN'])

export function approvalPlace(kind) {
  return SLACK_APPROVED.has(kind) ? 'in Slack' : 'on the dashboard'
}

export function stageApproved(run, kind) {
  return run.stages.some((stage) => stage.kind === kind && stage.status === 'COMPLETE')
}

export function stageAwaiting(run, kind) {
  return run.stages.some((stage) => stage.kind === kind && stage.status === 'AWAITING_APPROVAL')
}

export function planApproved(run) {
  return stageApproved(run, 'PLAN')
}

// The requirements are not approved on their own: they go straight into the
// project plan, so they count as approved once that plan is approved in Slack.
export function requirementsApproved(run) {
  return stageApproved(run, 'INGEST') && stageApproved(run, 'PLAN')
}
