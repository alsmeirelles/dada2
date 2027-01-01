import { apiRequest } from '../../api/client'
import { config } from '../../config/env'
import { prepareDataset } from './dataset-api'
import { sha256Hex, type LocalImage } from './ingest'
import { learningBody } from './learning-settings'
import {
  confirmProjectCreated,
  loadSetup,
  pendingProjectCreateKey,
  saveSetup,
  setupKey,
  stageIndex,
  type SetupStage,
} from './setup-recovery'
import type {
  AcquisitionStrategy,
  AnnotationPolicy,
  Page,
  Project,
  ProjectClass,
  ProjectClassInput,
  ProjectDraft,
  SplitSizeUnit,
} from './types'

type UploadDisposition = 'upload_required' | 'already_present' | 'rejected'
type UploadItem = {
  client_file_id: string
  relative_path: string
  sha256: string
  disposition: UploadDisposition
  reason: string | null
  received_bytes: number
  size_bytes: number
}
type UploadSession = {
  id: string
  status: 'pending' | 'uploading' | 'processing' | 'completed' | 'failed'
  items: UploadItem[]
  expires_at: string
  error: { message?: string } | null
}

type UploadProgress = Pick<UploadSession, 'status' | 'error'> & {
  verified_files: number | null
  total_files: number | null
}

export function getUploadProgress(uploadId: string, token: string) {
  return apiRequest<UploadProgress>(`/api/v1/uploads/${uploadId}/progress`, { token })
}

type UploadChunk = Pick<UploadItem, 'client_file_id' | 'received_bytes' | 'size_bytes'>

export type ProjectMember = {
  user_id: string
  username: string
  display_name: string
  role: string
}

export type EligibleAnnotator = {
  id: string
  username: string
  display_name: string
}

export async function listProjects(token: string): Promise<Page<Project>> {
  return apiRequest('/api/v1/projects', { token })
}

