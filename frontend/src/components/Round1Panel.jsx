import React, { useState } from 'react'

export default function Round1Panel({ data }) {
  const [activeTab, setActiveTab] = useState('summary')

  if (!data) return <Waiting label="Round 1: Feature Extraction" />

  const analysts = Object.entries(data.analyst_features || {})

  return (
    <div className="slide-up">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20 }}>
        <div style={{ width: 32, height: 32, borderRadius: 8, background: '#58a6ff15', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 16 }}>🔍</div>
        <div>
          <h3 style={{ fontSize: 16, fontWeight: 700 }}>Feature Extraction</h3>
          <p style={{ fontSize: 12, color: '#484f58' }}>Each agent independently inventoried a repository</p>
        </div>
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 4, marginBottom: 20, background: '#111518', borderRadius: 8, padding: 3 }}>
        <PillTab label="Overview" active={activeTab === 'summary'} onClick={() => setActiveTab('summary')} />
        {analysts.map(([repo]) => (
          <PillTab key={repo} label={shortName(repo)} active={activeTab === repo} onClick={() => setActiveTab(repo)} color="#a371f7" />
        ))}
        <PillTab label="Target" active={activeTab === 'target'} onClick={() => setActiveTab('target')} color="#58a6ff" />
      </div>

      {/* Overview */}
      {activeTab === 'summary' && (
        <div className="fade-in">
          {data.target_tech_stack?.length > 0 && (
            <div style={{ marginBottom: 20 }}>
              <p style={{ fontSize: 11, color: '#484f58', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 8 }}>Target Tech Stack</p>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {data.target_tech_stack.map((t, i) => (
                  <span key={i} style={{
                    padding: '4px 10px', borderRadius: 6, fontSize: 11, fontWeight: 500,
                    background: '#58a6ff12', color: '#58a6ff', border: '1px solid #58a6ff22',
                  }}>{t}</span>
                ))}
              </div>
            </div>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 10 }}>
            {analysts.map(([repo, count]) => (
              <AgentCard key={repo} name={shortName(repo)} features={count} color="#a371f7" role="Analyst"
                onClick={() => setActiveTab(repo)} />
            ))}
            <AgentCard name="Target" features={data.target_features} color="#58a6ff" role="Defender"
              onClick={() => setActiveTab('target')} />
          </div>
        </div>
      )}

      {activeTab === 'target' && data.target_manifest && (
        <FeatureList features={data.target_manifest.features} label="Existing Features" color="#58a6ff" />
      )}

      {analysts.map(([repo]) => activeTab === repo && data.analyst_manifests && (
        <FeatureList key={repo} features={
          data.analyst_manifests.find(m => m.repo === repo)?.features || []
        } label={`Features from ${shortName(repo)}`} color="#a371f7" />
      ))}
    </div>
  )
}

function AgentCard({ name, features, color, role, onClick }) {
  return (
    <div className="card-hover" onClick={onClick} style={{
      background: '#111518', border: '1px solid #1b1f27', borderRadius: 10,
      padding: 16, cursor: 'pointer', borderTop: `3px solid ${color}`,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
        <span style={{ fontSize: 11, color: '#484f58', textTransform: 'uppercase', letterSpacing: '0.05em' }}>{role}</span>
        <span style={{ fontSize: 11, padding: '2px 8px', borderRadius: 10, background: `${color}15`, color }}>{features}</span>
      </div>
      <p style={{ fontSize: 14, fontWeight: 600 }}>{name}</p>
      <p style={{ fontSize: 11, color: '#484f58', marginTop: 4 }}>{features} features extracted</p>
    </div>
  )
}

function FeatureList({ features, label, color }) {
  return (
    <div className="fade-in">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14 }}>
        <p style={{ fontSize: 13, fontWeight: 600 }}>{label}</p>
        <span style={{ fontSize: 11, color: '#484f58' }}>{features.length} features</span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {features.map((f, i) => (
          <div key={i} className="card-hover" style={{
            padding: '12px 14px', background: '#111518', borderRadius: 8,
            borderLeft: `3px solid ${color}33`,
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
              <span style={{ fontSize: 13, fontWeight: 600 }}>{f.name}</span>
              <span style={{
                fontSize: 10, padding: '2px 8px', borderRadius: 10,
                background: `${color}12`, color, fontWeight: 500,
              }}>{f.category}</span>
            </div>
            {f.description && (
              <p style={{ fontSize: 12, color: '#8b949e', lineHeight: 1.5 }}>{f.description}</p>
            )}
            {f.evidence_paths?.length > 0 && (
              <div style={{ marginTop: 6, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {f.evidence_paths.slice(0, 3).map((p, pi) => (
                  <span key={pi} style={{ fontSize: 10, color: '#484f58', fontFamily: 'monospace', background: '#0d1117', padding: '2px 6px', borderRadius: 4 }}>{p}</span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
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

function shortName(repo) {
  return repo.split('/').pop() || repo
}
