import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { useRef, useState, type ChangeEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { getCapabilities } from '../../api/capabilities'
import { ApiError } from '../../api/client'
import { Button } from '../../components/ui/Button'
import { useAuth } from '../auth/auth-context'
import { DatasetPreparationPanel } from './DatasetPreparationPanel'
import { acceptValue, formatList, hashImages, mergeSelections, scanImageFiles, supportedFormats, type LocalImage } from './ingest'
import {
  createClass,
  createProjectWithDataset,
  cancelUpload,
  deleteProject,
  getAnnotationPolicy,
  getProject,
  getUploadProgress,
  listClasses,
  listMembers,
  removeClass,
  updateClass,
  updateProject,
} from './project-api'
import { clearSetup, loadSetup, saveSetup, stageIndex } from './setup-recovery'
import type { ProjectClass, ProjectDraft } from './types'

export function DraftProjectSetupPage() {
  const { projectId = '' } = useParams()
  const { token } = useAuth()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const fileInput = useRef<HTMLInputElement>(null)
  const filesInput = useRef<HTMLInputElement>(null)
  const [images, setImages] = useState<LocalImage[]>([])
  const [message, setMessage] = useState<string | null>(null)
  const project = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId, token!), enabled: Boolean(token && projectId) })
  const classes = useQuery({ queryKey: ['project-classes', projectId], queryFn: () => listClasses(projectId, token!), enabled: Boolean(token && projectId) })
  const members = useQuery({ queryKey: ['project-members', projectId], queryFn: () => listMembers(projectId, token!), enabled: Boolean(token && projectId) })
  const policy = useQuery({ queryKey: ['project-policy', projectId], queryFn: () => getAnnotationPolicy(projectId, token!), enabled: Boolean(token && projectId) })
  const capabilities = useQuery({ queryKey: ['capabilities'], queryFn: getCapabilities, staleTime: Infinity })
  const formats = supportedFormats(capabilities.data?.supported_image_media_types)

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['project', projectId] })
    queryClient.invalidateQueries({ queryKey: ['project-classes', projectId] })
    queryClient.invalidateQueries({ queryKey: ['dataset-layout', projectId] })
  }
  const editProject = useMutation({ mutationFn: (form: HTMLFormElement) => updateProject(projectId, { name: new FormData(form).get('name') as string, description: (new FormData(form).get('description') as string) || null, version: project.data!.version }, token!), onSuccess: refresh })
  const saveClass = useMutation({ mutationFn: (entry: ProjectClass) => updateClass(projectId, entry.id, { name: entry.name, color: entry.color, display_order: entry.display_order, version: entry.version }, token!), onSuccess: refresh })
  const addClass = useMutation({ mutationFn: () => createClass(projectId, { name: 'New class', color: '#6558D3', display_order: classes.data?.items.length ?? 0 }, token!), onSuccess: refresh })
  const deleteClass = useMutation({ mutationFn: (id: string) => removeClass(projectId, id, token!), onSuccess: refresh })
  const resume = useMutation({
    mutationFn: () => createProjectWithDataset(buildDraft(), images, token!, (progress, text) => setMessage(`${progress}% — ${text}`), projectId),
    onSuccess: () => { setMessage(null); setImages([]); refresh() },
  })
  const setup = loadSetup()
  const recovering = setup?.projectId === projectId && stageIndex(setup.stage) < stageIndex('prepared')
  const activeUploadId = recovering ? setup.uploadId : undefined
  const uploadProgress = useQuery({
    queryKey: ['upload-progress', activeUploadId],
    queryFn: () => getUploadProgress(activeUploadId!, token!),
    enabled: Boolean(activeUploadId && token),
  })
  const canResumeWithoutFiles = uploadProgress.data?.status === 'processing' || uploadProgress.data?.status === 'completed'
  const cancel = useMutation({
    mutationFn: () => cancelUpload(activeUploadId!, token!),
    onSuccess: () => { saveSetup({ projectId, stage: 'policy' }); setMessage('The upload was cancelled and its temporary files were permanently purged.') },
  })
  const discard = useMutation({
    mutationFn: () => deleteProject(projectId, token!),
    onSuccess: () => {
      if (loadSetup()?.projectId === projectId) clearSetup()
      queryClient.removeQueries({ queryKey: ['projects'] })
      navigate('/projects', { replace: true })
    },
  })

  function buildDraft(): ProjectDraft {
    const current = project.data!
    const policyMembers = new Map((members.data?.items ?? []).map((member) => [member.user_id, member.username]))
    return {
      name: current.name, description: current.description ?? '', taskType: current.task_type,
      classes: (classes.data?.items ?? []).map(({ id, name, color }) => ({ id, name, color })),
      acquisitionStrategy: current.acquisition_strategy,
      datasetLayout: current.dataset_layout,
      initialTrainingSize: current.initial_training_size,
      testSetSize: current.test_set_percentage ?? current.test_set_size ?? 1,
      testSetUnit: current.test_set_percentage !== null ? 'percentage' : 'count',
      validationSetSize: current.validation_set_percentage ?? current.validation_set_size ?? 1,
      validationSetUnit: current.validation_set_percentage !== null ? 'percentage' : 'count',
      iterationBatchSize: current.iteration_batch_size ?? 1,
      maxAcquisitionIterations: current.max_acquisition_iterations ?? 1,
      learning: null,
      collaborators: (members.data?.items ?? []).filter((member) => member.role !== 'owner').map((member) => member.username),
      annotationPolicy: policy.data?.mode === 'consensus' ? { mode: 'consensus', annotatorUsernames: policy.data.annotator_ids.map((id) => policyMembers.get(id)).filter((name): name is string => Boolean(name)), requiredAnnotations: policy.data.required_consensus_annotations ?? 2, requiredReviewers: policy.data.required_consensus_reviewers ?? 1, resolver: policy.data.resolver ?? '', configuration: { parameters: policy.data.parameters ?? {}, review_thresholds: policy.data.review_thresholds ?? {} }, requireIndependentAdjudicator: policy.data.require_independent_adjudicator ?? false } : { mode: 'single' },
    }
  }
  async function selectFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = [...(event.currentTarget.files ?? [])]
    event.currentTarget.value = ''
    if (!files.length) return
    setMessage('Checking selected images…')
    try {
      const merged = mergeSelections(images, await hashImages(scanImageFiles(files, formats).images, () => {}))
      setImages(merged.images)
      setMessage(merged.rejected.length ? `${merged.rejected.length} already-selected path(s) were skipped.` : null)
    } catch { setMessage('The selected images could not be read. Choose them again.') }
  }
  function changeClass(entry: ProjectClass, patch: Partial<ProjectClass>) { saveClass.mutate({ ...entry, ...patch }) }

  if (project.isLoading || classes.isLoading || members.isLoading || policy.isLoading) return <main className="page-container"><div className="panel status-panel">Loading draft setup…</div></main>
  if (project.isError || classes.isError || members.isError || policy.isError) return <main className="page-container"><div className="panel error-panel" role="alert">This draft could not be loaded.</div></main>
  if (project.data?.status !== 'draft' && project.data?.status !== 'ingesting') return <main className="page-container"><div className="panel status-panel">This project no longer needs setup. <Link to="/projects">Return to projects</Link>.</div></main>

  return <main className="wizard-page"><div className="wizard-heading"><Link className="back-link" to="/projects">Projects</Link><p className="eyebrow">Draft project</p><h1>Resume setup</h1><p className="muted">These fields come from the saved project. Changes are saved before uploading.</p><Button variant="ghost" className="wizard-cancel" disabled={discard.isPending} onClick={() => { if (window.confirm('Cancel this project? The draft and everything already uploaded will be permanently deleted.')) discard.mutate() }}>{discard.isPending ? 'Cancelling…' : 'Cancel project creation'}</Button></div>
    <section className="wizard-card"><div className="wizard-section">
      <form className="field-grid" onSubmit={(event) => { event.preventDefault(); editProject.mutate(event.currentTarget) }}><label className="field">Project name<input name="name" key={project.data!.version} defaultValue={project.data!.name} /></label><label className="field">Description<input name="description" key={project.data!.updated_at} defaultValue={project.data!.description ?? ''} /></label><Button disabled={editProject.isPending}>{editProject.isPending ? 'Saving…' : 'Save project details'}</Button></form>
      <div><h2>Classes</h2><div className="class-list">{classes.data!.items.map((entry) => <div className="class-row" key={entry.id}><span className="class-index">{entry.display_order + 1}</span><label className="color-control" aria-label={`Color for ${entry.name}`}><input type="color" defaultValue={entry.color} onChange={(event) => changeClass(entry, { color: event.target.value.toUpperCase() })} /></label><input aria-label={`Name for ${entry.name}`} defaultValue={entry.name} onBlur={(event) => { const name = event.target.value.trim(); if (name && name !== entry.name) changeClass(entry, { name }) }} /><Button variant="ghost" aria-label={`Remove ${entry.name}`} title={`Remove ${entry.name}`} onClick={() => deleteClass.mutate(entry.id)} disabled={classes.data!.items.length <= 1}><Trash2 size={18} aria-hidden="true" /></Button></div>)}</div><div className="class-actions"><Button variant="secondary" onClick={() => addClass.mutate()} disabled={addClass.isPending}>Add class</Button></div></div>
      <div><h2>Team and strategy</h2><p className="muted">Manage members and the annotation policy before resuming the dataset upload.</p><Link className="button button--secondary" to={`/projects/${projectId}/settings`}>Open project settings</Link></div>
      <div><h2>Dataset</h2><input ref={(node) => { fileInput.current = node; node?.setAttribute('webkitdirectory', '') }} className="sr-only" type="file" multiple accept={acceptValue(formats)} onChange={selectFiles} aria-label="Image folder" /><input ref={filesInput} className="sr-only" type="file" multiple accept={acceptValue(formats)} onChange={selectFiles} aria-label="Image files" /><p className="muted">{formatList(formats)} images; nested folders included.</p><Button variant="secondary" onClick={() => fileInput.current?.click()}>{images.length ? 'Add another folder' : 'Choose image folder'}</Button><Button variant="secondary" onClick={() => filesInput.current?.click()}>{images.length ? 'Add more files' : 'Choose image files'}</Button>{images.length > 0 && <Button variant="ghost" onClick={() => setImages([])}>Clear selection</Button>}{activeUploadId && <Button variant="ghost" disabled={cancel.isPending} onClick={() => { if (window.confirm('Cancel this upload? Its temporary files will be permanently purged.')) cancel.mutate() }}>{cancel.isPending ? 'Cancelling…' : 'Cancel interrupted upload'}</Button>}{images.length > 0 && <p className="notice">{images.length} images ready. Upload resumes from the server-confirmed byte offset.</p>}</div>
      {(resume.isError || editProject.isError || saveClass.isError || deleteClass.isError || cancel.isError || discard.isError) && <p className="form-error" role="alert">{errorText(resume.error ?? editProject.error ?? saveClass.error ?? deleteClass.error ?? cancel.error ?? discard.error)}</p>}
      {message && !resume.isError && <p className="notice" role="status">{message}</p>}
      {project.data!.dataset_prepared_at && <p className="notice">The dataset is prepared. Adding or removing classes, reordering them, or uploading new images resets the preparation and discards imported labels.</p>}
      {(images.length > 0 || canResumeWithoutFiles) && <Button onClick={() => {
        if (!recovering) saveSetup({ projectId, stage: 'policy' })
        resume.mutate()
      }} disabled={resume.isPending}>{resume.isPending ? 'Resuming…' : 'Resume upload and prepare'}</Button>}
    </div></section>
    <section className="wizard-card"><DatasetPreparationPanel project={project.data!} onActivated={() => navigate('/projects', { replace: true })} /></section>
  </main>
}

function errorText(error: unknown) {
  if (error instanceof ApiError && error.code === 'upload_processing') return error.message
  if (error instanceof ApiError && error.status === 409) return 'The draft changed elsewhere. Refresh, review the saved values, and try again.'
  return error instanceof Error ? error.message : 'The draft could not be updated.'
}
