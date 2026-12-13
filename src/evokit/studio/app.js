// Keep the private session URL out of task data, storage and API paths.
const token = new URLSearchParams(location.hash.slice(1)).get('token')
const byId = id => document.getElementById(id)
const actions = ['resume', 'accept', 'reject']
const date = new Intl.DateTimeFormat(undefined, {
  month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
})

async function request(path, body, signal) {
  if (!token) throw new Error('Open the session URL printed by EvoKit.')
  const headers = { 'X-EvoKit': 'studio', 'X-EvoKit-Token': token }
  if (body) headers['Content-Type'] = 'application/json'
  const response = await fetch('/api/jobs' + path, {
    method: body ? 'POST' : 'GET',
    headers, signal, redirect: 'error', cache: 'no-store',
    body: body && JSON.stringify(body),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.error || 'Request failed (' + response.status + ').')
  if (body && !data.id) throw new Error('No task ID returned. Refresh before trying again.')
  return data
}

function element(tag, text, className = '') {
  const node = document.createElement(tag)
  node.className = className
  node.textContent = text
  return node
}

function notice(id, text) {
  const node = byId(id)
  if (node.textContent !== (text || '')) node.textContent = text || ''
  node.hidden = !text
}

function phaseName(phase) {
  return phase.charAt(0).toUpperCase() + phase.slice(1).replaceAll('_', ' ')
}

// Appearance stays independent of task state.
const darkMode = matchMedia('(prefers-color-scheme: dark)')
function applyTheme() {
  const mode = byId('mode').value
  const dark = mode === 'System' ? darkMode.matches : mode === 'Dark'
  document.documentElement.className = 'theme-' + byId(dark ? 'dark' : 'light').value
}

const appearance = document.querySelector('.appearance')
appearance.addEventListener('change', applyTheme)
darkMode.addEventListener('change', applyTheme)
applyTheme()
document.addEventListener('click', event => {
  if (!appearance.contains(event.target)) appearance.open = false
})
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && appearance.open) {
    appearance.open = false
    appearance.querySelector('summary').focus()
  }
})

let selected = null
let current = null
let connected = false
let posting = false
let reading = false
let polling
let timer
let previousList = ''
const drafts = new Map()
const attachments = new Map()
const composer = byId('create')
const goal = byId('goal')
const feedback = byId('feedback')
const dialog = byId('confirm')

function setControls() {
  const length = [...goal.value].length
  byId('length').textContent = length + ' / 8192'
  goal.setCustomValidity(length > 8192 ? 'Use at most 8192 characters.' : '')
  composer.querySelector('fieldset').disabled = posting || reading
  byId('start').disabled = !connected || !goal.value.trim() || posting || reading
  byId('examples').hidden = Boolean(goal.value) || posting || reading
  byId('new-task').disabled = posting || reading
  byId('refresh').disabled = posting
  byId('jobs').inert = posting || reading
  feedback.disabled = posting
  for (const action of actions) byId(action).disabled = posting || !connected
}

function showNavigation(open) {
  document.querySelector('.shell').classList.toggle('browsing', open)
  byId('toggle-jobs').setAttribute('aria-expanded', String(open))
}

function selectTask(id) {
  if (posting || reading) return
  showNavigation(false)
  selected = id
  current = null
  previousList = ''
  byId('task').hidden = true
  byId('composer').hidden = Boolean(id)
  byId('artifact').replaceChildren()
  byId('history').open = false
  byId('plan').open = true
  feedback.value = drafts.get(id) || ''
  notice('message', '')
  notice('pending', id ? 'Opening task…' : '')
  byId('workspace').scrollTop = 0
  if (id) byId('workspace').focus()
  else goal.focus()
  void refresh()
}

byId('toggle-jobs').onclick = () => {
  showNavigation(byId('toggle-jobs').getAttribute('aria-expanded') !== 'true')
}
document.querySelector('.skip').onclick = () => {
  showNavigation(false)
  byId('workspace').focus()
}
byId('new-task').onclick = () => selectTask(null)
byId('refresh').onclick = () => void refresh()
goal.oninput = setControls
for (const example of byId('examples').querySelectorAll('button')) {
  example.onclick = () => {
    goal.value = example.textContent
    setControls()
    goal.focus()
  }
}

