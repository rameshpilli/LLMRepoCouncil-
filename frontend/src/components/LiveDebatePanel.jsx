import React, { useEffect, useRef, useState } from 'react'

/**
 * LiveDebatePanel — shows the Round 2 debate as a real-time conversation.
 *
 * Props:
 *   turns: array of debate_turn SSE events:
 *     { phase: "proposal"|"verdict"|"rebuttal", agent, repo_name, proposals?, verdicts?, rebuttals? }
 */

const VERDICT_STYLE = {
  COMPATIBLE:     { bg: '#0e3a1f', border: '#3fb95044', color: '#3fb950', icon: '✅', label: 'Compatible' },
  INCOMPATIBLE:   { bg: '#1a0a0a', border: '#f8514944', color: '#f85149', icon: '❌', label: 'Incompatible' },
  ALREADY_PRESENT:{ bg: '#2d2006', border: '#d2992244', color: '#d29922', icon: '⚠️', label: 'Already Present' },
}

const PRIORITY_COLORS = {
  high: '#f85149',
  medium: '#d29922',
  low: '#8b949e',
}

// Assign consistent colors to agents
const AGENT_COLORS = [
  '#58a6ff', '#a371f7', '#f0883e', '#79c0ff', '#d2a8ff', '#ffa657',
]

export default function LiveDebatePanel({ turns = [], activity = [] }) {
  const scrollRef = useRef(null)
  const [expandedTurns, setExpandedTurns] = useState(new Set())

  // Auto-scroll to newest content
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
    // Auto-expand latest turn
    if (turns.length > 0) {
      setExpandedTurns(prev => {
        const next = new Set(prev)
        next.add(turns.length - 1)
        return next
      })
    }
  }, [turns.length, activity.length])

  // Build agent color map from turns AND activity
  const agentColorMap = {}
  let colorIdx = 0
  const allAgents = [
    ...turns.map(t => t.agent),
    ...activity.filter(a => a.agent && a.agent !== 'summary' && a.agent !== 'rebuttals').map(a => a.agent),
  ]
  allAgents.forEach(agent => {
    if (!agentColorMap[agent]) {
      agentColorMap[agent] = agent === 'target_repo_agent' || agent === 'target'
        ? '#f85149'
        : AGENT_COLORS[colorIdx++ % AGENT_COLORS.length]
    }
  })

  function toggleTurn(index) {
    setExpandedTurns(prev => {
      const next = new Set(prev)
      if (next.has(index)) next.delete(index)
      else next.add(index)
      return next
    })
  }

  // Figure out what's currently happening from activity (last non-"done" event)
  const currentAction = activity.length > 0 ? activity[activity.length - 1] : null
  const isThinking = currentAction && !['proposed', 'evaluated', 'done', 'failed', 'proposals_done'].includes(currentAction.action)

  return (
    <div style={{
      background: '#0d1117', border: '1px solid #1b1f27', borderRadius: 12,
      display: 'flex', flexDirection: 'column', maxHeight: 600,
    }}>
      {/* Header */}
      <div style={{
        padding: '12px 16px', borderBottom: '1px solid #1b1f27',
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 14 }}>⚔️</span>
          <span style={{ fontSize: 12, fontWeight: 600, color: '#e1e4e8' }}>Live Debate</span>
          {turns.length > 0 && (
            <span style={{
              fontSize: 10, padding: '2px 8px', borderRadius: 10,
              background: '#21262d', color: '#8b949e',
            }}>
              {turns.length} turn{turns.length !== 1 ? 's' : ''}
            </span>
          )}
        </div>
        {/* Agent legend */}
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {Object.entries(agentColorMap).map(([agent, color]) => (
            <span key={agent} style={{
              fontSize: 9, padding: '2px 8px', borderRadius: 8,
              background: `${color}15`, color, fontWeight: 600,
            }}>
              {agent.replace('analyst_', '').replace('target_repo_agent', 'Target').replace('target', 'Target')}
            </span>
          ))}
        </div>
      </div>

      {/* Conversation */}
      <div ref={scrollRef} style={{ flex: 1, overflow: 'auto', padding: '8px 0' }}>
        {/* Empty state — waiting for first turn */}
        {turns.length === 0 && !isThinking && (
          <div style={{ padding: '24px 16px', textAlign: 'center' }}>
            <p style={{ fontSize: 12, color: '#484f58' }}>Waiting for debate to begin...</p>
          </div>
        )}

        {/* Completed turns */}
        {turns.map((turn, i) => {
          const isExpanded = expandedTurns.has(i)
          const color = agentColorMap[turn.agent] || '#8b949e'
          const isTarget = turn.agent === 'target_repo_agent'
          const displayName = isTarget ? 'Target Agent' : turn.repo_name || turn.agent.replace('analyst_', '')

          return (
            <div key={i} style={{ padding: '4px 16px', marginBottom: 4 }}>
              {/* Turn header */}
              <button
                onClick={() => toggleTurn(i)}
                style={{
                  width: '100%', display: 'flex', alignItems: 'center', gap: 8,
                  padding: '8px 12px', borderRadius: 8,
                  background: isExpanded ? `${color}08` : 'transparent',
                  border: `1px solid ${isExpanded ? `${color}22` : 'transparent'}`,
                  cursor: 'pointer', transition: 'all 0.2s',
                }}
              >
                {/* Agent avatar */}
                <div style={{
                  width: 28, height: 28, borderRadius: '50%',
                  background: `${color}20`, border: `2px solid ${color}`,
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontSize: 12, fontWeight: 700, color,
                  flexShrink: 0,
                }}>
                  {isTarget ? '🛡️' : displayName.charAt(0).toUpperCase()}
                </div>

                {/* Turn info */}
                <div style={{ flex: 1, textAlign: 'left' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontSize: 12, fontWeight: 600, color }}>{displayName}</span>
                    <TurnBadge phase={turn.phase} turn={turn} />
                  </div>
                  <p style={{ fontSize: 10, color: '#484f58', marginTop: 1 }}>
                    {turn.phase === 'proposal' && `Proposed ${turn.proposals?.length || 0} feature gap${(turn.proposals?.length || 0) !== 1 ? 's' : ''}`}
                    {turn.phase === 'verdict' && `Evaluated ${turn.verdicts?.length || 0} proposal${(turn.verdicts?.length || 0) !== 1 ? 's' : ''}`}
                    {turn.phase === 'rebuttal' && `Rebutted ${turn.rebuttals?.length || 0} verdict${(turn.rebuttals?.length || 0) !== 1 ? 's' : ''}`}
                  </p>
                </div>

                {/* Expand arrow */}
                <span style={{
                  fontSize: 10, color: '#484f58', transition: 'transform 0.2s',
                  transform: isExpanded ? 'rotate(0deg)' : 'rotate(-90deg)', display: 'inline-block',
                }}>▼</span>
              </button>

              {/* Expanded content */}
              {isExpanded && (
                <div style={{
                  marginLeft: 20, borderLeft: `2px solid ${color}22`,
                  paddingLeft: 16, paddingTop: 8, paddingBottom: 4,
                }}>
                  {turn.phase === 'proposal' && <ProposalContent proposals={turn.proposals} color={color} />}
                  {turn.phase === 'verdict' && <VerdictContent verdicts={turn.verdicts} />}
                  {turn.phase === 'rebuttal' && <RebuttalContent rebuttals={turn.rebuttals} color={color} />}
                </div>
              )}
            </div>
          )
        })}

        {/* Live "thinking" indicator — shows what agent is currently working */}
        {isThinking && currentAction && (
          <ThinkingBubble action={currentAction} agentColorMap={agentColorMap} />
        )}
      </div>
    </div>
  )
}