export async function listEligibleAnnotators(token: string): Promise<EligibleAnnotator[]> {
  const users: EligibleAnnotator[] = []
  let cursor: string | null = null
  do {
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''
    const page: Page<EligibleAnnotator> = await apiRequest(
      `/api/v1/users/eligible-annotators${query}`,
      { token },
    )
    users.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  return users
}

export function getProject(projectId: string, token: string) {
  return apiRequest<Project>(`/api/v1/projects/${projectId}`, { token })
}

export type ProjectUpdate = {
  name?: string
  description?: string | null
  acquisition_strategy?: AcquisitionStrategy
  max_acquisition_iterations?: number
  learning_solution?: string | null
  learning_configuration?: Record<string, unknown> | null
  evaluation_metric?: string | null
  evaluation_interval?: number | null
  metric_target?: number | null
  version: number
}

export function updateProject(projectId: string, body: ProjectUpdate, token: string) {
  return apiRequest<Project>(`/api/v1/projects/${projectId}`, { method: 'PATCH', token, headers: idempotencyHeaders(), body })
}

export function listMembers(projectId: string, token: string) {
  return apiRequest<Page<ProjectMember>>(`/api/v1/projects/${projectId}/members`, {
    token,
  })
}

export function addMember(projectId: string, username: string, role: 'manager' | 'annotator' | 'viewer', token: string) {
  return apiRequest<ProjectMember>(`/api/v1/projects/${projectId}/members`, {
    method: 'POST', token, headers: idempotencyHeaders(), body: { username, role },
  })
}

export function changeMemberRole(projectId: string, userId: string, role: 'manager' | 'annotator' | 'viewer', token: string) {
  return apiRequest<ProjectMember>(`/api/v1/projects/${projectId}/members/${userId}`, {
    method: 'PATCH', token, headers: idempotencyHeaders(), body: { role },
  })
}

export function removeMember(projectId: string, userId: string, token: string) {
  return apiRequest<void>(`/api/v1/projects/${projectId}/members/${userId}`, {
    method: 'DELETE', token, headers: idempotencyHeaders(),
  })
}

export function listClasses(projectId: string, token: string) {
  return apiRequest<Page<ProjectClass>>(`/api/v1/projects/${projectId}/classes`, { token })
}

export function createClass(projectId: string, body: { name: string; color: string; display_order: number }, token: string) {
  return apiRequest<ProjectClass>(`/api/v1/projects/${projectId}/classes`, { method: 'POST', token, headers: idempotencyHeaders(), body })
}

export function updateClass(projectId: string, classId: string, body: { name: string; color: string; display_order: number; version: number }, token: string) {
  return apiRequest<ProjectClass>(`/api/v1/projects/${projectId}/classes/${classId}`, { method: 'PATCH', token, headers: idempotencyHeaders(), body })
}

export function removeClass(projectId: string, classId: string, token: string) {
  return apiRequest<void>(`/api/v1/projects/${projectId}/classes/${classId}`, { method: 'DELETE', token, headers: idempotencyHeaders() })
}

export function deleteProject(projectId: string, token: string) {
  return apiRequest<void>(`/api/v1/projects/${projectId}`, { method: 'DELETE', token, headers: idempotencyHeaders() })
}

export function cancelUpload(uploadId: string, token: string) {
  return apiRequest<void>(`/api/v1/uploads/${uploadId}`, { method: 'DELETE', token, headers: idempotencyHeaders() })
}

export function getAnnotationPolicy(projectId: string, token: string) {
  return apiRequest<AnnotationPolicy>(
    `/api/v1/projects/${projectId}/annotation-policy`,
    { token },
  )
}

export function saveAnnotationPolicy(
  projectId: string,
  body: Record<string, unknown>,
  token: string,
) {
  return apiRequest<AnnotationPolicy>(
    `/api/v1/projects/${projectId}/annotation-policy`,
    { method: 'PUT', token, headers: idempotencyHeaders(), body },
  )
}

export function resolveAnnotatorIds(
  members: ProjectMember[],
  usernames: string[],
): string[] {
  const byUsername = new Map(members.map((member) => [member.username, member.user_id]))
  return usernames.map((username) => {
    const userId = byUsername.get(username)
    if (!userId) throw new Error(`${username} is not a project member.`)
    return userId
  })
}

export function buildPolicyBody(
  draft: ProjectDraft,
  members: ProjectMember[],
  version: number,
): Record<string, unknown> {
  if (draft.annotationPolicy.mode === 'single') {
    return {
      mode: 'single',
      annotator_ids: [],
      required_consensus_annotations: null,
      required_consensus_reviewers: null,
      resolver: null,
      parameters: {},
      review_thresholds: {},
      require_independent_adjudicator: false,
      version,
    }
  }
  return {
    mode: 'consensus',
    annotator_ids: resolveAnnotatorIds(
      members,
      draft.annotationPolicy.annotatorUsernames,
    ),
    required_consensus_annotations: draft.annotationPolicy.requiredAnnotations,
    required_consensus_reviewers: draft.annotationPolicy.requiredReviewers,
    resolver: draft.annotationPolicy.resolver,
    parameters: draft.annotationPolicy.configuration.parameters,
    review_thresholds: draft.annotationPolicy.configuration.review_thresholds,
    require_independent_adjudicator: draft.annotationPolicy.requireIndependentAdjudicator,
    version,
  }
}

export function splitSizeBody(
  prefix: 'test' | 'validation',
  value: number,
  unit: SplitSizeUnit,
) {
  return unit === 'percentage'
    ? { [`${prefix}_set_size`]: null, [`${prefix}_set_percentage`]: value }
    : { [`${prefix}_set_size`]: value, [`${prefix}_set_percentage`]: null }
}

export function resolveDraftSplitSize(
  totalMedia: number,
  value: number,
  unit: SplitSizeUnit,
) {
  return unit === 'percentage' ? Math.ceil(totalMedia * value / 100) : value
}

/** The first training batch size the API will use for a split project. */
export function resolvedFirstTrainingSize(draft: ProjectDraft) {
  return draft.initialTrainingSize ?? draft.iterationBatchSize
}

/**
 * The smallest dataset that holds the validation, test, and first training
 * sets, or null when the held-out percentages leave no room for training.
 *
 * A held-out set sized as a percentage grows with the dataset, so the count
 * needed for the current selection is not a target the user can reach by
 * adding exactly that many images (I6-01).
 */
export function minimumDatasetSize(draft: ProjectDraft) {
  const heldOutPercentage = (draft.validationSetUnit === 'percentage' ? draft.validationSetSize : 0) +
    (draft.testSetUnit === 'percentage' ? draft.testSetSize : 0)
  if (heldOutPercentage >= 100) return null
  const needed = (total: number) => resolveDraftSplitSize(total, draft.validationSetSize, draft.validationSetUnit) +
    resolveDraftSplitSize(total, draft.testSetSize, draft.testSetUnit) +
    resolvedFirstTrainingSize(draft)
  let total = 1
  while (needed(total) > total) total = needed(total)
  return total
}

export function buildProjectCreateBody(draft: ProjectDraft) {
  const basics = {
    name: draft.name.trim(),
    description: draft.description.trim() || null,
    task_type: draft.taskType,
    acquisition_strategy: draft.acquisitionStrategy,
    dataset_layout: draft.datasetLayout,
  }
  if (draft.datasetLayout === 'single_batch') return basics
  return {
    ...basics,
    initial_training_size: draft.initialTrainingSize,
    ...splitSizeBody('test', draft.testSetSize, draft.testSetUnit),
    ...splitSizeBody(
      'validation',
      draft.validationSetSize,
      draft.validationSetUnit,
    ),
    iteration_batch_size: draft.iterationBatchSize,
    max_acquisition_iterations: draft.maxAcquisitionIterations,
    ...(draft.acquisitionStrategy === 'active_learning' && draft.learning ? learningBody(draft.learning) : {}),
  }
}

/**
 * Creates or resumes a draft up to a prepared dataset. Activation is a separate
 * step, taken after the owner reviews any label import.
 */
export async function createProjectWithDataset(
  draft: ProjectDraft,
  images: LocalImage[],
  token: string,
  onProgress: (progress: number, message: string) => void,
  resumeProjectId?: string,
): Promise<Project> {
  const recovered = loadSetup()
  // A blank wizard must never silently attach itself to another saved draft.
  const snapshot = resumeProjectId && recovered?.projectId === resumeProjectId ? recovered : null
  let project: Project
  let stage: SetupStage

  if (snapshot) {
    onProgress(2, 'Resuming project setup…')
    project = await apiRequest<Project>(`/api/v1/projects/${snapshot.projectId}`, {
      token,
    })
    stage = snapshot.stage
  } else {
    onProgress(2, 'Creating project…')
    project = await apiRequest<Project>('/api/v1/projects', {
      method: 'POST',
      token,
      headers: { 'Idempotency-Key': pendingProjectCreateKey() },
      body: buildProjectCreateBody(draft),
    })
    confirmProjectCreated()
    stage = 'created'
    saveSetup({ projectId: project.id, stage })
  }

  const pending = (target: SetupStage) => stageIndex(stage) < stageIndex(target)
  const complete = (target: SetupStage) => {
    stage = target
    const saved = loadSetup()
    saveSetup({ ...(saved?.projectId === project.id ? saved : {}), projectId: project.id, stage })
  }

  if (pending('classes')) {
    onProgress(8, 'Saving classes…')
    const existing = await apiRequest<Page<ProjectClassInput>>(
      `/api/v1/projects/${project.id}/classes`,
      { token },
    )
    const saved = new Set(existing.items.map((item) => item.name))
    for (const [index, item] of draft.classes.entries()) {
      const name = item.name.trim()
      if (saved.has(name)) continue
      await apiRequest(`/api/v1/projects/${project.id}/classes`, {
        method: 'POST', token,
        body: { name, color: item.color, display_order: index },
      })
    }
    complete('classes')
  }

  if (pending('members')) {
    onProgress(12, 'Adding collaborators…')
    const existing = await listMembers(project.id, token)
    const known = new Set(existing.items.map((member) => member.username))
    for (const username of draft.collaborators) {
      if (known.has(username)) continue
      await apiRequest<ProjectMember>(`/api/v1/projects/${project.id}/members`, {
        method: 'POST', token,
        body: { username, role: 'annotator' },
      })
    }
    complete('members')
  }

  if (pending('policy')) {
    onProgress(14, 'Saving annotation strategy…')
    const [current, members] = await Promise.all([
      getAnnotationPolicy(project.id, token),
      listMembers(project.id, token),
    ])
    await saveAnnotationPolicy(
      project.id,
      buildPolicyBody(draft, members.items, current.version),
      token,
    )
    complete('policy')
  }

  onProgress(15, 'Preparing upload…')
  let currentSnapshot = loadSetup()
  const upload = currentSnapshot?.uploadId
    ? await apiRequest<UploadSession>(`/api/v1/uploads/${currentSnapshot.uploadId}`, { token })
    : await apiRequest<UploadSession>(`/api/v1/projects/${project.id}/uploads`, {
      method: 'POST', token,
      headers: { 'Idempotency-Key': setupKey(currentSnapshot, 'upload') },
      body: {
        files: images.map((image) => ({
          client_file_id: image.clientFileId,
          relative_path: image.relativePath,
          file_name: image.file.name,
          media_type: image.mediaType,
          size_bytes: image.sizeBytes,
          sha256: image.sha256,
        })),
      },
    })
  currentSnapshot = loadSetup()
  saveSetup({ projectId: project.id, stage, uploadId: upload.id, keys: currentSnapshot?.keys })

  const required = upload.items.filter((item) =>
    item.disposition === 'upload_required' && item.received_bytes < item.size_bytes,
  )
  const rejected = upload.items.filter((item) => item.disposition === 'rejected')
  if (rejected.length) throw new Error(`${rejected.length} image(s) were rejected by the API.`)

  const selected = new Map(images.map((image) => [image.clientFileId, image]))
  const selectedByPath = new Map(images.map((image) => [image.relativePath, image]))
  for (const [fileIndex, item] of required.entries()) {
    const image = selected.get(item.client_file_id) ?? selectedByPath.get(item.relative_path)
    if (!image || image.sha256 !== item.sha256 || image.sizeBytes !== item.size_bytes) {
      throw new Error(`Select the original image again to resume uploading ${item.relative_path}.`)
    }
    await uploadFile(upload.id, item.client_file_id, image, item.received_bytes, token, (fraction) => {
      const overall = (fileIndex + fraction) / Math.max(required.length, 1)
      onProgress(15 + Math.round(overall * 78), `Uploading ${image.relativePath}…`)
    })
  }

  if (upload.status !== 'completed') {
    onProgress(94, 'Queuing image verification…')
    await apiRequest<UploadProgress>(`/api/v1/uploads/${upload.id}/complete`, {
      method: 'POST', token, body: {},
    })
    await waitForUploadProcessing(upload.id, token, onProgress)
  }
  complete('uploaded')

  onProgress(98, 'Preparing dataset…')
  if (!(await getProject(project.id, token)).dataset_prepared_at) {
    await prepareDataset(project.id, token)
  }
  complete('prepared')
  onProgress(100, 'Dataset prepared')
  return getProject(project.id, token)
}

async function waitForUploadProcessing(
  uploadId: string,
  token: string,
  onProgress: (progress: number, message: string) => void,
) {
  // A large folder can take longer than a browser session. The job finishes independently.
  while (true) {
    const upload = await getUploadProgress(uploadId, token)
    if (upload.status === 'completed') return
    if (upload.status === 'failed') {
      throw new Error(upload.error?.message ?? 'The API could not process the dataset.')
    }
    const verified = upload.verified_files ?? 0
    const total = upload.total_files ?? 0
    if (verified === total) {
      onProgress(97, 'Registering verified images…')
    } else {
      onProgress(
        94 + Math.floor(3 * verified / total),
        `Verified ${verified.toLocaleString()} of ${total.toLocaleString()} images…`,
      )
    }
    await delay(1_500)
  }
}

async function uploadFile(
  uploadId: string,
  clientFileId: string,
  image: LocalImage,
  acceptedBytes: number,
  token: string,
  onProgress: (fraction: number) => void,
) {
  const chunkSize = config.uploadChunkBytes
  let offset = acceptedBytes
  while (offset < image.file.size) {
    const chunk = image.file.slice(offset, Math.min(offset + chunkSize, image.file.size))
    const end = offset + chunk.size
    const checksum = await sha256Hex(chunk)
    const acknowledgement = await apiRequest<UploadChunk>(
      `/api/v1/uploads/${uploadId}/files/${encodeURIComponent(clientFileId)}`,
      {
        method: 'PUT', token, rawBody: chunk,
        headers: {
          'Content-Type': 'application/octet-stream',
          'Content-Range': `bytes ${offset}-${end - 1}/${image.file.size}`,
          'Upload-Offset': String(offset),
          'X-Chunk-SHA256': checksum,
        },
      },
    )
    offset = acknowledgement.received_bytes
    onProgress(offset / image.file.size)
  }
}

function idempotencyHeaders() {
  return { 'Idempotency-Key': crypto.randomUUID() }
}

function delay(milliseconds: number) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds))
}
