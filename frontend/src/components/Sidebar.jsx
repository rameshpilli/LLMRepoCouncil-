import React from 'react'

export default function Sidebar({ runs, onSelect, onNewRun }) {
  return (
    <div style={{
      width: 240, background: '#0d1117', borderRight: '1px solid #1b1f27',
      display: 'flex', flexDirection: 'column', height: '100vh',
    }}>
      <div style={{ padding: '16px 14px' }}>
        <button onClick={onNewRun} style={{
          width: '100%', padding: '10px 16px', borderRadius: 8, border: 'none',
          background: 'linear-gradient(135deg, #238636, #2ea043)',
          color: '#fff', fontSize: 13, fontWeight: 600, cursor: 'pointer',
          transition: 'opacity 0.15s ease',
        }}
          onMouseOver={e => e.currentTarget.style.opacity = '0.9'}
          onMouseOut={e => e.currentTarget.style.opacity = '1'}
        >
          + New Debate Run
        </button>
      </div>

      <div style={{ flex: 1, overflow: 'auto', padding: '0 8px' }}>
        {runs.length === 0 ? (
          <p style={{ color: '#484f58', fontSize: 12, textAlign: 'center', padding: '20px 14px' }}>
            No runs yet
          </p>
        ) : (
          runs.map(run => {
            const targetName = run.target.split('/').filter(Boolean).pop() || run.target
            const refNames = (run.refs || []).map(r => r.split('/').filter(Boolean).pop() || r)
            const title = refNames.length > 0
              ? `${targetName} vs ${refNames.join(', ')}`
              : targetName

            return (
              <button key={run.run_id} onClick={() => onSelect(run.run_id)} style={{
                width: '100%', textAlign: 'left', padding: '10px 12px', marginBottom: 2,
                borderRadius: 8, border: 'none', cursor: 'pointer',
                background: 'transparent', color: '#e1e4e8',
                transition: 'background 0.1s ease',
              }}
                onMouseOver={e => e.currentTarget.style.background = '#161b22'}
                onMouseOut={e => e.currentTarget.style.background = 'transparent'}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 3 }}>
                  <span style={{
                    width: 6, height: 6, borderRadius: 3, flexShrink: 0,
                    background: run.status === 'complete' ? '#3fb950' : run.status === 'error' ? '#f85149' : '#d29922',
                  }} />
                  <span style={{
                    fontSize: 12, fontWeight: 600,
                    overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                    maxWidth: 200,
                  }} title={title}>
                    {title}
                  </span>
                </div>
                <div style={{ fontSize: 10, color: '#484f58', paddingLeft: 12 }}>
                  {run.feature_count > 0 && <span>{run.feature_count} features</span>}
                </div>
              </button>
            )
          })
        )}
      </div>

      <div style={{ padding: '12px 14px', borderTop: '1px solid #1b1f27', fontSize: 10, color: '#30363d', textAlign: 'center' }}>
        repodebatecouncil v0.1
      </div>
    </div>
  )
}