/* ===== Sub-components ===== */

function TurnBadge({ phase }) {
  const styles = {
    proposal:  { bg: '#58a6ff15', color: '#58a6ff', icon: '💡', label: 'Proposal' },
    verdict:   { bg: '#f8514915', color: '#f85149', icon: '⚖️', label: 'Verdict' },
    rebuttal:  { bg: '#f0883e15', color: '#f0883e', icon: '🗣️', label: 'Rebuttal' },
  }
  const s = styles[phase] || styles.proposal
  return (
    <span style={{
      fontSize: 9, padding: '2px 6px', borderRadius: 6,
      background: s.bg, color: s.color, fontWeight: 600,
    }}>
      {s.icon} {s.label}
    </span>
  )
}

function ProposalContent({ proposals = [], color }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {proposals.map((p, i) => (
        <div key={i} style={{
          background: '#161b22', border: '1px solid #21262d', borderRadius: 8, padding: 12,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
            <span style={{ fontSize: 11, fontWeight: 600, color: '#e1e4e8', flex: 1 }}>
              {p.feature_id}
            </span>
            <span style={{
              fontSize: 9, padding: '2px 6px', borderRadius: 6,
              background: `${PRIORITY_COLORS[p.priority_signal] || '#8b949e'}15`,
              color: PRIORITY_COLORS[p.priority_signal] || '#8b949e',
              fontWeight: 600, textTransform: 'uppercase',
            }}>
              {p.priority_signal}
            </span>
          </div>
          <p style={{ fontSize: 11, color: '#c9d1d9', lineHeight: 1.6, marginBottom: 6 }}>
            {p.argument}
          </p>
          {p.benefit && (
            <div style={{
              fontSize: 10, color: '#3fb950', lineHeight: 1.5,
              padding: '4px 8px', borderRadius: 4, background: '#3fb95008',
              borderLeft: '2px solid #3fb95044', marginBottom: 4,
            }}>
              <strong>Benefit:</strong> {p.benefit}
            </div>
          )}
          {p.expected_impact && (
            <div style={{
              fontSize: 10, color: '#d29922', lineHeight: 1.5,
              padding: '4px 8px', borderRadius: 4, background: '#d2992208',
              borderLeft: '2px solid #d2992244', marginBottom: 4,
            }}>
              <strong>Impact:</strong> {p.expected_impact}
            </div>
          )}
          {p.implementation_hint && (
            <p style={{ fontSize: 10, color: '#8b949e', fontStyle: 'italic', lineHeight: 1.5 }}>
              💡 {p.implementation_hint}
            </p>
          )}
        </div>
      ))}
    </div>
  )
}

function VerdictContent({ verdicts = [] }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {verdicts.map((v, i) => {
        const vs = VERDICT_STYLE[v.verdict] || VERDICT_STYLE.COMPATIBLE
        return (
          <div key={i} style={{
            background: vs.bg, border: `1px solid ${vs.border}`, borderRadius: 8, padding: 10,
            display: 'flex', alignItems: 'flex-start', gap: 8,
          }}>
            <span style={{ fontSize: 14, flexShrink: 0, marginTop: 1 }}>{vs.icon}</span>
            <div style={{ flex: 1 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 3 }}>
                <span style={{ fontSize: 11, fontWeight: 600, color: '#e1e4e8' }}>{v.feature_id}</span>
                <span style={{
                  fontSize: 9, padding: '1px 6px', borderRadius: 4,
                  background: `${vs.color}15`, color: vs.color, fontWeight: 700,
                }}>
                  {vs.label}
                </span>
              </div>
              {v.reason && (
                <p style={{ fontSize: 11, color: '#c9d1d9', lineHeight: 1.5 }}>{v.reason}</p>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}

function RebuttalContent({ rebuttals = [], color }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {rebuttals.map((r, i) => (
        <div key={i} style={{
          background: '#161b22', border: '1px solid #21262d', borderRadius: 8, padding: 10,
          borderLeft: `3px solid ${color}`,
        }}>
          <span style={{ fontSize: 11, fontWeight: 600, color: '#e1e4e8', display: 'block', marginBottom: 4 }}>
            🗣️ {r.feature_id}
          </span>
          <p style={{ fontSize: 11, color: '#c9d1d9', lineHeight: 1.6 }}>{r.argument}</p>
        </div>
      ))}
    </div>
  )
}

function ThinkingBubble({ action, agentColorMap }) {
  const agentId = action.agent
  const isTarget = agentId === 'target' || agentId === 'target_repo_agent'
  const color = agentColorMap[agentId] || (isTarget ? '#f85149' : '#8b949e')
  const displayName = isTarget ? 'Target Agent' : action.message?.split(' ')[0] || agentId?.replace('analyst_', '') || 'Agent'

  const ACTION_LABELS = {
    proposing: 'Analyzing features and building proposals...',
    evaluating: 'Reviewing all proposals against architecture...',
    starting: 'Preparing rebuttals for rejected features...',
  }
  const label = ACTION_LABELS[action.action] || action.message || 'Thinking...'

  // Elapsed timer — shows how long this agent has been thinking
  const [elapsed, setElapsed] = useState(0)
  const startRef = useRef(Date.now())
  useEffect(() => {
    startRef.current = Date.now()
    setElapsed(0)
    const interval = setInterval(() => {
      setElapsed(Math.floor((Date.now() - startRef.current) / 1000))
    }, 1000)
    return () => clearInterval(interval)
  }, [action.action, agentId])

  const elapsedDisplay = elapsed >= 60
    ? `${Math.floor(elapsed / 60)}m ${(elapsed % 60).toString().padStart(2, '0')}s`
    : `${elapsed}s`

  return (
    <div className="fade-in" style={{ padding: '4px 16px', marginBottom: 4 }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 8,
        padding: '10px 12px', borderRadius: 8,
        background: `${color}06`, border: `1px dashed ${color}33`,
      }}>
        {/* Avatar */}
        <div style={{
          width: 28, height: 28, borderRadius: '50%',
          background: `${color}15`, border: `2px solid ${color}44`,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          flexShrink: 0,
        }}>
          <div className="spinner" style={{ width: 12, height: 12, borderWidth: 2, borderColor: `${color}33`, borderTopColor: color }} />
        </div>

        {/* Status */}
        <div style={{ flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 12, fontWeight: 600, color }}>{displayName}</span>
            <span style={{
              fontSize: 10, color: '#484f58', fontFamily: 'monospace', fontVariantNumeric: 'tabular-nums',
            }}>
              {elapsedDisplay}
            </span>
          </div>
          <p style={{ fontSize: 11, color: '#8b949e', marginTop: 2, lineHeight: 1.4 }}>
            {label}
          </p>
          {elapsed >= 15 && (
            <p style={{ fontSize: 10, color: '#484f5866', marginTop: 3, fontStyle: 'italic' }}>
              {elapsed >= 60 ? 'Still waiting — may be rate-limited, hang tight...' : 'LLM generating response...'}
            </p>
          )}
        </div>

        {/* Typing dots animation */}
        <div style={{ display: 'flex', gap: 3, alignItems: 'center' }}>
          {[0, 1, 2].map(i => (
            <div key={i} style={{
              width: 4, height: 4, borderRadius: '50%', background: color,
              opacity: 0.4,
              animation: `pulse 1.4s ease-in-out ${i * 0.2}s infinite`,
            }} />
          ))}
        </div>
      </div>
    </div>
  )
}
