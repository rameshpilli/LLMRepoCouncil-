import React, { useState, useEffect, useRef, useCallback } from 'react'
import { listRuns, getRun, startRunStream, cancelRun } from './api'
import Sidebar from './components/Sidebar'
import RunForm from './components/RunForm'
import Round1Panel from './components/Round1Panel'
import Round2Panel from './components/Round2Panel'
import Round3Panel from './components/Round3Panel'
import LiveDebatePanel from './components/LiveDebatePanel'

export default function App() {
  const [runs, setRuns] = useState([])
  const [currentRun, setCurrentRun] = useState(null)
  const [liveStages, setLiveStages] = useState({})
  const [isRunning, setIsRunning] = useState(false)
  const [activeStage, setActiveStage] = useState(null)     // Which stage tab the user is VIEWING
  const [runningStage, setRunningStage] = useState(null)    // Which stage the pipeline is actually RUNNING
  const [liveMessage, setLiveMessage] = useState('')
  const [activityLog, setActivityLog] = useState([])
  const [stageLogs, setStageLogs] = useState({})        // { stage: [{ level, logger, message, ts }] }
  const [completedStages, setCompletedStages] = useState(new Set())
  const [debateTurns, setDebateTurns] = useState([])    // Live debate conversation turns
  const [debateActivity, setDebateActivity] = useState([]) // Round 2 progress events for live status
  const abortRef = useRef(null)                            // AbortController for cancelling the stream
  const [pipelineStartTime, setPipelineStartTime] = useState(null) // When pipeline started (for elapsed timer)

  useEffect(() => { loadRuns() }, [])

  async function loadRuns() {
    try { setRuns(await listRuns()) } catch (e) { console.error(e) }
  }

  function addActivity(entry) {
    setActivityLog(prev => [...prev, { ...entry, ts: Date.now() }])
  }

  function addLog(stage, logEntry) {
    setStageLogs(prev => ({
      ...prev,
      [stage]: [...(prev[stage] || []), { ...logEntry, ts: Date.now() }],
    }))
  }

  function markStageComplete(stageId) {
    setCompletedStages(prev => new Set([...prev, stageId]))
  }

  async function selectRun(runId) {
    try {
      const data = await getRun(runId)
      setCurrentRun(data)
      setLiveStages(data.stages || {})
      setActiveStage('round3')
      setRunningStage(null)
      setLiveMessage('')
      setActivityLog([])
      setStageLogs({})
      setCompletedStages(new Set())
      setDebateTurns([])
      setDebateActivity([])
    } catch (e) { console.error(e) }
  }

  async function handleCancelRun() {
    // 1. Tell the backend to stop the pipeline
    cancelRun().then(res => console.log('[Cancel] Backend response:', res))
    // 2. Abort the frontend SSE connection
    if (abortRef.current) {
      abortRef.current.abort()
      abortRef.current = null
    }
    setIsRunning(false)
    setRunningStage(null)
    setLiveMessage('')
    setPipelineStartTime(null)
    addActivity({ stage: 'cancelled', action: 'blocked', message: 'Pipeline cancelled by user' })
  }

  function handleStartRun(params) {
    setIsRunning(true)
    setCurrentRun(null)
    setLiveStages({})
    setActiveStage('phase0')
    setRunningStage('phase0')
    setLiveMessage('Initializing pipeline...')
    setActivityLog([{ stage: 'init', action: 'start', message: 'Pipeline started', ts: Date.now() }])
    setStageLogs({})
    setCompletedStages(new Set())
    setDebateTurns([])
    setDebateActivity([])
    setPipelineStartTime(Date.now())

    const controller = startRunStream(params, (type, data) => {
      // Backend log lines → grouped by stage
      if (type === 'log') {
        addLog(data.stage, { level: data.level, logger: data.logger, message: data.message })
        return
      }

      // Live debate turns (proposals, verdicts, rebuttals)
      if (type === 'debate_turn') {
        console.log('[App] debate_turn received:', data.phase, data.agent, 'proposals:', data.proposals?.length, 'verdicts:', data.verdicts?.length, 'rebuttals:', data.rebuttals?.length)
        setDebateTurns(prev => {
          const next = [...prev, data]
          console.log('[App] debateTurns now has', next.length, 'turns')
          return next
        })
        return
      }

      // Granular progress events → feed into activity log
      if (type === 'progress') {
        addActivity({ stage: data.stage, agent: data.agent, action: data.action, message: data.message })
        // Also capture round2 progress for the live debate panel
        if (data.stage === 'round2') {
          setDebateActivity(prev => [...prev, { ...data, ts: Date.now() }])
        }
        return
      }

      if (type === 'phase0_start') {
        setRunningStage('phase0')
        setActiveStage('phase0')
        setLiveMessage('Cloning and summarizing repositories...')
        addActivity({ stage: 'phase0', action: 'start', message: 'Fetching repositories...' })
      }
      if (type === 'phase0_complete') {
        setLiveStages(prev => ({ ...prev, phase0: data }))
        markStageComplete('phase0')
        setRunningStage('round1')
        setActiveStage('round1')
        setLiveMessage('Extracting features...')
        addActivity({ stage: 'phase0', action: 'done', message: `Fetched ${1 + (data.refs?.length || 0)} repositories` })
      }
      if (type === 'round1_start') {
        setRunningStage('round1')
        setActiveStage('round1')
        setLiveMessage('Agents analyzing repositories...')
        addActivity({ stage: 'round1', action: 'start', message: 'Round 1: Feature extraction started' })
      }
      if (type === 'round1_complete') {
        setLiveStages(prev => ({ ...prev, round1: data }))
        markStageComplete('round1')
        setRunningStage('relevance_gate')
        setActiveStage('relevance_gate')
        setLiveMessage('Checking relevance...')
        addActivity({ stage: 'round1', action: 'done', message: `Round 1 complete: ${data.target_features + Object.values(data.analyst_features || {}).reduce((a, b) => a + b, 0)} features extracted` })
      }
      if (type === 'relevance_gate_start') {
        setRunningStage('relevance_gate')
        setActiveStage('relevance_gate')
        setLiveMessage('Checking reference repo relevance...')
      }
      if (type === 'relevance_gate_complete') {
        setLiveStages(prev => ({ ...prev, relevance_gate: data }))
        markStageComplete('relevance_gate')
        if (data.all_irrelevant) {
          setRunningStage(null)
          setLiveMessage('All repos irrelevant — stopping pipeline.')
          addActivity({ stage: 'relevance_gate', action: 'blocked', message: 'All repos irrelevant — pipeline stopped' })
        } else {
          setRunningStage('round2')
          setActiveStage('round2')
          setLiveMessage('Debating feature gaps...')
          addActivity({ stage: 'relevance_gate', action: 'done', message: data.overall_message })
        }
      }
      if (type === 'round2_start') {
        setRunningStage('round2')
        setActiveStage('round2')
        setLiveMessage('Proposals, evaluations, rebuttals...')
        addActivity({ stage: 'round2', action: 'start', message: 'Round 2: Debate started' })
      }
      if (type === 'round2_complete') {
        setLiveStages(prev => ({ ...prev, round2: data }))
        markStageComplete('round2')
        setRunningStage('round3')
        setActiveStage('round3')
        setLiveMessage('Moderator scoring and ranking...')
        const vs = data.verdicts_summary || {}
        addActivity({ stage: 'round2', action: 'done', message: `Round 2 complete: ${vs.compatible || 0} compatible, ${vs.incompatible || 0} incompatible, ${vs.already_present || 0} already present` })
      }
      if (type === 'round3_start') {
        setRunningStage('round3')
        setActiveStage('round3')
        setLiveMessage('Final synthesis...')
        addActivity({ stage: 'round3', action: 'start', message: 'Round 3: Moderator synthesis started' })
      }
      if (type === 'round3_complete') {
        setLiveStages(prev => ({ ...prev, round3: data, _result: data.result }))
        markStageComplete('round3')
        setRunningStage(null)
        setLiveMessage('')
        addActivity({ stage: 'round3', action: 'done', message: `Synthesis complete: ${data.features_ranked} features ranked` })
      }
      if (type === 'complete') {
        setIsRunning(false)
        setRunningStage(null)
        setLiveMessage('')
        setPipelineStartTime(null)
        abortRef.current = null
        addActivity({ stage: 'complete', action: 'done', message: 'Pipeline finished!' })
        loadRuns()
        // Load full run data but preserve live debate turns
        if (data.run_id) {
          getRun(data.run_id).then(runData => {
            setCurrentRun(runData)
            setLiveStages(runData.stages || {})
            setActiveStage('round3')
            // NOTE: do NOT reset debateTurns/debateActivity — keep live debate history visible
          }).catch(e => console.error('Failed to load completed run:', e))
        }
      }
      if (type === 'cancelled') {
        setIsRunning(false)
        setRunningStage(null)
        setLiveMessage('')
        setPipelineStartTime(null)
        addActivity({ stage: 'cancelled', action: 'blocked', message: 'Stream connection closed' })
        return
      }
      if (type === 'pipeline_cancelled') {
        setIsRunning(false)
        setRunningStage(null)
        setLiveMessage('')
        setPipelineStartTime(null)
        addActivity({ stage: 'cancelled', action: 'blocked', message: data.message || 'Pipeline cancelled by user' })
        return
      }
      if (type === 'error') {
        setIsRunning(false)
        setRunningStage(null)
        setLiveStages(prev => ({ ...prev, error: data.message }))
        setLiveMessage('')
        setPipelineStartTime(null)
        addActivity({ stage: 'error', action: 'failed', message: data.message })
      }
    })
    abortRef.current = controller
  }

  const stages = currentRun?.stages || liveStages
  const stageList = [
    { id: 'phase0', label: 'Fetch', icon: '📦', color: '#8b949e' },
    { id: 'round1', label: 'Extract', icon: '🔍', color: '#58a6ff' },
    { id: 'relevance_gate', label: 'Relevance', icon: '🎯', color: '#d29922' },
    { id: 'round2', label: 'Debate', icon: '⚔️', color: '#f0883e' },
    { id: 'round3', label: 'Synthesis', icon: '🏆', color: '#a371f7' },
  ]

  return (
    <div style={{ display: 'flex', height: '100vh', background: '#0a0c10' }}>
      <Sidebar runs={runs} onSelect={selectRun} onNewRun={() => { setCurrentRun(null); setLiveStages({}); setActiveStage(null); setRunningStage(null); setLiveMessage(''); setActivityLog([]); setStageLogs({}); setCompletedStages(new Set()); setDebateTurns([]); setDebateActivity([]) }} />

      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        {/* Header */}
        <header style={{
          padding: '16px 28px',
          borderBottom: '1px solid #1b1f27',
          background: 'linear-gradient(180deg, #0d1117 0%, #0a0c10 100%)',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        }}>
          <div>
            <h1 style={{ fontSize: 18, fontWeight: 700, letterSpacing: '-0.02em' }}>
              <span className="gradient-text">RepoDebateCouncil</span>
            </h1>
            {currentRun && (
              <p style={{ color: '#484f58', fontSize: 12, marginTop: 3, fontFamily: 'monospace' }}>
                {currentRun.run_id}
              </p>
            )}
          </div>
          {isRunning && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <div className="pulse-dot" />
                <span style={{ fontSize: 12, color: '#3fb950' }}>Running</span>
                {pipelineStartTime && <ElapsedTimer startTime={pipelineStartTime} />}
              </div>
              <button
                onClick={handleCancelRun}
                style={{
                  display: 'flex', alignItems: 'center', gap: 6,
                  padding: '6px 14px', borderRadius: 8,
                  background: '#f8514915', border: '1px solid #f8514933',
                  color: '#f85149', fontSize: 12, fontWeight: 600,
                  cursor: 'pointer', transition: 'all 0.2s',
                }}
                onMouseEnter={e => { e.currentTarget.style.background = '#f8514925'; e.currentTarget.style.borderColor = '#f8514966' }}
                onMouseLeave={e => { e.currentTarget.style.background = '#f8514915'; e.currentTarget.style.borderColor = '#f8514933' }}
              >
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                  <rect x="2" y="2" width="8" height="8" rx="1.5" fill="#f85149"/>
                </svg>
                Cancel
              </button>
            </div>
          )}
        </header>

        {/* Pipeline stepper */}
        {(isRunning || currentRun) && (
          <div style={{
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            padding: '16px 28px',
            background: '#0d1117', borderBottom: '1px solid #1b1f27',
          }}>
            {stageList.map((stage, i) => {
              const isDone = !!stages[stage.id]
              const isViewing = activeStage === stage.id       // User is viewing this tab
              const isCurrentlyRunning = runningStage === stage.id  // Pipeline is running this stage
              const isSkipped = stage.id === 'relevance_gate' && !stages.relevance_gate && stages.round2
              const completed = isDone || isSkipped
              const isPending = !completed && !isCurrentlyRunning

              return (
                <React.Fragment key={stage.id}>
                  {i > 0 && (
                    <div style={{
                      width: 40, height: 2,
                      background: completed || isCurrentlyRunning ? '#3fb950' : '#21262d',
                      transition: 'background 0.4s ease',
                    }} />
                  )}
                  <button
                    onClick={() => setActiveStage(stage.id)}
                    title={stage.label}
                    style={{
                      display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6,
                      background: 'none', border: 'none', cursor: 'pointer', padding: 0,
                    }}
                  >
                    {/* Circle */}
                    <div style={{
                      width: 28, height: 28, borderRadius: '50%',
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                      background: completed ? '#3fb950' : '#0d1117',
                      border: completed ? '2px solid #3fb950'
                        : isCurrentlyRunning ? `2px solid ${stage.color}`
                        : isViewing ? `2px solid ${stage.color}88`
                        : '2px solid #30363d',
                      transition: 'all 0.3s ease',
                      position: 'relative',
                      boxShadow: isViewing && !completed ? `0 0 0 2px ${stage.color}22` : 'none',
                    }}>
                      {completed ? (
                        <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                          <path d="M3 7.5L5.5 10L11 4" stroke="#0d1117" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                        </svg>
                      ) : isCurrentlyRunning && isRunning ? (
                        <div className="spinner" style={{ width: 14, height: 14, borderWidth: 2, borderColor: `${stage.color}33`, borderTopColor: stage.color }} />
                      ) : (
                        <span style={{ fontSize: 10, fontWeight: 700, color: isPending ? '#30363d' : stage.color }}>{i + 1}</span>
                      )}
                    </div>
                    {/* Label */}
                    <span style={{
                      fontSize: 10, fontWeight: isViewing || isCurrentlyRunning ? 600 : 400,
                      color: completed ? '#3fb950' : isCurrentlyRunning ? stage.color : isViewing ? `${stage.color}cc` : '#484f58',
                      transition: 'color 0.3s ease',
                    }}>{stage.label}</span>
                  </button>
                </React.Fragment>
              )
            })}
          </div>
        )}

        {/* Main content */}
        <div style={{ flex: 1, padding: '24px 28px', overflow: 'auto' }}>
          {!currentRun && !isRunning && <RunForm onSubmit={handleStartRun} />}

          {(isRunning || currentRun) && (
            <div className="fade-in">
              {/* Show activity feed while running and stage data not yet available for this tab */}
              {isRunning && !stages[activeStage] && activeStage !== 'round2' && (
                <ActivityFeed log={activityLog} stageLogs={stageLogs} activeStage={runningStage} stageList={stageList} completedStages={completedStages} />
              )}

              {/* Round 2 special: show LiveDebatePanel while debate is in progress */}
              {isRunning && activeStage === 'round2' && !stages.round2 && (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 320px', gap: 20 }}>
                  <LiveDebatePanel turns={debateTurns} activity={debateActivity} />
                  <ActivityFeed log={activityLog} stageLogs={stageLogs} activeStage={runningStage} stageList={stageList} completedStages={completedStages} compact />
                </div>
              )}

              {/* Show stage data with activity feed alongside when running */}
              {isRunning && stages[activeStage] && (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 320px', gap: 20 }}>
                  <div>
                    {activeStage === 'phase0' && stages.phase0 && <Phase0Panel data={stages.phase0} />}
                    {activeStage === 'round1' && <Round1Panel data={stages.round1} />}
                    {activeStage === 'relevance_gate' && stages.relevance_gate && <RelevanceGatePanel data={stages.relevance_gate} />}
                    {activeStage === 'round2' && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                        <LiveDebatePanel turns={debateTurns} activity={debateActivity} />
                        <Round2Panel data={stages.round2} />
                      </div>
                    )}
                    {activeStage === 'round3' && <Round3Panel data={stages.round3} result={stages._result} />}
                  </div>
                  <ActivityFeed log={activityLog} stageLogs={stageLogs} activeStage={runningStage} stageList={stageList} completedStages={completedStages} compact />
                </div>
              )}

              {/* When viewing completed run, no activity feed */}
              {!isRunning && (
                <>
                  {activeStage === 'phase0' && stages.phase0 && <Phase0Panel data={stages.phase0} />}
                  {activeStage === 'round1' && <Round1Panel data={stages.round1} />}
                  {activeStage === 'relevance_gate' && stages.relevance_gate && <RelevanceGatePanel data={stages.relevance_gate} />}
                  {activeStage === 'round2' && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                      {debateTurns.length > 0 && <LiveDebatePanel turns={debateTurns} activity={debateActivity} />}
                      <Round2Panel data={stages.round2} />
                    </div>
                  )}
                  {activeStage === 'round3' && <Round3Panel data={stages.round3} result={currentRun?.result || stages._result} />}
                </>
              )}

              {stages.error && (
                <div style={{
                  background: '#1a0a0a', border: '1px solid #f8514933', borderRadius: 10,
                  padding: 20, marginTop: 16,
                }}>
                  <h3 style={{ fontSize: 14, fontWeight: 600, color: '#f85149', marginBottom: 8 }}>Pipeline Error</h3>
                  <p style={{ fontSize: 13, color: '#f0883e', fontFamily: 'monospace' }}>{stages.error}</p>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}


/* ===== Activity Feed Component ===== */

function ActivityFeed({ log, stageLogs = {}, activeStage, stageList, completedStages = new Set(), compact = false }) {
  const feedRef = useRef(null)
  const [collapsedStages, setCollapsedStages] = useState(new Set())
  const [expandedLogs, setExpandedLogs] = useState(new Set())  // Which stages have logs expanded

  // Auto-collapse completed stages, auto-expand active stage
  useEffect(() => {
    setCollapsedStages(prev => {
      const next = new Set(prev)
      completedStages.forEach(s => next.add(s))
      if (activeStage) next.delete(activeStage)
      return next
    })
  }, [completedStages, activeStage])

  // Auto-scroll to bottom
  useEffect(() => {
    if (feedRef.current) {
      feedRef.current.scrollTop = feedRef.current.scrollHeight
    }
  }, [log, stageLogs, activeStage])

  const STAGE_COLORS = {}
  stageList.forEach(s => { STAGE_COLORS[s.id] = s.color })
  const STAGE_META = {}
  stageList.forEach(s => { STAGE_META[s.id] = s })

  const ACTION_ICONS = {
    cloning: '📥', summarizing: '📊', analyzing: '🔍', done: '✅',
    deduplicating: '🔄', proposing: '💡', proposed: '📝', evaluating: '⚖️',
    evaluated: '🏛️', rebutted: '🗣️', scoring: '📈', start: '▶️',
    failed: '❌', blocked: '🚫', starting: '⏳', cancelled: '🛑',
  }

  const LOG_LEVEL_COLORS = {
    INFO: '#8b949e', WARNING: '#d29922', ERROR: '#f85149', DEBUG: '#484f58',
  }

  // Group activity log entries by stage
  const stageGroups = []
  let currentGroup = null
  for (const entry of log) {
    const stageId = entry.stage === 'init' ? 'init' : entry.stage === 'complete' ? 'complete' : entry.stage === 'error' ? 'error' : entry.stage
    if (!currentGroup || currentGroup.stageId !== stageId) {
      currentGroup = { stageId, entries: [], startTs: entry.ts }
      stageGroups.push(currentGroup)
    }
    currentGroup.entries.push(entry)
  }

  function toggleCollapse(stageId) {
    setCollapsedStages(prev => {
      const next = new Set(prev)
      if (next.has(stageId)) next.delete(stageId)
      else next.add(stageId)
      return next
    })
  }

  function toggleLogs(stageId) {
    setExpandedLogs(prev => {
      const next = new Set(prev)
      if (next.has(stageId)) next.delete(stageId)
      else next.add(stageId)
      return next
    })
  }

  return (
    <div style={{
      background: '#0d1117', border: '1px solid #1b1f27', borderRadius: 12,
      display: 'flex', flexDirection: 'column',
      height: compact ? 400 : 'auto',
      maxHeight: compact ? 400 : 600,
    }}>
      {/* Header */}
      <div style={{
        padding: '12px 16px', borderBottom: '1px solid #1b1f27',
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <div className="pulse-dot" />
          <span style={{ fontSize: 12, fontWeight: 600, color: '#e1e4e8' }}>Live Activity</span>
        </div>
        {STAGE_META[activeStage] && (
          <span style={{
            fontSize: 10, padding: '3px 10px', borderRadius: 10,
            background: `${STAGE_META[activeStage].color}15`, color: STAGE_META[activeStage].color, fontWeight: 600,
          }}>
            {STAGE_META[activeStage].icon} {STAGE_META[activeStage].label}
          </span>
        )}
      </div>

      {/* Scrollable content with collapsible stage sections */}
      <div ref={feedRef} style={{ flex: 1, overflow: 'auto', padding: '4px 0' }}>
        {stageGroups.map((group, gi) => {
          const meta = STAGE_META[group.stageId]
          const isCollapsed = collapsedStages.has(group.stageId)
          const isDone = completedStages.has(group.stageId)
          const isActive = activeStage === group.stageId
          const stageColor = STAGE_COLORS[group.stageId] || '#8b949e'
          const logs = stageLogs[group.stageId] || []
          const isSpecial = ['init', 'complete', 'error'].includes(group.stageId)

          // For init/complete/error, just render inline
          if (isSpecial) {
            return group.entries.map((entry, ei) => (
              <div key={`${gi}-${ei}`} style={{ padding: '6px 16px', display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 11 }}>{ACTION_ICONS[entry.action] || '•'}</span>
                <span style={{ fontSize: 12, color: entry.action === 'failed' ? '#f85149' : entry.action === 'done' ? '#3fb950' : '#e1e4e8' }}>
                  {entry.message}
                </span>
                {!compact && <span style={{ fontSize: 10, color: '#484f58', marginLeft: 'auto' }}>{new Date(entry.ts).toLocaleTimeString()}</span>}
              </div>
            ))
          }

          return (
            <div key={gi} style={{ marginBottom: 2 }}>
              {/* Stage section header — clickable to collapse/expand */}
              <button
                onClick={() => toggleCollapse(group.stageId)}
                style={{
                  width: '100%', display: 'flex', alignItems: 'center', gap: 8,
                  padding: '8px 16px', background: isActive ? `${stageColor}08` : 'transparent',
                  border: 'none', borderLeft: `3px solid ${isDone ? '#3fb950' : isActive ? stageColor : '#21262d'}`,
                  cursor: 'pointer', transition: 'all 0.2s',
                }}
              >
                {/* Collapse arrow */}
                <span style={{
                  fontSize: 9, color: '#484f58', transition: 'transform 0.2s',
                  transform: isCollapsed ? 'rotate(-90deg)' : 'rotate(0deg)', display: 'inline-block',
                }}>▼</span>

                {/* Stage icon + label */}
                {meta && <span style={{ fontSize: 12 }}>{meta.icon}</span>}
                <span style={{
                  fontSize: 11, fontWeight: 600,
                  color: isDone ? '#3fb950' : isActive ? stageColor : '#8b949e',
                  flex: 1, textAlign: 'left',
                }}>
                  {meta?.label || group.stageId}
                </span>

                {/* Status badge */}
                {isDone && <span style={{ fontSize: 9, color: '#3fb950', padding: '2px 6px', borderRadius: 8, background: '#3fb95015' }}>✓ Done</span>}
                {isActive && !isDone && <div className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} />}

                {/* Count badge for collapsed */}
                {isCollapsed && (
                  <span style={{ fontSize: 9, color: '#484f58', padding: '2px 6px', borderRadius: 8, background: '#21262d' }}>
                    {group.entries.length} events{logs.length > 0 ? ` · ${logs.length} logs` : ''}
                  </span>
                )}
              </button>

              {/* Expandable content: progress events + log lines */}
              {!isCollapsed && (
                <div style={{ paddingLeft: 16, borderLeft: `3px solid ${isDone ? '#3fb95033' : isActive ? `${stageColor}33` : '#21262d'}`, marginLeft: 0 }}>
                  {/* Progress events */}
                  {group.entries.map((entry, ei) => {
                    const icon = ACTION_ICONS[entry.action] || '•'
                    const isFailed = entry.action === 'failed' || entry.action === 'blocked'
                    const isEntryDone = entry.action === 'done'
                    return (
                      <div key={ei} className="fade-in" style={{
                        padding: '4px 12px', display: 'flex', alignItems: 'flex-start', gap: 8,
                      }}>
                        <span style={{ fontSize: 10, minWidth: 14, textAlign: 'center' }}>{icon}</span>
                        <span style={{
                          fontSize: 11, lineHeight: 1.5, flex: 1,
                          color: isFailed ? '#f85149' : isEntryDone ? '#3fb950' : '#c9d1d9',
                          wordBreak: 'break-word',
                        }}>
                          {entry.message}
                        </span>
                        {!compact && (
                          <span style={{ fontSize: 9, color: '#484f58', whiteSpace: 'nowrap', marginTop: 1 }}>
                            {new Date(entry.ts).toLocaleTimeString()}
                          </span>
                        )}
                      </div>
                    )
                  })}

                  {/* Backend log lines — hidden by default, toggle to show */}
                  {logs.length > 0 && (
                    <div style={{ margin: '4px 12px 6px' }}>
                      <button
                        onClick={(e) => { e.stopPropagation(); toggleLogs(group.stageId) }}
                        style={{
                          background: 'none', border: 'none', cursor: 'pointer',
                          display: 'flex', alignItems: 'center', gap: 4,
                          padding: '2px 0', fontSize: 10, color: '#484f58',
                        }}
                      >
                        <span style={{
                          fontSize: 8, transition: 'transform 0.2s', display: 'inline-block',
                          transform: expandedLogs.has(group.stageId) ? 'rotate(0deg)' : 'rotate(-90deg)',
                        }}>▼</span>
                        <span>{logs.length} log line{logs.length !== 1 ? 's' : ''}</span>
                      </button>
                      {expandedLogs.has(group.stageId) && (
                        <div style={{
                          padding: '6px 10px', borderRadius: 6, marginTop: 4,
                          background: '#0d1117', border: '1px solid #1b1f27',
                          maxHeight: compact ? 120 : 200, overflow: 'auto',
                          fontFamily: '"SF Mono", "Cascadia Code", "Fira Code", monospace',
                        }}>
                          {logs.map((l, li) => (
                            <div key={li} style={{
                              fontSize: 10, lineHeight: 1.6,
                              color: LOG_LEVEL_COLORS[l.level] || '#8b949e',
                              wordBreak: 'break-all',
                              padding: '1px 0',
                            }}>
                              <span style={{ color: '#30363d', marginRight: 6 }}>{l.level?.charAt(0)}</span>
                              {l.message}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        })}

        {/* Current spinner for active waiting */}
        {log.length > 0 && activeStage && !completedStages.has(activeStage) && (
          <div style={{ padding: '8px 16px', display: 'flex', alignItems: 'center', gap: 8 }}>
            <div className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} />
            <span style={{ fontSize: 10, color: '#484f58' }}>Processing...</span>
          </div>
        )}
      </div>
    </div>
  )
}

/* ===== Inline sub-components ===== */

function Phase0Panel({ data }) {
  return (
    <div className="slide-up" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
      <RepoCard label="Target" tier={data.target_tier} lines={data.target_lines} color="#58a6ff" />
      {data.refs?.map((r, i) => (
        <RepoCard key={i} label={r.name} tier={r.tier} lines={r.lines} color="#a371f7" />
      ))}
    </div>
  )
}

function RepoCard({ label, tier, lines, color }) {
  return (
    <div className="card-hover" style={{
      background: '#111518', border: '1px solid #1b1f27', borderRadius: 10,
      padding: 18, borderLeft: `3px solid ${color}`,
    }}>
      <p style={{ fontSize: 11, color: '#484f58', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 6 }}>{label}</p>
      <p style={{ fontSize: 22, fontWeight: 700, color }}>{lines?.toLocaleString()}</p>
      <p style={{ fontSize: 11, color: '#8b949e', marginTop: 2 }}>lines · tier {tier}</p>
    </div>
  )
}

/* ===== Elapsed Timer ===== */

function ElapsedTimer({ startTime }) {
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    const interval = setInterval(() => {
      setElapsed(Math.floor((Date.now() - startTime) / 1000))
    }, 1000)
    return () => clearInterval(interval)
  }, [startTime])

  const mins = Math.floor(elapsed / 60)
  const secs = elapsed % 60
  const display = mins > 0 ? `${mins}m ${secs.toString().padStart(2, '0')}s` : `${secs}s`

  return (
    <span style={{ fontSize: 11, color: '#484f58', fontFamily: 'monospace', fontVariantNumeric: 'tabular-nums' }}>
      {display}
    </span>
  )
}

function RelevanceGatePanel({ data }) {
  const COLORS = {
    proceed: { bg: '#0e3a1f', border: '#3fb95033', text: '#3fb950', label: 'Relevant' },
    low_value: { bg: '#2d2006', border: '#d2992233', text: '#d29922', label: 'Low Value' },
    skip: { bg: '#1a0a0a', border: '#f8514933', text: '#f85149', label: 'Irrelevant' },
  }

  return (
    <div className="slide-up">
      <div style={{
        padding: '14px 18px', borderRadius: 10, marginBottom: 16,
        background: data.all_irrelevant ? '#1a0a0a' : '#0d1117',
        border: `1px solid ${data.all_irrelevant ? '#f8514933' : '#1b1f27'}`,
      }}>
        <p style={{
          fontSize: 13, lineHeight: 1.6,
          color: data.all_irrelevant ? '#f85149' : '#e1e4e8',
          fontWeight: data.all_irrelevant ? 600 : 400,
        }}>
          {data.all_irrelevant ? '⚠️ ' : '🎯 '}{data.overall_message}
        </p>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
        {data.results?.map((r, i) => {
          const style = COLORS[r.recommendation] || COLORS.proceed
          return (
            <div key={i} className="card-hover" style={{
              background: style.bg, border: `1px solid ${style.border}`, borderRadius: 10, padding: 16,
            }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                <span style={{ fontSize: 14, fontWeight: 600, color: '#e1e4e8' }}>{r.repo_name}</span>
                <span style={{
                  fontSize: 10, padding: '3px 10px', borderRadius: 10, fontWeight: 700,
                  background: `${style.text}15`, color: style.text,
                }}>{style.label}</span>
              </div>
              <div style={{ marginBottom: 8 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 3 }}>
                  <span style={{ fontSize: 10, color: '#484f58' }}>Relevance Score</span>
                  <span style={{ fontSize: 12, fontWeight: 700, color: style.text }}>{r.relevance_score}/10</span>
                </div>
                <div style={{ height: 4, background: '#21262d', borderRadius: 2, overflow: 'hidden' }}>
                  <div style={{
                    height: '100%', borderRadius: 2, background: style.text,
                    width: `${(r.relevance_score / 10) * 100}%`, transition: 'width 0.5s ease',
                  }} />
                </div>
              </div>
              <p style={{ fontSize: 12, color: '#8b949e', lineHeight: 1.5, marginBottom: 8 }}>{r.reason}</p>
              {r.shared_categories?.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  <span style={{ fontSize: 10, color: '#484f58', marginRight: 2 }}>Shared:</span>
                  {r.shared_categories.map((cat, ci) => (
                    <span key={ci} style={{ fontSize: 9, padding: '2px 6px', borderRadius: 8, background: '#58a6ff12', color: '#58a6ff' }}>{cat}</span>
                  ))}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