function listFiles() {
  const list = byId('attachments')
  list.replaceChildren()
  list.hidden = !attachments.size
  for (const name of attachments.keys()) {
    const row = element('li', '', 'row')
    const remove = element('button', 'Remove', 'quiet')
    remove.type = 'button'
    remove.setAttribute('aria-label', 'Remove ' + name)
    remove.onclick = () => {
      attachments.delete(name)
      listFiles()
      byId('attach').focus()
    }
    row.append(element('bdi', name), remove)
    list.append(row)
  }
}

byId('attach').onclick = () => byId('files').click()
byId('files').onchange = async event => {
  const files = [...event.target.files]
  event.target.value = ''
  if (!files.length || reading || posting) return
  reading = true
  setControls()
  notice('message', '')
  const inputs = new Map(attachments)
  const limit = 1024 * 1024
  try {
    if (files.length + inputs.size > 64) throw new Error('Use up to 64 files.')
    const decoder = new TextDecoder('utf-8', { fatal: true })
    let bytes = 0
    for (const file of files) {
      if (inputs.has(file.name)) throw new Error('Already attached ' + file.name + '.')
      if (!file.name || /[\\/:]/.test(file.name)) throw new Error('Select files with simple names.')
      bytes += file.size
      if (bytes > limit) throw new Error('The selected files exceed 1 MiB.')
      const content = decoder.decode(await file.arrayBuffer())
      if (content.includes('\0')) throw new Error('Attach only UTF-8 text files.')
      inputs.set(file.name, content)
    }
    // The host's canonical JSON escapes each non-ASCII UTF-16 code unit.
    const encoded = JSON.stringify(Object.fromEntries(inputs))
    if (encoded.replace(/[^\x20-\x7e]/g, '\\u0000').length > limit) {
      throw new Error('Attached files exceed 1 MiB after JSON encoding.')
    }
    for (const [name, text] of inputs) attachments.set(name, text)
    listFiles()
  } catch (error) {
    notice('message', error instanceof TypeError ? 'Attach only UTF-8 text files.' : error.message)
  } finally {
    reading = false
    setControls()
  }
}

function showJobs(jobs) {
  const key = JSON.stringify(jobs)
  if (key === previousList) return
  previousList = key
  const list = byId('jobs')
  const focused = list.contains(document.activeElement) && document.activeElement.dataset.id
  byId('count').textContent = jobs.length
  notice('empty', jobs.length ? '' : 'No tasks yet. Start a task to see it here.')
  list.replaceChildren()
  for (const job of jobs) {
    const button = element('button', '', 'job')
    button.dataset.id = job.id
    if (job.id === selected) button.setAttribute('aria-current', 'page')
    const meta = element('span', '', 'row')
    const status = element('span', phaseName(job.phase), 'status')
    status.dataset.phase = job.phase
    meta.append(status, element('span', date.format(job.updated_at * 1000)))
    button.append(element('bdi', job.goal || job.id), meta)
    button.onclick = () => selectTask(job.id)
    list.append(button)
    if (job.id === focused) button.focus({ preventScroll: true })
  }
}

function showPreview() {
  const name = byId('artifact').value
  const preview = byId('preview')
  preview.hidden = !name
  byId('download').hidden = !name
  byId('no-files').hidden = Boolean(name)
  if (!name) return
  preview.setAttribute('aria-label', 'Plain text preview of ' + name)
  const text = current.files[name]
  if (preview.textContent !== text) {
    preview.textContent = text
    preview.scrollTop = 0
  }
}

