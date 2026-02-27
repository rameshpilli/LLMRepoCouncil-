import React, { useState } from 'react'

export default function Round3Panel({ data, result }) {
  const [expandedIdx, setExpandedIdx] = useState(null)

  if (!data && !result) return <Waiting label="Round 3: Synthesis" />

  const features = result?.features || data?.top_features || []
  const dropped = result?.dropped_features || []

  return (
    <div className="slide-up">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
        <div style={{ width: 32, height: 32, borderRadius: 8, background: '#a371f715', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 16 }}>🏆</div>
        <div>
          <h3 style={{ fontSize: 16, fontWeight: 700 }}>Moderator Synthesis</h3>
          <p style={{ fontSize: 12, color: '#484f58' }}>Final ranked feature recommendations</p>
        </div>
      </div>

      {/* Stats */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 10, marginBottom: 24 }}>
        <StatCard label="Ranked" value={data?.features_ranked ?? features.length} color="#3fb950" icon="▲" />
        <StatCard label="Dropped" value={data?.features_dropped ?? dropped.length} color="#f85149" icon="▼" />
        {features.length > 0 && (
          <StatCard label="Avg Score" value={(features.reduce((s, f) => s + (f.score || 0), 0) / features.length).toFixed(1)} color="#58a6ff" icon="◆" />
        )}
      </div>

      {/* Feature list */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {features.map((f, i) => {
          const isExpanded = expandedIdx === i
          return (
            <div key={i} className="card-hover" onClick={() => setExpandedIdx(isExpanded ? null : i)} style={{
              background: '#111518', borderRadius: 10, overflow: 'hidden', cursor: 'pointer',
              border: `1px solid ${isExpanded ? scoreColor(f.score) + '44' : '#1b1f27'}`,
              transition: 'border-color 0.2s ease',
            }}>
              {/* Header row */}
              <div style={{ padding: '14px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
                {/* Rank */}
                <div style={{
                  width: 36, height: 36, borderRadius: 8, display: 'flex', alignItems: 'center', justifyContent: 'center',
                  background: `${scoreColor(f.score)}15`, color: scoreColor(f.score),
                  fontSize: 14, fontWeight: 800, flexShrink: 0,
                }}>
                  {f.rank}
                </div>

                {/* Name + category */}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span style={{ fontSize: 14, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{f.name}</span>
                    <span style={{
                      fontSize: 10, padding: '2px 8px', borderRadius: 10, flexShrink: 0,
                      background: '#58a6ff12', color: '#58a6ff', fontWeight: 500,
                    }}>{f.category}</span>
                  </div>
                  {f.suggested_ticket_title && (
                    <p style={{ fontSize: 11, color: '#484f58', marginTop: 2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{f.suggested_ticket_title}</p>
                  )}
                </div>

                {/* Score */}
                <div style={{ textAlign: 'right', flexShrink: 0 }}>
                  <div style={{ fontSize: 22, fontWeight: 800, color: scoreColor(f.score), lineHeight: 1 }}>{f.score}</div>
                  {f.effort_estimate && (
                    <span style={{
                      fontSize: 10, padding: '1px 6px', borderRadius: 4, marginTop: 3, display: 'inline-block',
                      background: effortBg(f.effort_estimate), color: effortColor(f.effort_estimate),
                    }}>{f.effort_estimate}</span>
                  )}
                </div>
              </div>

              {/* Expanded details */}
              {isExpanded && (
                <div style={{ padding: '0 16px 14px', borderTop: '1px solid #1b1f27' }} className="fade-in">
                  {/* Description */}
                  {f.description && (
                    <p style={{ fontSize: 13, color: '#e1e4e8', lineHeight: 1.6, marginTop: 12, fontWeight: 500 }}>{f.description}</p>
                  )}

                  {/* Moderator rationale */}
                  {f.moderator_rationale && (
                    <p style={{ fontSize: 12, color: '#8b949e', lineHeight: 1.6, marginTop: 8 }}>{f.moderator_rationale}</p>
                  )}

                  {/* Benefit & Expected Outcome */}
                  {(f.benefit || f.expected_outcome) && (
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginTop: 12 }}>
                      {f.benefit && (
                        <div style={{ padding: '10px 12px', background: '#0e3a1f', borderRadius: 8, border: '1px solid #3fb95022' }}>
                          <p style={{ fontSize: 10, color: '#3fb950', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 4 }}>Benefit</p>
                          <p style={{ fontSize: 12, color: '#3fb950', lineHeight: 1.5, opacity: 0.9 }}>{f.benefit}</p>
                        </div>
                      )}
                      {f.expected_outcome && (
                        <div style={{ padding: '10px 12px', background: '#2d2006', borderRadius: 8, border: '1px solid #d2992222' }}>
                          <p style={{ fontSize: 10, color: '#d29922', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 4 }}>Expected Outcome</p>
                          <p style={{ fontSize: 12, color: '#d29922', lineHeight: 1.5, opacity: 0.9 }}>{f.expected_outcome}</p>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Implementation Steps */}
                  {f.implementation_steps?.length > 0 && (
                    <div style={{ marginTop: 12, padding: '10px 12px', background: '#0d1117', borderRadius: 8, border: '1px solid #1b1f27' }}>
                      <p style={{ fontSize: 10, color: '#58a6ff', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 8 }}>Implementation Steps</p>
                      {f.implementation_steps.map((step, si) => (
                        <div key={si} style={{ display: 'flex', gap: 8, marginBottom: 6, alignItems: 'flex-start' }}>
                          <span style={{
                            width: 20, height: 20, borderRadius: '50%', background: '#58a6ff15', color: '#58a6ff',
                            fontSize: 10, fontWeight: 700, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, marginTop: 1,
                          }}>{si + 1}</span>
                          <p style={{ fontSize: 12, color: '#e1e4e8', lineHeight: 1.5 }}>{step}</p>
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Files Affected */}
                  {f.files_affected?.length > 0 && (
                    <div style={{ marginTop: 10, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                      <span style={{ fontSize: 10, color: '#484f58', marginRight: 4 }}>Files:</span>
                      {f.files_affected.map((fp, fi) => (
                        <span key={fi} style={{ fontSize: 10, color: '#58a6ff', fontFamily: 'monospace', background: '#58a6ff12', padding: '2px 6px', borderRadius: 4 }}>{fp}</span>
                      ))}
                    </div>
                  )}

                  {/* Score breakdown */}
                  {f.score_breakdown && (
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8, marginTop: 12 }}>
                      <ScoreBreakdown label="Fit" value={f.score_breakdown.fit} />
                      <ScoreBreakdown label="Criticality" value={f.score_breakdown.criticality} />
                      <ScoreBreakdown label="Effort" value={f.score_breakdown.effort} />
                      <ScoreBreakdown label="Reference" value={f.score_breakdown.reference} />
                    </div>
                  )}

                  {/* Reference repos */}
                  {(f.reference_repos?.length > 0 || f.present_in_references?.length > 0) && (
                    <div style={{ marginTop: 10, display: 'flex', gap: 6 }}>
                      {(f.reference_repos || f.present_in_references || []).map((r, ri) => (
                        <span key={ri} style={{ fontSize: 10, color: '#a371f7', background: '#a371f712', padding: '2px 8px', borderRadius: 10 }}>{r}</span>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Dropped features */}
      {dropped.length > 0 && (
        <div style={{ marginTop: 24 }}>
          <p style={{ fontSize: 12, fontWeight: 600, color: '#484f58', marginBottom: 10, textTransform: 'uppercase', letterSpacing: '0.05em' }}>
            Dropped ({dropped.length})
          </p>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {dropped.map((d, i) => (
              <div key={i} style={{
                padding: '8px 12px', background: '#111518', borderRadius: 6, fontSize: 12,
                borderLeft: '3px solid #f8514933', display: 'flex', alignItems: 'center', gap: 8,
              }}>
                <span style={{ fontWeight: 600, color: '#f85149' }}>{d.name}</span>
                <span style={{ color: '#484f58' }}>—</span>
                <span style={{ color: '#8b949e', flex: 1 }}>{d.reason}</span>
                <span style={{ color: '#484f58', fontSize: 10 }}>{d.dropped_by}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function StatCard({ label, value, color, icon }) {
  return (
    <div style={{
      background: '#111518', border: '1px solid #1b1f27', borderRadius: 10,
      padding: '14px 16px', textAlign: 'center',
    }}>
      <div style={{ fontSize: 28, fontWeight: 800, color, lineHeight: 1 }}>{value}</div>
      <div style={{ fontSize: 11, color: '#484f58', marginTop: 6 }}>{icon} {label}</div>
    </div>
  )
}

function ScoreBreakdown({ label, value }) {
  return (
    <div style={{ background: '#0d1117', borderRadius: 6, padding: '8px 10px', textAlign: 'center' }}>
      <div style={{ fontSize: 16, fontWeight: 700, color: scoreColor(value) }}>{value}</div>
      <div style={{ fontSize: 10, color: '#484f58', marginTop: 2 }}>{label}</div>
    </div>
  )
}

function scoreColor(score) {
  if (score >= 7) return '#3fb950'
  if (score >= 5) return '#d29922'
  return '#f85149'
}

function effortBg(e) {
  return e === 'low' ? '#0e3a1f' : e === 'high' ? '#3d1114' : '#2d2006'
}

function effortColor(e) {
  return e === 'low' ? '#3fb950' : e === 'high' ? '#f85149' : '#d29922'
}

function Waiting({ label }) {
  return (
    <div style={{ textAlign: 'center', padding: 48, color: '#484f58' }}>
      <div className="spinner" style={{ marginBottom: 16 }} />
      <p style={{ fontSize: 14 }}>{label}</p>
    </div>
  )
}
