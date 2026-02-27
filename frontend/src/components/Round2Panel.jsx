import React, { useState } from 'react'

const VERDICT_STYLES = {
  COMPATIBLE: { bg: '#0e3a1f', color: '#3fb950', border: '#3fb95033', icon: '✓' },
  INCOMPATIBLE: { bg: '#3d1114', color: '#f85149', border: '#f8514933', icon: '✗' },
  ALREADY_PRESENT: { bg: '#2d2006', color: '#d29922', border: '#d2992233', icon: '◉' },
}

export default function Round2Panel({ data }) {
  const [view, setView] = useState('verdicts')

  if (!data) return <Waiting label="Round 2: Gap Debate" />

  const verdicts = data.verdicts || data.verdicts_summary || {}
  const totalProposals = data.total_proposals ?? (data.proposals || []).reduce((sum, p) => sum + (p.proposals?.length || 0), 0)

  return (
    <div className="slide-up">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
        <div style={{ width: 32, height: 32, borderRadius: 8, background: '#f0883e15', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 16 }}>⚔️</div>
        <div>
          <h3 style={{ fontSize: 16, fontWeight: 700 }}>Gap Debate</h3>
          <p style={{ fontSize: 12, color: '#484f58' }}>{totalProposals} proposals evaluated by the target agent</p>
        </div>
      </div>

      {/* Verdict summary cards */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10, marginBottom: 20 }}>
        {Object.entries(VERDICT_STYLES).map(([key, style]) => {
          const count = verdicts[key.toLowerCase()] || 0
          return (
            <div key={key} style={{
              background: style.bg, border: `1px solid ${style.border}`, borderRadius: 10,
              padding: '14px 16px', textAlign: 'center',
            }}>
              <div style={{ fontSize: 28, fontWeight: 700, color: style.color }}>{count}</div>
              <div style={{ fontSize: 11, color: style.color, opacity: 0.8, marginTop: 2 }}>{key.replace('_', ' ')}</div>
            </div>
          )
        })}
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 4, marginBottom: 20, background: '#111518', borderRadius: 8, padding: 3 }}>
        <PillTab label="Verdicts" active={view === 'verdicts'} onClick={() => setView('verdicts')} color="#f0883e" />
        <PillTab label="Proposals" active={view === 'proposals'} onClick={() => setView('proposals')} color="#a371f7" />
        <PillTab label="Rebuttals" active={view === 'rebuttals'} onClick={() => setView('rebuttals')} color="#f85149" />
      </div>

      {view === 'verdicts' && data.evaluation?.responses && (
        <div className="fade-in" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {data.evaluation.responses.map((r, i) => {
            const style = VERDICT_STYLES[r.verdict] || VERDICT_STYLES.COMPATIBLE
            return (
              <div key={i} style={{
                padding: '10px 14px', background: '#111518', borderRadius: 8,
                borderLeft: `3px solid ${style.color}`, display: 'flex', alignItems: 'flex-start', gap: 10,
              }}>
                <span style={{
                  fontSize: 11, fontWeight: 700, padding: '3px 8px', borderRadius: 6,
                  background: style.bg, color: style.color, whiteSpace: 'nowrap', marginTop: 1,
                }}>{style.icon} {r.verdict}</span>
                <div style={{ flex: 1 }}>
                  <span style={{ fontSize: 13, fontWeight: 600 }}>{r.feature_id}</span>
                  {r.reason && <p style={{ fontSize: 12, color: '#8b949e', marginTop: 3, lineHeight: 1.5 }}>{r.reason}</p>}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {view === 'proposals' && data.proposals && (
        <div className="fade-in" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {data.proposals.map((msg, mi) => (
            <div key={mi}>
              <p style={{ fontSize: 12, fontWeight: 600, color: '#a371f7', marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
                <span style={{ width: 6, height: 6, borderRadius: 3, background: '#a371f7', display: 'inline-block' }} />
                {msg.from || msg.from_agent}
              </p>
              {(msg.proposals || []).map((p, pi) => (
                <div key={pi} style={{
                  padding: '10px 14px', background: '#111518', borderRadius: 8, marginBottom: 6,
                  borderLeft: '3px solid #a371f733',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                    <span style={{ fontSize: 13, fontWeight: 600 }}>{p.feature_id}</span>
                    {p.priority_signal && (
                      <span style={{
                        fontSize: 10, padding: '2px 8px', borderRadius: 10, fontWeight: 600,
                        background: p.priority_signal === 'high' ? '#3fb95015' : p.priority_signal === 'low' ? '#f8514915' : '#d2992215',
                        color: p.priority_signal === 'high' ? '#3fb950' : p.priority_signal === 'low' ? '#f85149' : '#d29922',
                      }}>{p.priority_signal}</span>
                    )}
                  </div>
                  <p style={{ fontSize: 12, color: '#8b949e', lineHeight: 1.5 }}>{p.argument}</p>
                  {p.benefit && (
                    <div style={{ marginTop: 6, padding: '6px 10px', background: '#0e3a1f', borderRadius: 6, fontSize: 11, color: '#3fb950', lineHeight: 1.5 }}>
                      <strong>Benefit:</strong> {p.benefit}
                    </div>
                  )}
                  {p.expected_impact && (
                    <div style={{ marginTop: 4, padding: '6px 10px', background: '#2d2006', borderRadius: 6, fontSize: 11, color: '#d29922', lineHeight: 1.5 }}>
                      <strong>Impact:</strong> {p.expected_impact}
                    </div>
                  )}
                  {p.implementation_hint && (
                    <p style={{ fontSize: 11, color: '#484f58', marginTop: 4, fontStyle: 'italic' }}>Implementation: {p.implementation_hint}</p>
                  )}
                </div>
              ))}
            </div>
          ))}
        </div>
      )}

      {view === 'rebuttals' && (
        <div className="fade-in">
          {(data.rebuttals || []).filter(Boolean).length === 0 ? (
            <div style={{ textAlign: 'center', padding: 32, color: '#484f58' }}>
              <p style={{ fontSize: 14, marginBottom: 4 }}>No rebuttals filed</p>
              <p style={{ fontSize: 12 }}>All analysts accepted the target agent's verdicts</p>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              {data.rebuttals.filter(Boolean).map((msg, mi) => (
                <div key={mi}>
                  <p style={{ fontSize: 12, fontWeight: 600, color: '#f0883e', marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ width: 6, height: 6, borderRadius: 3, background: '#f0883e', display: 'inline-block' }} />
                    {msg.from || msg.from_agent}
                  </p>
                  {(msg.proposals || []).map((p, pi) => (
                    <div key={pi} style={{
                      padding: '10px 14px', background: '#111518', borderRadius: 8, marginBottom: 6,
                      borderLeft: '3px solid #f0883e33',
                    }}>
                      <span style={{ fontSize: 13, fontWeight: 600 }}>{p.feature_id}</span>
                      <p style={{ fontSize: 12, color: '#8b949e', marginTop: 3, lineHeight: 1.5 }}>{p.argument}</p>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function PillTab({ label, active, onClick, color = '#e1e4e8' }) {
  return (
    <button onClick={onClick} style={{
      padding: '6px 14px', borderRadius: 6, border: 'none', cursor: 'pointer', fontSize: 12,
      background: active ? '#1b1f27' : 'transparent',
      color: active ? color : '#484f58',
      fontWeight: active ? 600 : 400,
      transition: 'all 0.15s ease',
    }}>{label}</button>
  )
}

function Waiting({ label }) {
  return (
    <div style={{ textAlign: 'center', padding: 48, color: '#484f58' }}>
      <div className="spinner" style={{ marginBottom: 16 }} />
      <p style={{ fontSize: 14 }}>{label}</p>
    </div>
  )
}