byId('artifact').onchange = showPreview
byId('download').onclick = () => {
  const name = byId('artifact').value
  const text = current?.files?.[name]
  if (typeof text !== 'string') return
  const link = document.createElement('a')
  const filename = name.split(/[\\/]/).pop().replace(/[<>:"|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g, '_')
  link.download = filename.trim().replace(/\.+$/, '') || 'artifact.txt'
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  link.click()
  // Let the browser start reading the Blob before releasing the local URL.
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

function learningSummary(learning) {
  switch (learning.phase) {
    case 'waiting': {
      if (!Number.isInteger(learning.available)) return 'More practice cases are needed.'
      const cases = learning.available === 1 ? 'fresh case' : 'fresh cases'
      return learning.available + ' ' + cases + ' available.'
    }
    case 'promoted': {
      const version = learning.version?.slice(0, 12) || 'a new strategy'
      return 'Future tasks in this family can use ' + version + '.'
    }
    case 'retained':
      return 'This family keeps its current strategy.'
    case 'blocked':
      return learning.reason === 'reserved_cases'
        ? 'The practice cases are already reserved.'
        : 'Inspect the training record for this family.'
    default:
      return ''
  }
}

const trialStages = {
  baseline: 'Baseline', diagnosis: 'Diagnose', control: 'Baseline', propose: 'Assess',
  review: 'Review proposal', evaluate: 'Compare', select: 'Select', confirm: 'Confirm',
  blocked: 'Blocked', stopped: 'Stop',
}

function showExperiments(job) {
  const evidence = job.evidence
  byId('workflow-title').textContent = job.mode === 'meta' ? 'META workflow' : 'Task workflow'
  const labels = { split: 'Split evaluation', paired: 'Paired comparison', unscored: 'Unscored' }
  const label = labels[evidence?.level]
  notice('evidence', label && label + ' · ' + evidence.checks + (evidence.checks === 1 ? ' check' : ' checks'))
  notice('evidence-reason', evidence?.reason)

  // Display only recorded checkpoints. An approved revision may still fail confirmation.
  const scores = new Map((job.progress || []).map(entry => [entry.generation, entry]))
  const decisions = new Map((job.metrics?.comparisons || []).map(row => [row.generation, row]))
  const generations = new Map()
  for (const { phase, generation } of job.meta_history || []) {
    const name = trialStages[phase]
    // The first paired measurement is the untouched draft, generation zero.
    if (!name || !Number.isInteger(generation)) continue
    if (!generations.has(generation)) generations.set(generation, [])
    const score = scores.get(generation)
    const count = score ? ' ' + score.passed + '/' + score.total : ''
    const text = phase === 'control' || phase === 'baseline' ? name + count : name
    const steps = generations.get(generation)
    if (steps.at(-1) !== text) steps.push(text)
    const decision = decisions.get(generation)
    if (phase === 'evaluate' && decision) {
      steps.push(decision.fixes + ' fixed, ' + decision.breaks + ' regressed')
      if (evidence?.level === 'paired') {
        steps.push((decision.adopted ? 'New baseline' : 'Kept baseline') + count)
      }
    }
    if (phase === 'confirm' && decision) {
      steps.push(decision.adopted ? 'New baseline' : 'Kept baseline')
    }
  }
  const list = byId('generations')
  list.hidden = !generations.size
  list.replaceChildren()
  // Keep older generations in History without pushing the files below the fold.
  for (const [generation, steps] of [...generations].slice(-3)) {
    const row = element('li', '')
    row.append(element('strong', 'G' + generation), element('span', steps.join(' → ')))
    list.append(row)
  }
}

function showProgress(job) {
  showExperiments(job)
  const phase = byId('phase')
  phase.dataset.phase = job.phase
  const paused = !job.running && job.actions.includes('resume')
  const stage = job.phase === 'evolve' && job.meta_phase ? job.meta_phase : job.phase
  const name = job.phase === 'evolve' ? 'META · ' + (trialStages[stage] || phaseName(stage)) : phaseName(stage)
  phase.textContent = (job.running ? 'Running · ' : paused ? 'Paused · ' : '') + name
  const stages = [...byId('stages').children]
  const names = stages.map(item => item.dataset.phase || item.textContent.toLowerCase())
  const position = ['accepted', 'rejected'].includes(job.phase) ? stages.length : names.indexOf(job.phase)
  const events = job.history || []
  const visited = new Set(events.map(event => event.phase))
  stages.forEach((stage, index) => {
    if (index === position) stage.setAttribute('aria-current', 'step')
    else stage.removeAttribute('aria-current')
    // Unscored tasks can go directly to verification and human review.
    const done = visited.has(names[index]) && index !== position
    const skipped = events.length && index < position && !done
    stage.classList.toggle('done', done)
    stage.classList.toggle('skipped', Boolean(skipped))
    stage.setAttribute('aria-label', stage.textContent + (done ? ' complete' : skipped ? ' skipped' : ''))
  })
  const metrics = byId('metrics')
  metrics.replaceChildren()
  const generation = job.generation == null ? null :
    job.generation + (job.max_generations ? ' / ' + job.max_generations : '')
  const terminal = ['accepted', 'rejected'].includes(job.phase)
  function addMetric(name, value) {
    if (value == null) return
    const metric = element('div', '')
    const content = element('dd', value)
    metric.append(element('dt', name), content)
    metrics.append(metric)
    return content
  }
  if (job.evidence?.level !== 'unscored') {
    addMetric(job.mode === 'task' ? 'Revisions' : 'Generation', generation)
    addMetric('Proposals', job.metrics?.proposals)
    addMetric('Adoptions', job.metrics?.adoptions)
    if (job.evidence?.level === 'split') addMetric('Confirmation decisions', job.metrics?.confirmation?.decisions)
  }
  if (job.reviewer) addMetric('Review client', phaseName(job.reviewer))
  if (terminal && job.decision) addMetric('Decision', phaseName(job.decision))
  if (job.family) addMetric('Family', job.family)
  if (job.strategy_version) {
    const version = addMetric('Strategy version', job.strategy_version.slice(0, 12))
    version.title = job.strategy_version
  }
  if (job.learning?.phase) {
    const status = addMetric('Learning', phaseName(job.learning.phase))
    const summary = learningSummary(job.learning)
    if (summary) status.append(element('span', summary, 'learning-summary'))
  }
  byId('history').hidden = !events.length && !job.audit?.feedback && !job.stop_reason
  notice('stop-reason', job.stop_reason && 'Stop reason · ' + phaseName(job.stop_reason))
  notice('audit', job.audit?.feedback && 'Evaluation audit · ' + job.audit.feedback)
  const history = []
  const firstTrial = events.find(event => event.phase === 'evolve')
  for (const event of events) {
    if (event.phase !== 'evolve' || !job.meta_history?.length) history.push(event)
    else if (event === firstTrial) history.push(...job.meta_history)
  }
  byId('events').replaceChildren(...history.map(event => {
    const detail = event.generation == null ? '' : ' · Generation ' + event.generation
    return element('li', phaseName(event.phase) + detail)
  }))
}

function showResults(job) {
  const selector = byId('artifact')
  const names = Object.keys(job.files || {})
  const selectedFile = selector.value
  selector.hidden = !names.length
  selector.replaceChildren(...names.map(name => new Option(name, name)))
  if (names.includes(selectedFile)) selector.value = selectedFile
  showPreview()
  const evaluation = job.evaluation
  const checks = evaluation?.checks || []
  byId('score').textContent = evaluation?.total ? evaluation.passed + ' / ' + evaluation.total + ' passed' : ''
  byId('score-guide').hidden = !evaluation?.total
  byId('no-checks').hidden = Boolean(checks.length)
  byId('checks').replaceChildren(...checks.map(check => {
    const row = element('li', '', 'row')
    row.append(element('span', check.passed ? 'Pass' : 'Fail', check.passed ? 'pass' : 'fail'),
      element('span', check.name))
    return row
  }))
  const limits = evaluation?.limitations || []
  byId('limits-title').hidden = !limits.length
  byId('limits').replaceChildren(...limits.map(text => element('li', text)))
  const progress = job.progress || []
  const baselines = byId('baselines')
  byId('control-checks').hidden = !progress.length
  baselines.replaceChildren()
  if (progress.length) {
    byId('baseline-guide').textContent = job.evidence?.level === 'paired'
      ? 'G0 is the initial draft. Later scores show the retained version after each trial on the same public checks.'
      : 'Baselines use the public selection subset at the start of each generation. A check counts once and must pass every repeat.'
    const rows = progress.length === 1
      ? [['Initial and latest', progress[0]]]
      : [['Initial', progress[0]], ['Latest', progress.at(-1)]]
    for (const [label, point] of rows) {
      const row = element('div', '', 'row')
      row.append(element('dt', label + ' · G' + point.generation),
        element('dd', point.passed + ' / ' + point.total + ' passed'))
      baselines.append(row)
    }
  }
  byId('plan').hidden = !job.plan
  for (const key of ['deliverables', 'criteria']) {
    byId(key).replaceChildren(...(job.plan?.[key] || []).map(text => element('li', text)))
  }
}

function showTask(job) {
  if (current && JSON.stringify(current) === JSON.stringify(job)) return
  if (dialog.open && (job.step_id !== current?.step_id || job.running)) dialog.close()
  current = job
  byId('task-title').textContent = 'Task ' + job.id.slice(0, 8)
  byId('task-goal').textContent = job.goal
  byId('note').hidden = !job.feedback
  byId('reason').textContent = job.feedback || ''
  notice('job-error', job.error)
  showProgress(job)
  showResults(job)
  const available = job.running ? [] : actions.filter(action => job.actions.includes(action))
  for (const action of actions) byId(action).hidden = !available.includes(action)
  byId('actions').hidden = !available.length
  byId('decision').hidden = !available.includes('accept') && !available.includes('reject')
  byId('task').hidden = false
}

// Only reads are polled. A changed selection or a write invalidates the previous read.
function stopPolling() {
  clearTimeout(timer)
  polling?.abort()
  polling = null
}

async function refresh() {
  if (posting) return
  stopPolling()
  const controller = new AbortController()
  polling = controller
  const deadline = setTimeout(() => controller.abort(), 15000)
  try {
    const result = await request('', null, controller.signal)
    if (controller !== polling) return
    showJobs(result.jobs)
    if (selected) {
      const job = await request('/' + encodeURIComponent(selected), null, controller.signal)
      if (controller !== polling) return
      if (job.id !== selected) throw new Error('Refresh to load the selected task.')
      showTask(job)
    }
    connected = true
    notice('network-error', '')
  } catch (error) {
    if (controller !== polling || posting) return
    connected = false
    if (dialog.open) dialog.close()
    notice('network-error', error.name === 'AbortError' ? 'Refresh timed out.' : error.message)
    if (!previousList) notice('empty', 'Refresh to load tasks.')
  } finally {
    clearTimeout(deadline)
    if (controller === polling && !posting) {
      notice('pending', '')
      byId('connection').textContent = connected ? 'Connected' : 'Offline'
      setControls()
      if (token && !document.hidden) timer = setTimeout(refresh, current?.running ? 2000 : 8000)
    }
  }
}

async function submit(action) {
  if (posting || !connected || reading) return
  if (action && (!current?.actions.includes(action) || current.running)) return
  posting = true
  stopPolling()
  setControls()
  notice('message', '')
  notice('pending', action ? 'Updating task…' : 'Starting task…')
  let result
  try {
    const path = action ? '/' + encodeURIComponent(selected) + '/' + action : ''
    const body = action ? { step_id: current.step_id } : {
      goal: goal.value, inputs: Object.fromEntries(attachments),
    }
    if (action === 'reject' || action === 'accept') body.feedback = feedback.value
    result = await request(path, body, AbortSignal.timeout(30000))
  } catch (error) {
    notice('message', error.message + ' Check the task list before retrying.')
    byId('message').scrollIntoView({ block: 'nearest' })
  } finally {
    posting = false
    notice('pending', '')
    setControls()
  }
  if (!result) {
    void refresh()
    return
  }
  if (action) drafts.delete(selected)
  else {
    goal.value = ''
    attachments.clear()
    listFiles()
    setControls()
  }
  selectTask(result.id)
}

composer.onsubmit = event => {
  event.preventDefault()
  if (goal.value.trim()) void submit()
}
byId('resume').onclick = () => void submit('resume')
feedback.oninput = () => drafts.set(selected, feedback.value)
for (const action of ['accept', 'reject']) {
  byId(action).onclick = () => {
    feedback.setCustomValidity([...feedback.value].length > 4096 ? 'Use at most 4096 characters.' : '')
    if (!feedback.reportValidity()) return
    const label = byId(action).textContent
    byId('confirmation').textContent = label + ' this result?'
    byId('confirm-action').textContent = label + ' result'
    byId('confirm-action').onclick = () => {
      dialog.close()
      void submit(action)
    }
    dialog.showModal()
  }
}
byId('cancel').onclick = () => dialog.close()

document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearTimeout(timer)
  else void refresh()
})
window.addEventListener('pagehide', stopPolling)
void refresh()
