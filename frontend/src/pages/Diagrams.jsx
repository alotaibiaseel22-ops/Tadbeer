import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { useProject } from '../hooks/useProject.js'
import { DIAGRAM_LABEL, latestDiagrams, stageApproved, stageAwaiting } from '../utils/artifacts.js'
import { formatDate } from '../utils/runStatus.js'
import MermaidDiagram from '../components/MermaidDiagram.jsx'
import DiagramViewer from '../components/DiagramViewer.jsx'
import ProjectGate from '../components/ProjectGate.jsx'
import ProjectSwitcher from '../components/ProjectSwitcher.jsx'
import RequestChangesButton from '../components/RequestChanges.jsx'
import ApproveButton from '../components/ApproveButton.jsx'
import { Badge, Card, EmptyState, PageHeader } from '../components/ui.jsx'
import {
  CheckCircleIcon,
  ClockIcon,
  DatabaseIcon,
  GitBranchIcon,
  LayersIcon,
  SequenceIcon,
  UsersFlowIcon,
} from '../components/icons.jsx'

// System Diagrams page: the Mermaid diagrams from the DESIGN stage, as cards
// with a live preview. Diagrams are approved here on the dashboard, not in
// Slack, because they need to be seen full size to be reviewed.

// Icon per diagram kind (the DiagramKind values from the backend).
const KIND_ICON = {
  USE_CASE: UsersFlowIcon,
  ARCHITECTURE: LayersIcon,
  ERD: DatabaseIcon,
  SEQUENCE: SequenceIcon,
}

// One clickable diagram card; clicking opens the full-size DiagramViewer.
function DiagramCard({ diagram, approved, awaiting, onOpen }) {
  const kind = diagram.data?.kind
  const Icon = KIND_ICON[kind] || GitBranchIcon
  return (
    <button
      onClick={onOpen}
      className="group flex flex-col rounded-xl border border-slate-200 bg-white p-5 text-left shadow-sm transition hover:border-teal-300 hover:shadow-md"
    >
      <div className="flex w-full items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-teal-50 text-teal-600">
            <Icon className="h-5 w-5" />
          </span>
          <div className="min-w-0">
            <p className="font-semibold text-slate-900">{diagram.data?.title || diagram.name}</p>
            <p className="text-sm text-slate-500">
              {DIAGRAM_LABEL[kind] || 'Diagram'} · Generated {formatDate(diagram.created_at)}
            </p>
          </div>
        </div>
        {approved ? (
          <Badge className="bg-green-50 text-green-700" icon={CheckCircleIcon}>
            Approved
          </Badge>
        ) : (
          <Badge className="bg-amber-50 text-amber-700" icon={ClockIcon}>
            {awaiting ? 'Awaiting your approval' : 'Generated'}
          </Badge>
        )}
      </div>

      {/* A clipped live render; the full diagram opens on click. */}
      <div className="pointer-events-none relative mt-4 h-56 w-full overflow-hidden rounded-lg border border-slate-100 bg-slate-50 p-3">
        <MermaidDiagram source={diagram.text} />
        <div className="absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-slate-50" />
      </div>

      {diagram.data?.explanation && (
        <p className="mt-4 line-clamp-2 text-sm text-slate-600">{diagram.data.explanation}</p>
      )}
      <p className="mt-3 text-sm font-medium text-teal-600 group-hover:text-teal-500">
        Open full diagram →
      </p>
    </button>
  )
}

export default function Diagrams() {
  const { id } = useParams()
  const project = useProject(id)
  const [open, setOpen] = useState(null) // id of the diagram shown full size, or null

  return (
    <ProjectGate {...project} run={project.data} title="System Diagrams">
      {(run) => {
        // Only the newest version of each diagram (a revision adds versions).
        const diagrams = latestDiagrams(run)
        const approved = stageApproved(run, 'DESIGN')
        const awaiting = stageAwaiting(run, 'DESIGN')
        const designStage = run.stages.find((s) => s.kind === 'DESIGN')
        // Overview and technology choices describe the whole design, so the
        // backend copies them onto every diagram; read them from the first.
        const { overview, technology_choices: technology } = diagrams[0]?.data || {}
        const current = diagrams.find((d) => d.id === open)

        return (
          <div>
            <PageHeader
              title="System Diagrams"
              subtitle={`AI-generated system design for ${run.title}`}
            >
              <ProjectSwitcher currentId={run.id} section="diagrams" />
              <RequestChangesButton run={run} stage="DESIGN" onRequested={project.refresh} />
              <ApproveButton run={run} stage="DESIGN" onApproved={project.refresh} />
            </PageHeader>

            {diagrams.length === 0 ? (
              <EmptyState icon={GitBranchIcon} title="No diagrams yet">
                {designStage?.status === 'RUNNING'
                  ? 'The Design Agent is drawing the system diagrams…'
                  : designStage?.status === 'FAILED'
                    ? `The design stage failed: ${designStage.error}`
                    : 'Diagrams are generated after the work breakdown is approved.'}
              </EmptyState>
            ) : (
              <>
                <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                  {diagrams.map((diagram) => (
                    <DiagramCard
                      key={diagram.id}
                      diagram={diagram}
                      approved={approved}
                      awaiting={awaiting}
                      onOpen={() => setOpen(diagram.id)}
                    />
                  ))}
                </div>

                {(overview || technology?.length > 0) && (
                  <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-3">
                    <Card title="Design Overview" className="lg:col-span-2">
                      <p className="whitespace-pre-line text-sm leading-relaxed text-slate-700">
                        {overview}
                      </p>
                    </Card>
                    <Card title="Technology Choices">
                      <ul className="space-y-2 text-sm text-slate-700">
                        {(technology || []).map((item) => (
                          <li key={item} className="flex gap-2">
                            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-teal-500" />
                            {item}
                          </li>
                        ))}
                      </ul>
                    </Card>
                  </div>
                )}
              </>
            )}

            {current && (
              <DiagramViewer
                diagram={current}
                label={DIAGRAM_LABEL[current.data?.kind] || 'Diagram'}
                onClose={() => setOpen(null)}
              />
            )}
          </div>
        )
      }}
    </ProjectGate>
  )
}
